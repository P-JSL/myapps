"""Exercise the packaged desktop engine with owned loopback media and Win32 handles."""
from collections import Counter
import argparse
import ctypes
from ctypes import wintypes
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--app-root", type=Path, required=True)
args, remaining = parser.parse_known_args()
ROOT = args.app_root.resolve(strict=True)
sys.path.insert(0, str(ROOT))
from desktop import engine  # noqa: E402

if not Path(engine.__file__).resolve().is_relative_to(ROOT):
    raise RuntimeError("Desktop engine must come from the unpacked bundle")
os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def binary(*parts):
    path = ROOT.joinpath("runtime", *parts)
    if not path.is_file():
        raise RuntimeError(f"Missing packaged binary: {path.name}")
    return path


class OwnedBundleTests(unittest.TestCase):
    def test_cancel_reaps_parent_and_job_descendant(self):
        if os.name != "nt":
            self.fail("This handle test must run on Windows")
        win = ctypes.WinDLL("kernel32", use_last_error=True)
        win.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        win.OpenProcess.restype = wintypes.HANDLE
        win.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        win.WaitForSingleObject.restype = wintypes.DWORD
        win.CloseHandle.argtypes = [wintypes.HANDLE]
        win.CloseHandle.restype = wintypes.BOOL
        child_code = (
            "from pathlib import Path\n"
            "import os,subprocess,sys,time\n"
            "child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(20)'])\n"
            "p=Path(sys.argv[1]); t=p.with_suffix('.tmp')\n"
            "t.write_text(f'{os.getpid()} {child.pid}',encoding='ascii');t.replace(p)\n"
            "time.sleep(20)\n"
        )
        with tempfile.TemporaryDirectory(prefix="owned-process-") as work:
            pids = Path(work) / "ready.txt"
            cancel = threading.Event()
            handles = []
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    object.__new__(engine.Engine)._run,
                    [str(binary("python", "python.exe")), "-I", "-B", "-c", child_code, str(pids)],
                    cancel,
                    timeout=12,
                )
                try:
                    deadline = time.monotonic() + 8
                    while not pids.exists() and not future.done() and time.monotonic() < deadline:
                        time.sleep(0.025)
                    self.assertTrue(pids.is_file(), "Job fixture never announced process IDs")
                    for pid in map(int, pids.read_text(encoding="ascii").split()):
                        h = win.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
                        self.assertTrue(h, ctypes.get_last_error())
                        handles.append(h)
                        self.assertEqual(win.WaitForSingleObject(h, 0), 0x102)  # WAIT_TIMEOUT: alive
                    self.assertEqual(len(handles), 2)
                    cancel.set()
                    with self.assertRaises(engine.DownloadCancelled):
                        future.result(timeout=8)
                    for h in handles:
                        self.assertEqual(win.WaitForSingleObject(h, 5000), 0)  # WAIT_OBJECT_0: exited
                finally:
                    cancel.set()
                    for h in handles:
                        win.CloseHandle(h)

    def test_real_loopback_hls_then_changed_verification_response(self):
        ffmpeg = binary("ffmpeg", "ffmpeg.exe")
        ffprobe = binary("ffmpeg", "ffprobe.exe")
        with tempfile.TemporaryDirectory(prefix="owned-windows-hls-") as directory:
            work = Path(directory).resolve()
            source = work / "media"
            source.mkdir()
            canonical = Path(__file__).resolve().parent / "fixtures" / "desktop-source.mp4"
            self.assertTrue(canonical.is_file())
            subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-stream_loop", "1", "-i", canonical,
                            "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "hls",
                            "-hls_time", "1", "-hls_list_size", "0", str(source / "owned.m3u8")],
                           check=True, timeout=40)
            files = {path.name: path.read_bytes() for path in source.iterdir()}
            self.assertGreaterEqual(sum(name.endswith(".ts") for name in files), 2)
            seen = []
            lock = threading.RLock()
            meetings = Counter()

            class Origin(BaseHTTPRequestHandler):
                def do_GET(self):
                    with lock:
                        parts = self.path.split("/")
                        filename = parts[-1]
                        if len(parts) != 3 or parts[1] not in ("normal", "changed") or filename not in files:
                            self.send_error(404)
                            return
                        group = parts[1]
                        meetings[group, filename] += 1
                        ordinal = meetings[group, filename]
                        body = files[filename]
                        changed = group == "changed" and filename == "owned.m3u8" and ordinal >= 4
                        if changed:
                            body = body.replace(b"#EXTM3U\n", b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="no-key"\n', 1)
                        seen.append((group, filename, ordinal, len(body), changed,
                                     self.headers.get("If-None-Match"), self.headers.get("If-Modified-Since"),
                                     hashlib.sha256(body).hexdigest()))
                    self.send_response(200)
                    self.send_header("Cache-Control", "no-store, max-age=0")
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl" if filename.endswith(".m3u8") else "video/mp2t")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *_):
                    pass

            output = work / "saved"
            output.mkdir()
            state = work / "state"
            state.mkdir()
            app = engine.Engine(ROOT, state)
            with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
                serving = threading.Thread(target=server.serve_forever, daemon=True)
                serving.start()
                base = f"http://127.0.0.1:{server.server_port}"
                try:
                    result = app.download(engine.DownloadRequest(f"{base}/normal/owned.m3u8", output, output="mp4"),
                                          lambda _: None, threading.Event())
                    generated = Path(result.filepath)
                    self.assertTrue(generated.is_file())
                    meta = subprocess.check_output([ffprobe, "-v", "error", "-show_entries",
                                                    "stream=codec_name,codec_type", "-of", "json", generated], timeout=25)
                    streams = {(s["codec_type"], s["codec_name"]) for s in json.loads(meta)["streams"]}
                    self.assertEqual(streams, {("video", "h264"), ("audio", "aac")})
                    with self.assertRaisesRegex(engine.EngineError, "암호화"):
                        app.download(engine.DownloadRequest(f"{base}/changed/owned.m3u8", output, output="mp4"),
                                     lambda _: None, threading.Event())
                    self.assertEqual(list(output.glob("*.mp4")), [generated])
                finally:
                    server.shutdown()
                    serving.join(5)
            normal = [row for row in seen if row[0] == "normal"]
            changed = [row for row in seen if row[0] == "changed"]
            self.assertGreaterEqual(sum(row[1] == "owned.m3u8" for row in normal), 2)
            self.assertEqual(sorted((row[1], row[3], row[7]) for row in normal if row[1].endswith(".ts")),
                             sorted((name, len(body), hashlib.sha256(body).hexdigest())
                                    for name, body in files.items() if name.endswith(".ts")))
            self.assertEqual([row[4] for row in changed], [False, False, False, True])
            self.assertTrue(all(row[1] == "owned.m3u8" for row in changed))
            self.assertTrue(all(row[5:7] == (None, None) for row in seen))
            print(f"Owned freshness: normal GETs={len(normal)}, changed GETs={len(changed)}; changed consumed at 4, no media after rejection.")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    name = "desktop._verification_exit_wake"
    test_file = Path(__file__).resolve().parents[1] / "desktop" / "test_exit_wake.py"
    spec = importlib.util.spec_from_file_location(name, test_file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(OwnedBundleTests))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 8 and not result.skipped else 1)
