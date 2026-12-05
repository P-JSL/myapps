// Windows installed release UI. Real browser/extension APIs, no interception.
import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { performance } from 'node:perf_hooks';

assert(process.platform === 'win32', 'Only native Windows can run this probe.');
const argv = process.argv.slice(2);
const runtimeOnly = argv[0] === '--check-runtime';
assert.equal(argv.length, runtimeOnly ? 3 : 7);
const [repoArg, extArg, version, optionsPage, url, armArg, timeoutText] = runtimeOnly
  ? [argv[1], argv[2], '1.20.6', 'assets/57dd604e8322242cc6a6ec58f416f195.html', null, null, null]
  : argv;
assert(['1.20.5', '1.20.6'].includes(version), 'Unexpected release.');
if (!runtimeOnly) assert(/^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/hls\/[0-9a-f]{32}\/index\.m3u8$/.test(url),
  'Only the owned HTTP test origin is accepted.');
const timeout = runtimeOnly ? 60_000 : Number(timeoutText) * 1000;
assert(Number.isSafeInteger(timeout) && timeout >= 60_000 && timeout <= 2_400_000, 'Timeout out of bounds.');
const ext = await realpath(extArg);
const repo = await realpath(repoArg);
const arm = runtimeOnly ? repo : await realpath(armArg);
const manifest = JSON.parse(await readFile(path.join(ext, 'manifest.json'), 'utf8'));
assert.equal(manifest.version, version);
assert(/^assets\/[0-9a-f]{32}\.html$/.test(optionsPage) && manifest.options_ui?.page === optionsPage,
  'Installed options page differs from the checked official ZIP.');
const require = createRequire(path.join(repo, 'package.json'));
const packageFile = require.resolve('playwright-core/package.json');
assert.equal(await realpath(packageFile), path.join(repo, 'node_modules', 'playwright-core', 'package.json'));
assert.equal(require(packageFile).version, '1.64.1', 'Use the pinned Playwright runtime.');
const registry = JSON.parse(await readFile(path.join(path.dirname(packageFile), 'browsers.json'), 'utf8'));
const exactBrowser = registry.browsers.find(item => item.name === 'chromium');
assert.equal(exactBrowser.revision, '1248');
assert.equal(exactBrowser.browserVersion, '156.0.8078.4');
const { chromium } = require('playwright-core');
const profile = await mkdtemp(path.join(arm, 'chrome-owned-'));
const dest = path.join(arm, 'save');
let context;
async function until(check, message, limit) {
  const stop = performance.now() + limit;
  while (performance.now() < stop) {
    const result = await check();
    if (result) return result;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(message);
}

async function startBrowser() {
  context = await chromium.launchPersistentContext(profile, {
    channel: 'chromium',
    headless: true,
    acceptDownloads: true,
    chromiumSandbox: true,
    ignoreDefaultArgs: ['--disable-extensions'],
    args: [
      '--disable-background-networking',
      '--no-proxy-server',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
      '--disable-extensions-except=' + ext,
      '--load-extension=' + ext,
    ],
    timeout: 30_000,
  });
  const browser = context.browser();
  assert(browser);
  assert.equal(browser.version(), exactBrowser.browserVersion, 'Wrong native Chromium version.');
  const workers = context.serviceWorkers();
  assert(workers.length <= 1, 'Unexpected service worker in the fresh browser profile.');
  const worker = workers[0] || await context.waitForEvent('serviceworker', { timeout: 15_000 });
  assert.equal(new URL(worker.url()).protocol, 'chrome-extension:');
  const id = new URL(worker.url()).hostname;
  const ui = await context.newPage();
  const exceptions = [];
  ui.on('pageerror', x => exceptions.push(x.message));
  await ui.addLocatorHandler(ui.locator('#security-dialog[open]'), async () => ui.locator('#security-later').click());
  await ui.goto('chrome-extension://' + id + '/' + manifest.options_ui.page);
  assert.equal(await ui.evaluate(() => chrome.runtime.getManifest().version), version);
  return { browser, ui, exceptions };
}

try {
  const { browser, ui, exceptions } = await startBrowser();
  if (runtimeOnly) {
    await ui.locator('#download-folder-acknowledge').waitFor({ state: 'attached', timeout: 15_000 });
    assert(!exceptions.length, 'Actual installed extension did not initialize cleanly.');
    console.log(browser.version());
  } else {
    await mkdir(dest);
    const cdp = await browser.newBrowserCDPSession();
    await cdp.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: dest, eventsEnabled: true });
    await ui.locator('#download-folder-acknowledge').check();
    await ui.locator('#download-folder-confirm').click();
    await until(async () => (await ui.locator('#download-folder-status').textContent()).includes('최초 설정 확인을'),
      'Folder confirmation did not save.', 20_000);
    await ui.locator('#media-tab').click();
    await ui.locator('details:has(#url-form) > summary').click();
    await ui.locator('#url').fill(url);
    const start = performance.now();
    await ui.locator('#url-form button[type="submit"]').click();
    const state = () => ui.evaluate(() => chrome.runtime.sendMessage({ scope: 'my-video-app/local', type: 'list' }));
    const download = await until(async () => {
      const result = await state();
      assert(!exceptions.length, 'Extension UI script error.');
      const row = result.history?.find(item => item.url === url && ['error', 'review', 'complete'].includes(item.state));
      if (!row) return;
      assert.notEqual(row.state, 'error', 'Installed extension failed the requested owned download.');
      if (!Number.isInteger(row.downloadId)) return;
      const item = await ui.evaluate(async id => (await chrome.downloads.search({ id }))[0], row.downloadId);
      if (item?.state === 'complete' && item.exists) return item;
      assert.notEqual(item?.state, 'interrupted', 'Chrome interrupted the save.');
    }, 'Chrome did not complete the file save.', timeout);
    const seconds = (performance.now() - start) / 1000;
    const relative = path.relative(await realpath(dest), await realpath(download.filename));
    assert(relative && !path.isAbsolute(relative) && !relative.split(path.sep).includes('..'), 'Not an owned save path.');
    await writeFile(path.join(arm, 'client.json'), JSON.stringify({
      elapsedSec: seconds, output: download.filename, chrome: browser.version(),
      extensionVersion: version, platform: process.platform,
    }), { flag: 'wx' });
  }
} finally {
  await context?.close();
  // Only the freshly allocated, harness-owned browser profile is ever removed.
  if (path.dirname(profile) === arm && path.basename(profile).startsWith('chrome-owned-')) {
    await rm(profile, { recursive: true, force: false, maxRetries: 3, retryDelay: 300 });
  }
}
