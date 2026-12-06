// Exercise the real installer, Chrome native messaging and the Windows uninstaller.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium } from 'playwright-core';

assert.equal(process.platform, 'win32');
const output = path.resolve('artifacts');
const setup = path.join(output, 'my-video-app-antivirus-setup-windows-x64.exe');
const installDir = path.join(process.env.LOCALAPPDATA, 'MyVideoApp', 'Antivirus Helper');
const legacyDir = path.join(process.env.LOCALAPPDATA, 'MyVideoApp', 'Antivirus');
const appRoot = process.env.MYVIDEOAPP_TEST_ROOT;
const python = appRoot
  ? path.join(appRoot, 'runtime', 'python', 'python.exe') : process.env.PYTHON ?? 'python';
assert(!appRoot || existsSync(python), `Missing desktop Python executable: ${python}`);
const registryName = 'HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\com.myvideoapp.antivirus';
const uninstallKey = 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\MyVideoApp.AntivirusHelper_is1';
assert.equal(existsSync(installDir), false, 'Run on an unused Windows test account');
assert.equal(existsSync(legacyDir), false, 'Run on an unused Windows test account');
const workspace = await mkdtemp(path.join(output, 'antivirus-setup-check-'));
const version = JSON.parse(await readFile('package.json', 'utf8')).version;
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const video = path.resolve('tests/fixtures/desktop-source.mp4');
const checks = [];
let browser, uninstaller, legacyInstalled = false;

function run(file, args) {
  const result = spawnSync(file, args, { encoding: 'utf8', timeout: 120_000, windowsHide: true });
  assert.equal(result.status, 0, result.error?.message || result.stderr || result.stdout);
}
const registryExists = key => spawnSync('reg.exe', ['query', key], { windowsHide: true }).status === 0;

try {
  browser = await chromium.launchPersistentContext(path.join(workspace, 'profile'), {
    channel: 'chromium', headless: true, ignoreDefaultArgs: ['--disable-extensions'],
    args: ['--enable-unsafe-extension-debugging'],
  });
  const cdp = await browser.browser().newBrowserCDPSession();
  async function load(name) {
    const directory = path.join(workspace, name);
    await mkdir(directory);
    await writeFile(path.join(directory, 'manifest.json'), JSON.stringify({
      manifest_version: 3, name, version: '1.0', permissions: ['nativeMessaging'],
    }));
    await writeFile(path.join(directory, 'probe.html'), '<!doctype html><title>Native helper connection test</title>');
    const { id } = await cdp.send('Extensions.loadUnpacked', { path: directory });
    const page = await browser.newPage();
    await page.goto(`chrome-extension://${id}/probe.html`);
    return { id, page };
  }
  async function request(page, fields) {
    return page.evaluate(fields => new Promise(resolve => {
      const port = chrome.runtime.connectNative('com.myvideoapp.antivirus');
      const finish = response => { clearTimeout(timeout); resolve(response); };
      const timeout = setTimeout(() => { finish({ error: 'Native messaging timed out' }); port.disconnect(); }, 80_000);
      port.onDisconnect.addListener(() => finish({ error: chrome.runtime.lastError?.message ?? 'Native host disconnected' }));
      port.onMessage.addListener(response => { finish(response); port.disconnect(); });
      port.postMessage({ ...fields, requestId: 'setup-validation', version: 1 });
    }), fields);
  }

  const allowed = await load('Allowed setup test');
  const other = await load('Unlisted setup test');
  run(python, ['-I', '-B', 'native/install.py', '--extension-id', allowed.id]);
  legacyInstalled = true;
  run(setup, ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', `/EXTENSIONID=${allowed.id}`, `/LOG=${path.join(output, 'antivirus-install.log')}`]);
  const uninstallerName = (await readdir(installDir)).find(name => /^unins\d+\.exe$/i.test(name));
  assert(uninstallerName && registryExists(uninstallKey), 'Windows must register the uninstaller');
  uninstaller = path.join(installDir, uninstallerName);
  const manifest = JSON.parse(await readFile(path.join(installDir, 'com.myvideoapp.antivirus.json'), 'utf8'));
  assert.deepEqual(manifest.allowed_origins, [`chrome-extension://${allowed.id}/`]);
  assert.equal(manifest.path, path.join(installDir, 'MyVideoAppAntivirusHost.exe'));
  run(python, ['-I', '-B', 'native/install.py', '--uninstall']);
  legacyInstalled = false;
  assert(registryExists(registryName), 'Removing the legacy helper must preserve the EXE helper registration');
  checks.push('installer registers the extension and retains registration when the old helper is removed');

  const status = await request(allowed.page, { action: 'status' });
  assert.equal(status.requestId, 'setup-validation', JSON.stringify(status));
  assert.equal(status.internalAvailable, true, JSON.stringify(status));
  const scan = await request(allowed.page, { action: 'scan', path: video });
  assert.equal(scan.sha256, sha256(await readFile(video)), JSON.stringify(scan));
  assert.equal(scan.internalScan?.status, 'no-signals', JSON.stringify(scan));
  assert.equal(scan.internalScan?.complete, true);
  checks.push('Chrome connects to the installed host and scans an owned video');

  const denied = await request(other.page, { action: 'status' });
  assert.match(denied.error, /forbidden|denied/i);
  checks.push('Chrome refuses native access to an unlisted extension');

  const unrelated = path.join(installDir, 'unrelated.txt');
  await writeFile(unrelated, 'keep this file');
  run(uninstaller, ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', `/LOG=${path.join(output, 'antivirus-uninstall.log')}`]);
  assert.equal(registryExists(registryName), false);
  assert.equal(registryExists(uninstallKey), false);
  assert.equal(existsSync(manifest.path), false);
  assert.equal(existsSync(path.join(installDir, 'runtime', 'python.exe')), false);
  assert.equal(await readFile(unrelated, 'utf8'), 'keep this file');
  assert.match((await request(allowed.page, { action: 'status' })).error, /not found|does not exist/i);
  checks.push('Windows uninstaller removes the helper and Chrome registration while preserving user files');

  await writeFile(path.join(output, 'ANTIVIRUS-SETUP-VALIDATION.json'), JSON.stringify({
    commit: process.env.GITHUB_SHA, version, platform: process.platform,
    sha256: sha256(await readFile(setup)), chromeAPIsMocked: false, checks,
  }, null, 2));
  console.log(`${checks.length} Windows antivirus installer checks passed.`);
} finally {
  await browser?.close();
  if (uninstaller && existsSync(uninstaller) && registryExists(uninstallKey)) {
    run(uninstaller, ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART']);
  }
  if (legacyInstalled) run(python, ['-I', '-B', 'native/install.py', '--uninstall']);
  await rm(workspace, { recursive: true, force: true });
}
