import { mediaKind, mediaURL, SCOPE } from './model.ts';
import { isMissavPage, missavPlaylistCandidates, missavMediaURL, recentMissavResources } from './missav.ts';
import { installMissavPageFetch } from './missav-relay.ts';
import { missavPageSource } from './missav-context.ts';
import { record } from '../security/validation.ts';
import { resourceTransport, transport, type Transport } from './transport.ts';

const sent = new Map<string, string>();
const timings = new Map<string, Transport>();
const candidates = 'video,audio,video source,audio source,a[href]';
const missavPage = isMissavPage(location.href);
installMissavPageFetch();
const affected = `${candidates},base${missavPage ? ',script' : ''}`;
let timer: ReturnType<typeof setTimeout> | undefined;
let scannedTitle = document.title;
let scannedBase = document.baseURI;
let saturated = false;
function scan(rescanId?: string) {
  scannedTitle = document.title;
  scannedBase = document.baseURI;
  const found: Array<{ url: string; title: string; mime: string; fromElement: boolean; observedTransport?: Transport; missavRank?: number }> = [];
  const add = (value: string, mime: string, fromElement: boolean, rank?: number) => {
    try {
      const url = mediaURL(value, location.href).href;
      if (!mediaKind(url, mime, fromElement)) return;
      const protocol = timings.get(url) ?? resourceTransport(url);
      const missavRank = rank ?? (missavPage && missavMediaURL(url) === url ? 1 : undefined);
      const signature = `${mime}|${document.title.slice(0, 200)}|${protocol ?? ''}|${missavRank ?? ''}`;
      if (sent.get(url) === signature) return;
      sent.set(url, signature); found.push({ url, title: document.title.slice(0, 200), mime: mime.slice(0, 100), fromElement, ...(protocol ? { observedTransport: protocol } : {}), ...(missavRank === undefined ? {} : { missavRank }) });
    } catch { /* blob/MSE sources are discovered through network manifests instead. */ }
  };
  // MissAV exposes the master HLS UUID in its inline player configuration.
  // Publish that URL through the same validated capture path as other media.
  if (missavPage) {
    const scripts = Array.from(document.scripts).slice(0, 256).map(script => script.textContent ?? '');
    // Some players use fetched/packed scripts or a MediaSource (blob:) element.
    // Inspect the actual resource URLs independent of HTTP protocol timing data.
    for (const candidate of missavPlaylistCandidates(location.href, scripts, recentMissavResources())) add(candidate.url, 'application/vnd.apple.mpegurl', false, candidate.rank);
  }
  for (const element of document.querySelectorAll(candidates)) {
    if (found.length >= 100) break;
    if (element instanceof HTMLMediaElement) add(element.currentSrc || element.src, '', true);
    else if (element instanceof HTMLSourceElement) add(element.src, element.type, true);
    else if (element instanceof HTMLAnchorElement) add(element.href, '', false);
  }
  for (const url of timings.keys()) { if (found.length >= 100) break; if (!missavPage || !missavMediaURL(url)) add(url, '', false); }
  // A scan publishes at most 100 discoveries. Preserve the next event as a
  // continuation even when that event itself does not contain media.
  saturated = found.length >= 100;
  if (sent.size > 1000) sent.clear();
  const pending: Promise<unknown>[] = [];
  for (let index = 0; index < found.length; index += 10) pending.push(chrome.runtime.sendMessage({ scope: SCOPE, type: 'capture', ...(rescanId ? { rescanId } : {}), items: found.slice(index, index + 10) }).catch(() => {}));
  return Promise.all(pending);
}
function schedule() { clearTimeout(timer); timer = setTimeout(scan, 500); }
try {
  new PerformanceObserver(list => {
    let changed = false;
    for (const entry of list.getEntries() as PerformanceResourceTiming[]) {
      const protocol = transport(entry.nextHopProtocol);
      try {
        const url = mediaURL(entry.name).href;
        // MissAV HLS discovery must work when Resource Timing hides ALPN info.
        const playlist = missavPage ? missavMediaURL(url) : undefined;
        const status = entry.responseStatus;
        const confirmed = playlist === url && status >= 200 && status < 300;
        if (playlist && status < 400 && (confirmed || !sent.has(playlist))) changed = true;
        if (protocol) {
          if (timings.get(url) !== protocol && (sent.has(url) || mediaKind(url))) changed = true;
          timings.set(url, protocol);
        }
      } catch { /* Ignore non-network resources. */ }
    }
    while (timings.size > 1000) timings.delete(timings.keys().next().value!);
    if (saturated || changed || document.title !== scannedTitle || document.baseURI !== scannedBase) schedule();
  }).observe({ type: 'resource', buffered: true });
} catch { /* Timing data can be unavailable; downloads still use Chrome negotiation. */ }
new MutationObserver(records => {
  // Unrelated page churn cannot add a media candidate. Relevant changes still
  // use a fresh document scan, avoiding a long-lived cache of DOM elements.
  if (saturated || document.title !== scannedTitle || document.baseURI !== scannedBase) { schedule(); return; }
  for (const record of records) {
    if (record.type === 'attributes') {
      if (record.target instanceof Element && (record.target.matches(affected) || record.target instanceof HTMLAnchorElement)) { schedule(); return; }
    } else if (record.target instanceof HTMLMediaElement || (missavPage && record.target instanceof HTMLScriptElement)) { schedule(); return; }
    else for (const changed of [...record.addedNodes, ...record.removedNodes]) {
      if (changed instanceof Element && (changed.matches(affected) || changed.querySelector(affected))) { schedule(); return; }
    }
  }
}).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['src', 'href', 'type'] });
document.addEventListener('loadedmetadata', schedule, true);
chrome.runtime.onMessage?.addListener((message: unknown, sender, reply) => {
  if (!record(message) || message.scope !== SCOPE
    || typeof sender.id !== 'string' || sender.id !== chrome.runtime.id || sender.tab) return false;
  if (message.type === 'missav-context' && missavPage && typeof message.url === 'string') {
    const url = missavPageSource(location.href,
      Array.from(document.scripts).slice(0, 256).map(script => script.textContent ?? ''),
      recentMissavResources(), message.url);
    reply(url ? { ok: true, url, title: document.title.slice(0, 200) } : { ok: false }); return false;
  }
  if (message.type !== 'rescan' || typeof message.rescanId !== 'string' || !/^[0-9a-f-]{36}$/.test(message.rescanId)) return false;
  const rescanId = message.rescanId;
  clearTimeout(timer);
  sent.clear();
  void Promise.resolve().then(() => scan(rescanId)).then(() => reply({ ok: true })).catch(() => reply({ ok: false }));
  return true;
});
scan();
