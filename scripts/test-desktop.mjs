import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

process.chdir(fileURLToPath(new URL('../', import.meta.url)));
const python = process.env.PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const suites = ['desktop/test_engine.py', 'desktop/test_activity.py', 'desktop/test_concurrency.py',
  'desktop/test_v18_restore.py', 'tests/test_desktop_bundle.py', 'tests/test_antivirus_setup.py'];
let failed = false;
for (const test of suites) {
  console.log(test);
  const result = spawnSync(python, ['-B', test], { stdio: 'inherit' });
  if (result.error) { console.error(result.error.message); failed = true; continue; }
  if (result.status !== 0) failed = true;
}
if (failed) process.exitCode = 1;
