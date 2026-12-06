// Operate both extension builds through their actual popup and download form.
// Chrome APIs, background/offscreen workers and downloads are never replaced.
import { chromium } from 'playwright-core';
import { createServer } from 'node:http';
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';

const root = fileURLToPath(new URL('../', import.meta.url));
const variant = process.env.MY_VIDEO_APP_EXTENSION_VARIANT === 'standard' ? 'standard' : 'missav';
const output = path.join(root, '.cache/extension-ui-installed-browser', variant);
await mkdir(output, { recursive: true });
const command = (binary, args) => {
  const result = spawnSync(binary, args, { encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr); return result.stdout;
};
const source = path.join(root, 'tests/fixtures/desktop-source.mp4');
const fragmentFile = path.join(output, 'clip.ts');
command('ffmpeg', ['-v', 'error', '-i', source, '-c', 'copy', '-f', 'mpegts', '-y', fragmentFile]);
const mp4 = await readFile(source), fragment = await readFile(fragmentFile);
const build = JSON.parse(await readFile(path.join(root, `reports/build-${variant}.json`)));
for (const [logical, stem] of [['local/background.js', 'background'], ['local/collect.js', 'collect']]) {
  assert.equal(build.entries.find(entry => entry.logicalOutput === logical)?.input,
    `src/local/${stem}${variant === 'standard' ? '-standard' : ''}.ts`, 'Test the requested build variant');
}
const checks = [], errors = [], downloads = [], traffic = [];
let deny = true, context, ui, popup, browserVersion, extensionId;
const server = createServer((request, response) => {
  const pathname = new URL(request.url, 'http://127.0.0.1').pathname;
  const status = deny && pathname.startsWith('/retry/') ? 403 : 200;
  traffic.push({ pathname, status });
  if (status === 403) { response.writeHead(403).end('Forbidden'); return; }
  if (pathname === '/page') {
    response.writeHead(200, { 'Content-Type': 'text/html' });
    response.end('<!doctype html><title>Owned extension UI video</title><video src="/detected.mp4" controls preload="metadata"></video>');
  } else if (pathname.endsWith('.m3u8')) {
    response.writeHead(200, { 'Content-Type': 'application/vnd.apple.mpegurl' });
    response.end('#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:1,\nclip.ts\n#EXT-X-ENDLIST\n');
  } else if (pathname.endsWith('.ts') || pathname.endsWith('.mp4')) {
    const body = pathname.endsWith('.ts') ? fragment : mp4;
    response.writeHead(200, { 'Content-Type': pathname.endsWith('.ts') ? 'video/mp2t' : 'video/mp4', 'Content-Length': body.length });
    response.end(body);
  } else response.writeHead(404).end();
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const profile = await mkdtemp(path.join(output, 'profile-'));
async function until(predicate, message) {
  const deadline = Date.now() + 35_000;
  while (Date.now() < deadline) {
    const value = await predicate(); if (value) return value;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(message);
}
try {
  context = await chromium.launchPersistentContext(profile, {
    ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
    channel: 'chromium', headless: true, acceptDownloads: true, ignoreDefaultArgs: ['--disable-extensions'],
    args: ['--no-sandbox', '--enable-unsafe-extension-debugging'],
  });
  browserVersion = context.browser().version();
  // Pages already open when an extension loads have no content script until a navigation.
  const page = context.pages()[0];
  await page.goto(origin + '/page');
  const cdp = await context.browser().newBrowserCDPSession();
  const { id } = await cdp.send('Extensions.loadUnpacked', { path: path.join(root, 'extensions', variant) });
  await cdp.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: path.join(output, 'downloads'), eventsEnabled: true });
  context.on('page', page => page.on('pageerror', error => errors.push(error.message)));
  const isInstalledWorker = worker => new URL(worker.url()).hostname === id;
  if (!context.serviceWorkers().some(isInstalledWorker)) await context.waitForEvent('serviceworker', { predicate: isInstalledWorker, timeout: 15_000 });
  extensionId = id;
  const base = `chrome-extension://${extensionId}/`;
  ui = await context.newPage();
  const reviewDialog = ui.locator('#security-dialog[open]');
  const deferReview = async () => {
    await ui.locator('#security-later').click();
  };
  await ui.addLocatorHandler(reviewDialog, deferReview);
  await ui.goto(base + build.assetMap['local/index.html']);
  await ui.locator('#download-folder-acknowledge').check();
  await ui.locator('#download-folder-confirm').click();
  await until(async () => (await ui.locator('#download-folder-status').textContent()).includes('최초 설정 확인을'), 'Folder confirmation UI did not save');
  // Read the genuine background state only for assertions; starts/retries use UI.
  const state = () => ui.evaluate(() => chrome.runtime.sendMessage({ scope: 'my-video-app/local', type: 'list' }));
  const downloadItem = id => ui.evaluate(async id => (await chrome.downloads.search({ id }))[0], id);
  async function finished(url, expectedError = false, identity) {
    const row = await until(async () => (await state()).history?.find(item => item.url === url
      && (!identity || item.id === identity) && ['error', 'review', 'complete'].includes(item.state)), 'UI download did not finish');
    if (expectedError) { assert.equal(row.state, 'error'); assert.match(row.error, /403/); return row; }
    assert.notEqual(row.state, 'error', row.error);
    assert(Number.isInteger(row.downloadId));
    const download = await until(async () => {
      const item = await downloadItem(row.downloadId);
      return item?.state === 'complete' && item.exists ? item : undefined;
    }, 'Chrome did not save the file');
    const probe = JSON.parse(command('ffprobe', ['-v', 'error', '-show_streams', '-of', 'json', download.filename]));
    assert.deepEqual(new Set(probe.streams.map(stream => stream.codec_type)), new Set(['video', 'audio']));
    const digest = filename => command('ffmpeg', ['-v', 'error', '-i', filename, '-map', '0:v:0', '-f', 'hash', '-hash', 'sha256', '-']);
    assert.equal(digest(download.filename), digest(source));
    downloads.push({ state: download.state, bytes: download.fileSize, codecs: probe.streams.map(stream => stream.codec_name) });
    return row;
  }
  async function reloadUI() {
    await ui.reload();
    await ui.locator('#download-folder[aria-busy="false"]').waitFor();
    await until(async () => (await ui.locator('#status').textContent()) !== '미디어를 확인하고 있습니다…', 'Extension UI did not refresh');
  }
  async function enter(url) {
    await ui.locator('#media-tab').click();
    await ui.locator('details:has(#url-form) > summary').click();
    await ui.locator('#url').fill(url);
    await ui.locator('#url-form button[type="submit"]').click();
  }

  popup = await context.newPage(); await popup.goto(base + build.assetMap['local/popup.html']);
  await page.bringToFront();
  const clickPopup = id => popup.locator('#' + id).evaluate(button => button.click());
  const initialNavigation = await page.evaluate(() => performance.timeOrigin);
  const reloadSource = popup.locator('#reload-source');
  await until(async () => {
    if (await reloadSource.isVisible()) return true;
    await clickPopup('rescan');
  }, 'An already open tab should get a reload action');
  assert.match(await popup.locator('#status').textContent(), /재생 페이지에 확장이 연결되지 않았습니다/);
  assert.equal(await page.evaluate(() => performance.timeOrigin), initialNavigation);
  await Promise.all([page.waitForEvent('load'), clickPopup('reload-source')]);
  assert.notEqual(await page.evaluate(() => performance.timeOrigin), initialNavigation);
  await until(async () => {
    if ((await popup.locator('#status').textContent()).includes('미디어를 다시 감지했습니다')) return true;
    await clickPopup('rescan');
  }, 'The receiver should answer after the source tab reloads');
  assert.equal(await reloadSource.isVisible(), false);
  checks.push('force scan offers a reload on an existing tab and detects media after the user reloads it');

  await popup.locator('#media [data-action="download"]').first().click();
  const detected = await finished(origin + '/detected.mp4');
  await popup.screenshot({ path: path.join(output, 'popup.png'), fullPage: true });
  checks.push('actual popup download button saves detected MP4 with identical video frames and audio');

  // An ordinary move after the download must not be presented as a Chrome danger verdict.
  assert.equal(detected.state, 'review');
  assert.equal(detected.security?.status, 'unavailable');
  const downloadedFile = (await downloadItem(detected.downloadId)).filename;
  const movedFile = path.join(profile, 'moved-clip.mp4');
  assert.equal(path.relative(path.join(output, 'downloads'), path.dirname(downloadedFile)), '');
  await rename(downloadedFile, movedFile);
  await until(async () => (await downloadItem(detected.downloadId))?.exists === false, 'Chrome did not detect the moved file');
  await ui.locator('#history-tab').click();
  await ui.removeLocatorHandler(reviewDialog);
  const reviewRow = ui.locator(`#history li[data-row-id="${detected.id}"]`);
  if (!await reviewDialog.isVisible()) await reviewRow.locator('[data-action="security-review"]').click();
  await reviewDialog.locator('#security-acknowledge').check();
  await reviewDialog.locator('#security-keep').click();
  await until(async () => (await state()).history.find(item => item.id === detected.id)?.security?.fileUnavailable === true,
    'The Keep button did not finish review for the moved file');
  await reviewDialog.waitFor({ state: 'hidden' });
  await until(async () => /검토 완료.*원래 저장 위치를 확인할 수 없음/s.test(await reviewRow.textContent()),
    'The history card did not show that the old location is unavailable');
  assert.equal(await reviewRow.locator('[data-action="show-file"]').count(), 0);
  assert.deepEqual(await readFile(movedFile), mp4);
  checks.push('keeping a moved file finishes review without claiming the old location is available');
  await ui.addLocatorHandler(reviewDialog, deferReview);

  await reloadUI();
  await enter(origin + '/direct/list.m3u8');
  await finished(origin + '/direct/list.m3u8');
  checks.push('actual direct-address form saves a valid HLS MP4 with identical video frames and audio');

  await reloadUI();
  const retryURL = origin + '/retry/list.m3u8';
  await enter(retryURL);
  const failed = await finished(retryURL, true);
  const retry = ui.locator(`#history li[data-row-id="${failed.id}"] [data-action="retry"]`);
  await retry.waitFor(); deny = false; await retry.click();
  const retried = await until(async () => (await state()).history.find(item => item.url === retryURL && item.id !== failed.id),
    'Retry button did not create a new download attempt');
  await finished(retryURL, false, retried.id);
  await reloadUI(); await ui.locator('#history-tab').click();
  await ui.screenshot({ path: path.join(output, 'history.png'), fullPage: true });
  checks.push('actual HTTP 403 history card retry button saves the requested media');
  await ui.locator('#activity-tab').click();
  await until(async () => {
    const lines = (await ui.locator('#activity-text').inputValue()).split('\n').filter(Boolean).map(line => JSON.parse(line));
    return lines.some(row => row.event === 'download.state' && row.jobId === detected.id)
      && lines.some(row => row.event === 'download.state' && row.jobId === failed.id && row.level === 'ERROR')
      && lines.some(row => row.event === 'download.failed' && row.jobId === failed.id && row.httpStatus === 403 && row.failurePhase === 'manifest-fetch')
      && lines.some(row => row.event === 'action.end' && row.action === 'retry' && row.jobId === failed.id && row.resultJobId === retried.id && row.outcome === 'queued');
  }, 'Detailed execution log does not retain download, failure and retry events');
  assert(!(await ui.locator('#activity-text').inputValue()).includes(origin));
  await ui.locator('#activity-errors').check();
  await until(async () => {
    const lines = (await ui.locator('#activity-text').inputValue()).split('\n').filter(Boolean).map(line => JSON.parse(line));
    return lines.length > 0 && lines.every(row => row.level === 'WARNING' || row.level === 'ERROR');
  }, 'Execution log error filter did not apply');
  await ui.screenshot({ path: path.join(output, 'activity.png'), fullPage: true });
  assert(traffic.some(item => item.status === 403));
  assert.deepEqual(errors, []);
  console.log(`${variant}: ${checks.length} installed-extension UI checks passed.`);
} catch (error) {
  errors.push(error.stack || String(error));
  await ui?.screenshot({ path: path.join(output, 'failure.png'), fullPage: true }).catch(() => {});
  throw error;
} finally {
  await writeFile(path.join(output, 'VALIDATION.json'), JSON.stringify({ platform: process.platform, variant,
    buildSha256: build.buildSha256, browserVersion, extensionId, chromeAPIsMocked: false, startsAndRetriesUseUI: true,
    ownedMediaOnly: true, targetFullVideoVerified: false, checks, errors, downloads, traffic }, null, 2));
  await context?.close(); await rm(profile, { recursive: true, force: true });
  server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
}
