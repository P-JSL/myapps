import { createHash } from 'node:crypto';
import { lstatSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, isAbsolute, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const glueSha = '67a48f11645f85439f3fde4f2119042c16b374b910206b7a7a24f342e28dcae3';
const wasmSha = '9f57947a5bd530d8f00c5b3f2cb2a3492faa7e5d823315342d6a8656d0a6b7b7';
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');

function readVerified(file, size, expected) {
  const st = lstatSync(file);
  if (!st.isFile() || st.isSymbolicLink() || st.size !== size) throw new Error('Invalid fixture tool shape.');
  const bytes = readFileSync(file);
  if (bytes.length !== size || sha(bytes) !== expected) throw new Error('Invalid fixture tool digest.');
  return bytes;
}

async function main() {
  const [staging, profile, output, ...rest] = process.argv.slice(2);
  if (rest.length || !staging || !isAbsolute(staging) || !['tiny', 'full'].includes(profile) ||
      !output || !isAbsolute(output) || basename(output) !== 'seed.mp4') {
    throw new Error('Fixed synthetic seed arguments required.');
  }
  const glue = join(staging, 'ffmpeg-core.mjs');
  readVerified(glue, 111804, glueSha);
  const wasm = readVerified(join(staging, 'ffmpeg-core.wasm'), 32232419, wasmSha);
  // The official non-threaded browser glue requires this worker location even with explicit WASM bytes.
  globalThis.self = { location: { href: pathToFileURL(glue).href } };
  const { default: makeCore } = await import(pathToFileURL(glue).href);
  const core = await makeCore({ wasmBinary: new Uint8Array(wasm) });
  core.setTimeout(120000);
  const size = profile === 'tiny' ? '320x180' : '1280x720';
  const rate = profile === 'tiny' ? '1500k' : '14M';
  const status = core.exec('-v', 'error', '-nostdin', '-filter_threads', '1', '-protocol_whitelist', 'file,pipe',
    '-f', 'lavfi', '-i', 'testsrc2=size=' + size + ':rate=24,noise=alls=22:allf=t+u:all_seed=1234',
    '-f', 'lavfi', '-i', 'sine=frequency=997:sample_rate=48000',
    '-t', '8', '-map_metadata', '-1', '-c:v', 'libx264', '-b:v', rate, '-threads', '1',
    '-pix_fmt', 'yuv420p', '-g', '48', '-preset', 'ultrafast', '-sc_threshold', '0',
    '-c:a', 'aac', '-b:a', '128k', '/owned-seed.mp4');
  if (status !== 0) throw new Error('Owned seed media encode failed.');
  const seed = core.FS.readFile('/owned-seed.mp4');
  if (seed.length < 1_000_000 || seed.length > 24 * 1024 * 1024) throw new Error('Owned seed size out of bounds.');
  writeFileSync(output, seed, { flag: 'wx' });
}

try {
  await main();
} catch {
  process.stderr.write('Locked synthetic seed generation failed.\n');
  process.exitCode = 1;
}
