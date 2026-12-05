// Private native Windows owned-fixture driver. Actual UI, loopback TCP, and Chrome downloads.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { lstat, mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { performance } from 'node:perf_hooks';

const VERSION = '158.0.8127.18';
const EXE_SHA = 'dafaf388c1194eb610fc5706ba986eb38e5ebedb1fae44f39569e20940a3bae2';
const REGISTRY_SHA = '8058cd0e5bf0e9e20511a7052de42c1a89a8b9b36fa1b13da6d08b83d0c7f8b9';
const REMOVED_TEST_DEFAULTS = [
  '--disable-extensions', '--disable-client-side-phishing-detection',
  '--unsafely-disable-devtools-self-xss-warnings', '--enable-unsafe-swiftshader',
  '--disable-ipc-flooding-protection', '--disable-popup-blocking', '--do-not-de-elevate',
];
// Exact v1.65.0 list; do not silently accept bundled defaults that change this scope.
const VENDOR_DISABLED = [
  'AvoidUnnecessaryBeforeUnloadCheckSync',
  'DestroyProfileOnBrowserClose',
  'HttpsUpgrades',
  'HttpsFirstBalancedModeAutoEnable',
  'LensOverlay',
  'MediaRouter',
  'PaintHolding',
  'ThirdPartyStoragePartitioning',
  'AvoidCorsURLLoaderRestartOnRedirect',
  'TcpPortRandomizationWin',
  'OptimizationHints',
  'NetworkTimeServiceQuerying',
  'AimEnabled',
  'PreconnectToSearch',
  'msForceBrowserSignIn',
  'msEdgeUpdateLaunchServicesPreferredVersion',
];
const RETAIN_DEFAULT_FEATURES = new Set(['HttpsFirstBalancedModeAutoEnable', 'TcpPortRandomizationWin']);
const VENDOR_DISABLED_ARG = '--disable-features=' + VENDOR_DISABLED.join(',');
const OWNED_DISABLED_ARG = '--disable-features=' + VENDOR_DISABLED.filter(
  feature => !RETAIN_DEFAULT_FEATURES.has(feature)).join(',');
const VENDOR_ENABLED_ARG = '--enable-features=CDPScreenshotNewSurface,SkipListAccountsWithoutGaiaCookies';

function verifyLaunchPolicy(actual, flags) {
  assert(Array.isArray(actual) && flags.every(flag => actual.includes(flag)));
  assert(REMOVED_TEST_DEFAULTS.every(flag => !actual.some(arg => arg === flag || arg.startsWith(flag + '='))));
  assert(!actual.some(flag => /^(--no-sandbox|--disable-setuid-sandbox|--disable-web-security|--ignore-certificate-errors|--allow-running-insecure-content)(?:=|$)/.test(flag)));
  assert.deepEqual(actual.filter(flag => flag.startsWith('--disable-features=')), [OWNED_DISABLED_ARG]);
  assert.deepEqual(actual.filter(flag => flag.startsWith('--enable-features=')), [VENDOR_ENABLED_ARG]);
  assert(actual.includes('--disable-component-update'));
  for (const name of ['--proxy-server=', '--proxy-bypass-list=', '--host-resolver-rules=',
    '--force-webrtc-ip-handling-policy=']) {
    assert.deepEqual(actual.filter(flag => flag.startsWith(name)), flags.filter(flag => flag.startsWith(name)));
  }
}
const PAGES = {
  '1.20.5': 'assets/4a849cb21cd6c7a5e1e3b134090ef1d7.html',
  '1.20.6': 'assets/57dd604e8322242cc6a6ec58f416f195.html',
};
const digest = b => createHash('sha256').update(b).digest('hex');
let stage = 'driver_platform_args';
let arm, profile, context, failure;
async function waitFor(check, timeout) {
  const stop = performance.now() + timeout;
  while (performance.now() < stop) {
    const found = await check();
    if (found) return found;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error('Bounded UI wait expired.');
}

try {
  assert.equal(process.platform, 'win32');
  assert.equal(process.arch, 'x64');
  const args = process.argv.slice(2);
  assert.equal(args.length, 8);
  const [packageArg, extensionArg, version, exeArg, armArg, url, proxyText, budgetText] = args;
  assert(Object.hasOwn(PAGES, version));
  assert.match(url, /^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/hls\/[0-9a-f]{32}\/index\.m3u8$/);
  const mediaPort = Number(new URL(url).port);
  const proxyPort = Number(proxyText);
  const budget = Number(budgetText);
  assert(/^[1-9]\d{0,4}$/.test(proxyText) && proxyPort > 1024 && proxyPort <= 65535);
  assert(mediaPort > 1024 && mediaPort <= 65535 && mediaPort !== proxyPort);
  assert(budget === 100 || budget === 420);
  assert([packageArg, extensionArg, exeArg, armArg].every(p => path.isAbsolute(p)));
  arm = await realpath(armArg);
  assert.equal(path.basename(arm), version === '1.20.6' ? 'B' : 'A');

  stage = 'driver_exact_runtime';
  const [packages, extension, exe] = await Promise.all([realpath(packageArg), realpath(extensionArg), realpath(exeArg)]);
  assert.equal(path.basename(exe).toLowerCase(), 'chrome.exe');
  assert((await lstat(exe)).isFile());
  assert.equal(digest(await readFile(exe)), EXE_SHA);
  const manifest = JSON.parse(await readFile(path.join(extension, 'manifest.json'), 'utf8'));
  assert.equal(manifest.version, version);
  assert.equal(manifest.options_ui?.page, PAGES[version]);
  assert.match(manifest.background?.service_worker, /^assets\/[0-9a-f]{32}\.js$/);
  const require = createRequire(path.join(packages, 'package.json'));
  const pkg = require.resolve('playwright-core/package.json');
  assert.equal(await realpath(pkg), path.join(packages, 'node_modules', 'playwright-core', 'package.json'));
  assert.equal(require(pkg).version, '1.65.0');
  const registry = await readFile(path.join(path.dirname(pkg), 'browsers.json'));
  assert.equal(digest(registry), REGISTRY_SHA);
  const expected = JSON.parse(registry).browsers.find(x => x.name === 'chromium');
  assert.equal(expected.revision, '1254');
  assert.equal(expected.browserVersion, VERSION);
  const { chromium } = require('playwright-core');

  stage = 'driver_browser_start';
  profile = await mkdtemp(path.join(arm, 'chrome-owned-'));
  // Explicitly enable the supported CDP command-line attestation guard.
  const flags = [
    '--enable-automation',
    OWNED_DISABLED_ARG,
    '--disable-background-networking',
    '--disable-quic',
    '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
    '--proxy-server=http://127.0.0.1:' + proxyPort,
    '--proxy-bypass-list=<-loopback>;http://127.0.0.1:' + mediaPort,
    '--disable-extensions-except=' + extension,
    '--load-extension=' + extension,
  ];
  context = await chromium.launchPersistentContext(profile, {
    executablePath: exe, channel: 'chromium', headless: true, acceptDownloads: true,
    chromiumSandbox: true, ignoreDefaultArgs: [...REMOVED_TEST_DEFAULTS, VENDOR_DISABLED_ARG], args: flags, timeout: 30000,
  });
  stage = 'driver_launched_process_identity';
  const browser = context.browser();
  assert(browser);
  assert.equal(browser.version(), VERSION);
  const cdp = await browser.newBrowserCDPSession();
  const { arguments: actual } = await cdp.send('Browser.getBrowserCommandLine');
  verifyLaunchPolicy(actual, flags);
  assert.equal((await realpath(actual[0])).toLowerCase(), exe.toLowerCase());
  assert.match((await cdp.send('Browser.getVersion')).product, /^(Chrome|HeadlessChrome)\/158\.0\.8127\.18$/);

  stage = 'driver_official_extension_worker';
  const liveWorkers = context.serviceWorkers();
  assert(liveWorkers.length <= 1);
  const worker = liveWorkers[0] || await context.waitForEvent('serviceworker', { timeout: 18000 });
  const wurl = new URL(worker.url());
  assert.equal(wurl.protocol, 'chrome-extension:');
  assert.match(wurl.hostname, /^[a-p]{32}$/);
  assert.equal(wurl.pathname, '/' + manifest.background.service_worker);
  const ui = await context.newPage();
  ui.setDefaultTimeout(18000);
  let pageErrors = 0;
  ui.on('pageerror', () => ++pageErrors);
  await ui.addLocatorHandler(ui.locator('#security-dialog[open]'), async () => ui.locator('#security-later').click());
  await ui.goto('chrome-extension://' + wurl.hostname + '/' + PAGES[version], { timeout: 18000 });
  assert.equal(await ui.evaluate(() => chrome.runtime.getManifest().version), version);

  stage = 'driver_owned_proxy_canary';
  const denied = await ui.evaluate(async port => {
    const response = await fetch('http://127.0.0.1:' + port + '/owned-proxy-proof', {
      redirect: 'error', credentials: 'omit', cache: 'no-store', signal: AbortSignal.timeout(8000),
    });
    return response.status === 403 && response.headers.get('X-Owned-Proxy-Guard') === '1';
  }, proxyPort);
  assert.equal(denied, true);

  stage = 'driver_real_form_and_output_folder';
  const dest = path.join(arm, 'save');
  await mkdir(dest);
  await cdp.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: dest, eventsEnabled: true });
  await ui.locator('#download-folder-acknowledge').check();
  await ui.locator('#download-folder-confirm').click();
  await waitFor(async () => (await ui.locator('#download-folder-status').textContent()).includes('최초 설정 확인을'), 18000);
  await ui.locator('#media-tab').click();
  await ui.locator('details:has(#url-form) > summary').click();
  await ui.locator('#url').fill(url);

  stage = 'driver_real_submit';
  const start = performance.now();
  await ui.locator('#url-form button[type="submit"]').click();
  stage = 'driver_real_save';
  const download = await waitFor(async () => {
    assert.equal(pageErrors, 0);
    const result = await ui.evaluate(() => chrome.runtime.sendMessage({ scope: 'my-video-app/local', type: 'list' }));
    const row = result.history?.find(item => item.url === url && ['error', 'review', 'complete'].includes(item.state));
    if (!row) return;
    assert.notEqual(row.state, 'error');
    if (!Number.isInteger(row.downloadId)) return;
    const item = await ui.evaluate(id => chrome.downloads.search({ id }).then(rows => rows[0]), row.downloadId);
    if (item?.state === 'complete' && item.exists && item.id === row.downloadId) return item;
    assert.notEqual(item?.state, 'interrupted');
  }, budget * 1000);
  const elapsedSec = (performance.now() - start) / 1000;
  const output = await realpath(download.filename);
  const relative = path.relative(await realpath(dest), output);
  assert(relative && !path.isAbsolute(relative) && !relative.split(path.sep).includes('..'));
  assert((await lstat(output)).isFile() && pageErrors === 0);
  await writeFile(path.join(arm, 'client.json'), JSON.stringify({
    elapsedSec, output, chrome: browser.version(), chromeExeSha256: EXE_SHA, extensionVersion: version,
    platform: process.platform, sandbox: true, proxyCanaryDenied: true, nativeSaveComplete: true,
  }), { flag: 'wx' });
} catch (error) {
  failure = { stage, type: ['AssertionError', 'Error', 'TypeError', 'TimeoutError'].includes(error?.name)
    ? error.name : 'UnexpectedFailure' };
} finally {
  try {
    await context?.close();
    if (profile) {
      assert(arm && path.dirname(profile) === arm && path.basename(profile).startsWith('chrome-owned-'));
      await rm(profile, { recursive: true, force: false, maxRetries: 3, retryDelay: 300 });
    }
  } catch {
    failure ??= { stage: 'driver_profile_close', type: 'Error' };
  }
}
if (failure) {
  if (arm) await writeFile(path.join(arm, 'client-failure.json'), JSON.stringify(failure), { flag: 'wx' }).catch(() => {});
  process.stderr.write('Private owned Chrome driver stopped.\n');
  process.exitCode = 1;
}
