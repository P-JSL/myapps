#!/usr/bin/env python3
"""Owned Windows HLS preflight and exact two-path benchmark; no public origin."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

GB = 1_000_000_000
GIB = 1 << 30
FULL = 2 * GB
BLOCK = 1 << 20
PILOT_VIDEO_MIN = 2 * BLOCK
MAX_MANIFEST = 768 * 1024
HERE = Path(__file__).resolve().parent
ROOT_HASHES = {
    "A": ("b58be1507fc2d7cecb894c0fefd61846934300bb", "312d6ac9cabab3933548623abf99a90146c6abc9",
          "b8e79f100d02a660319c0b7efcb6d9183778ec6b", "bba246032121e43e90622162fcbdb19f10af2854"),
    "B": ("ac754226a1c46b168a05b88ca738cafaa97be398", "398b1c254c12bdc72adb5384e26b1ef706c9adbe",
          "3e56a0dcf9f35c5e738385c284e05fffbab6ddb7", "c0c793185393ec2a6790efd010bc5cfba9776b84"),
}
# Canonical installed-tree digests and options pages from published release ZIPs,
# not the source tree's generated extension assets (which differ).
EXTENSION_RELEASES = {
    "1.20.5": {
        "archiveSha256": "db0197fdb8a42659761466f3da7be0960099a0190ec48a29351c43713f0c6787",
        "treeSha256": "a15a40c852e6e2fb20cd04c7106570a1414bd7d15824e37be1ee3117f6b6c2f4",
        "optionsPage": "assets/4a849cb21cd6c7a5e1e3b134090ef1d7.html",
        "count": 49,
        "totalBytes": 7918100,
    },
    "1.20.6": {
        "archiveSha256": "d8dacea311e46907ed223eac50b3a08fa778c9f17b3a9193613af33f40a7b324",
        "treeSha256": "ed0a14c268ac335da3bdafac988fc910c1adf50977ccbeb81beb724a9b8e374d",
        "optionsPage": "assets/57dd604e8322242cc6a6ec58f416f195.html",
        "count": 51,
        "totalBytes": 7939680,
    },
}
SEGMENT = re.compile(r"s[0-9]{6}\.ts")
PATHNAME = re.compile(r"/hls/([0-9a-f]{32})/(index\.m3u8|s[0-9]{6}\.ts)")
EXISTING_MEDIA_HEADERS = ("Range", "If-Range", "If-Match", "If-None-Match",
                          "If-Modified-Since", "If-Unmodified-Since")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def regular(path: Path):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400


def trusted_dir(path: Path):
    # Fail closed on junction/symlink; inspect originals before .resolve().
    path = path.absolute()
    for item in (path, *path.parents):
        st = item.lstat()
        check(stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
              "A selected directory or one of its ancestors is not an ordinary directory.")
    return path.resolve(strict=True)


def sha_file(path: Path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_json(path, payload):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def bounded_cmd(values, timeout, **kwargs):
    proc = subprocess.run([str(x) for x in values], capture_output=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **kwargs)
    if proc.returncode:
        # Only this private local tool's errors are shown; inputs are owned fixtures.
        raise RuntimeError(f"{Path(str(values[0])).name} exit {proc.returncode}: {proc.stderr[-2500:]}")
    return proc.stdout


def gate_disk(root, minimum):
    free = shutil.disk_usage(root).free
    check(free >= minimum, f"Need {minimum / GIB:.1f} GiB free, found {free / GIB:.1f} GiB on benchmark volume.")
    return free


def git_blob(path):
    check(regular(path), "Packaged product file is not an ordinary file.")
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def validate_desktop(root, arm):
    root = trusted_dir(root)
    trusted_dir(root / "desktop")
    p = trusted_dir(root / "runtime" / "python") / "python.exe"
    for f in [p, root / "My Video App.exe", root / "desktop" / "main.py"]:
        check(regular(f), f"Missing or unsafe packaged member: {f.name}.")
    hashes = dict(zip(("engine.py", "concurrency.py", "storage.py", "main.py"), ROOT_HASHES[arm]))
    hashes.update({"missav.py": "01cf46bb0176e3c8999c68ba02c2b0e890061b91",
                   "activity.py": "0f4686b34886ab538a19ff012ef6c4208fbe91ef"})
    for name, expected in hashes.items():
        check(git_blob(root / "desktop" / name) == expected, f"Wrong desktop {name} for reference {arm}.")
    manifest_path = root / "APPMANIFEST.json"
    check(regular(manifest_path), "Missing verified package manifest.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_files = manifest.get("files", {})
    check(isinstance(expected_files, dict) and len(expected_files) > 3200 and isinstance(manifest.get("inputs"), list),
          "Bundled APPMANIFEST is incomplete.")
    # ZIP manifest file names may include archive root on older packages.
    expected = {k.removeprefix("MyVideoApp/"): v for k, v in expected_files.items()}
    check(len(expected) == len(expected_files), "Package manifest has conflicting aliases.")
    runtime = trusted_dir(root / "runtime")
    runtime_records = {}
    for directory, subdirs, names in os.walk(runtime, followlinks=False):
        for name in subdirs:
            path = Path(directory) / name
            st = path.lstat()
            check(stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
                  "Unexpected runtime directory link or junction.")
        for name in names:
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            check(regular(path) and rel in expected and not any(c in rel for c in ("\\", "\u0000")),
                  "Unexpected or unsafe runtime member.")
            digest = sha_file(path)
            check(digest == expected[rel], "Runtime byte digest disagrees with its bundled manifest.")
            check(rel.casefold() not in runtime_records, "Case-aliased runtime member.")
            runtime_records[rel.casefold()] = digest
    check({n.casefold() for n in expected if n.startswith("runtime/")} == set(runtime_records),
          "Incomplete bundled runtime.")
    for rel in ("My Video App.exe", *(f"desktop/{s}" for s in hashes)):
        check(rel in expected and sha_file(root / rel) == expected[rel],
              "Packaged launcher/product file digest mismatch.")
    return root, p, {"productGitBlobs": hashes, "runtimeCount": len(runtime_records),
                     "runtimeTreeSha256": hashlib.sha256(json.dumps(runtime_records, sort_keys=True).encode()).hexdigest(),
                     "runtimeInputsSha256": hashlib.sha256(json.dumps(manifest["inputs"], sort_keys=True).encode()).hexdigest()}


def validate_extension_release(root, version):
    """Require an unchanged exact official release after extracting its inner folder."""
    official = EXTENSION_RELEASES[version]
    root = trusted_dir(root)
    check(regular(root / "manifest.json"), "Select the unpacked inner MissAV extension folder with manifest.json.")
    mf = root / "manifest.json"
    check(mf.stat().st_size < 8192, "Unexpected extension manifest size.")
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    check(manifest.get("version") == version, "MissAV extension release version differs.")
    check(manifest.get("options_ui", {}).get("page") == official["optionsPage"],
          "Not the published release options page. Check that this is the Release ZIP, not a source checkout.")
    listing, seen = [], set()
    total = 0
    for base, dirs, files in os.walk(root, followlinks=False):
        for d in dirs:
            st = (Path(base) / d).lstat()
            check(stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
                  "Extension folder contains a link or reparse point.")
        for name in files:
            p = Path(base) / name
            relative = p.relative_to(root).as_posix()
            key = relative.casefold()
            check(regular(p) and key not in seen, "Extension tree contains a link, reparse point, or case alias.")
            seen.add(key)
            total += p.stat().st_size
            check(len(seen) <= official["count"] and total <= official["totalBytes"],
                  "Extra extension files or unexpected package size.")
            listing.append((relative, sha_file(p)))
    check(len(listing) == official["count"] and total == official["totalBytes"], "Incomplete official extension release.")
    actual = hashlib.sha256(json.dumps(sorted(listing), separators=(",", ":")).encode()).hexdigest()
    check(actual == official["treeSha256"], "Installed extension byte hashes differ from the official ZIP.")
    check(official["optionsPage"].casefold() in seen, "Options page missing from installed extension tree.")
    return root, {"version": version, "packageTreeSha256": actual, "officialArchiveSha256": official["archiveSha256"],
                  "optionsPage": official["optionsPage"], "files": len(listing)}


def probe_media(ffprobe, path):
    data = json.loads(bounded_cmd([ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe",
                                  "-show_streams", "-show_format", "-of", "json", path], 120))
    streams = data["streams"]
    check(len(streams) == 2 and {x["codec_type"] for x in streams} == {"video", "audio"},
          "Unexpected audio/video stream count.")
    v = next(s for s in streams if s["codec_type"] == "video")
    a = next(s for s in streams if s["codec_type"] == "audio")
    check(v["codec_name"] == "h264" and a["codec_name"] == "aac", "Output is not fixture H.264/AAC.")
    return {"video": [v["codec_name"], v["width"], v["height"]], "audio": [a["codec_name"], a["sample_rate"], a["channels"]],
            "duration": float(data["format"]["duration"])}


def stream_sig(ffmpeg, path, seconds):
    # Independent FULL decoded streams; no timestamps/container metadata in these hashes.
    out = bounded_cmd([ffmpeg, "-v", "error", "-nostdin", "-threads", "2", "-protocol_whitelist", "file,pipe",
                       "-i", path, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "rawvideo",
                       "-pix_fmt", "yuv420p", "-threads:v", "1", "-c:a", "pcm_s16le",
                       "-fps_mode:v", "passthrough", "-f", "streamhash", "-hash", "sha256", "-"], seconds)
    checks = {}
    for line in out.splitlines():
        matched = re.fullmatch(r"\d+,([va]),SHA256=([0-9a-f]{64})", line.strip())
        if matched:
            checks[matched[1]] = matched[2]
    check(set(checks) == {"v", "a"}, "Unable to obtain both full decoded SHA-256 hashes.")
    return checks


def packet_payload(ffprobe, file):
    rows = bounded_cmd([ffprobe, "-v", "error", "-show_packets", "-show_entries", "packet=size", "-of", "csv=p=0", file], 60)
    return sum(int(line.split(",", 1)[0]) for line in rows.splitlines() if line.split(",", 1)[0].isdigit())


class FixturePrepError(RuntimeError):
    """Fixed synthetic fixture phase, safe to put in the pilot report."""
    def __init__(self, step):
        self.step = step
        super().__init__(f"Owned fixture preparation blocked at {step}.")


@contextmanager
def fixture_step(step):
    try:
        yield
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as cause:
        raise FixturePrepError(step) from cause


def make_fixture(work, ffmpeg, ffprobe, min_bytes, smoke, encoder=None, *, seed_builder=None):
    width, height = (320, 180) if smoke else (1280, 720)
    seconds = 8
    with fixture_step("owned_directory"):
        folder = work / "fixture"
        folder.mkdir()
        seed = folder / "seed.mp4"
    if seed_builder is not None:
        with fixture_step("locked_wasm_seed"):
            check(encoder is None, "Choose exactly one owned seed producer.")
            seed_builder(seed, smoke)
            check(regular(seed) and 0 < seed.stat().st_size <= 24 * BLOCK, "Owned seed exceeds bounds.")
            encoder = "libx264-wasm-0.12.10"
    else:
        with fixture_step("native_encoder_inventory"):
            encoder_table = bounded_cmd([ffmpeg, "-hide_banner", "-encoders"], 20)
            encoder = encoder or next((e for e in ("libopenh264", "libx264")
                                       if re.search(r"\b"+e+r"\b", encoder_table)), None)
            check(encoder in ("libopenh264", "libx264") and re.search(r"\b"+encoder+r"\b", encoder_table),
                  "Need a previously installed FFmpeg with a usable H.264 encoder (libopenh264 or libx264).")
        with fixture_step("native_seed_encode"):
            noise = ",noise=alls=22:allf=t+u:all_seed=1234"
            preset = ["-preset", "ultrafast", "-sc_threshold", "0"] if encoder == "libx264" else []
            bounded_cmd([ffmpeg, "-v", "error", "-nostdin", "-filter_threads", "2", "-f", "lavfi", "-i",
                         f"testsrc2=size={width}x{height}:rate=24{noise}", "-f", "lavfi", "-i",
                         "sine=frequency=997:sample_rate=48000", "-t", seconds, "-map_metadata", "-1",
                         "-c:v", encoder, "-b:v", "1500k" if smoke else "14M", "-threads", "2",
                         "-pix_fmt", "yuv420p", "-g", "48", *preset, "-c:a", "aac", "-b:a", "128k", "-n", seed], 150)
    with fixture_step("seed_media_probe"):
        if seed_builder is not None:
            probe = probe_media(ffprobe, seed)
            check(probe["video"] == ["h264", width, height] and probe["audio"] == ["aac", "48000", 1]
                  and abs(probe["duration"] - seconds) <= .10, "Owned seed media identity differs.")
        seed_size = packet_payload(ffprobe, seed)
        check(seed_size > 0, "FFprobe returned no encoded fixture payload.")
        loops = max(2, math.ceil(min_bytes * 1.12 / seed_size))
        check(loops * seconds <= (900 if smoke else 7200),
              "Encoded rate is too low for a bounded fixture; choose a suitable FFmpeg encoder/configuration.")
    playlist = folder / "index.m3u8"
    with fixture_step("native_hls_stream_copy"):
        bounded_cmd([ffmpeg, "-v", "error", "-nostdin", "-stream_loop", loops - 1, "-i", seed, "-map",
                     "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "hls", "-hls_time", "4", "-hls_list_size",
                     "0", "-hls_playlist_type", "vod", "-hls_flags", "independent_segments+temp_file",
                     "-hls_segment_filename", "s%06d.ts", "-n", "index.m3u8"], 240 if smoke else 720, cwd=folder)
    with fixture_step("playlist_and_segment_identity"):
        body = playlist.read_bytes()
        check(len(body) < MAX_MANIFEST and body.startswith(b"#EXTM3U\n") and b"#EXT-X-ENDLIST\n" in body and
              not re.search(rb"#EXT-X-(?:KEY|SESSION-KEY|MAP|BYTERANGE)", body), "Fixture is not bounded, unencrypted VOD.")
        entries = []
        for line in body.decode("ascii").splitlines():
            if line and not line.startswith("#"):
                check(SEGMENT.fullmatch(line), "Unexpected media path in fixture playlist.")
                p = folder / line
                check(regular(p) and int(line[1:7]) == len(entries), "Bad segment order or unsafe file.")
                size = p.stat().st_size
                check(size > 0 and size % 188 == 0, "Expected positive whole MPEG-TS packets.")
                entries.append({"name": line, "bytes": size, "sha256": sha_file(p)})
        total = sum(x["bytes"] for x in entries)
        check(len(entries) >= 3 and total >= min_bytes, "Fixture below length guard.")
        if seed_builder is not None:
            check(len({x["sha256"] for x in entries}) == len(entries), "Owned segment bytes are not distinct.")
        info = {"profile": "owned-generic-hls-v1", "qualificationEligible": not smoke, "segments": entries,
                "servedAssetBytes": total, "plannedEncodedSeedBytes": seed_size * loops,
                "encoder": encoder, "repetitions": loops, "ffmpegSha256": sha_file(ffmpeg),
                "playlistSha256": hashlib.sha256(body).hexdigest(), "video": [width, height], "minimumSavedBytes": min_bytes}
        write_json(work / "fixture-manifest.json", info)
        return folder, body, info


@dataclass
class Arm:
    events: list = field(default_factory=list)
    active: int = 0


class LocalOrigin:
    def __init__(self, folder, playlist, info, delay_ms=0, *, verify_served_digests=False):
        self.folder, self.playlist = folder, playlist
        self.by_name = {x["name"]: x for x in info["segments"]}
        self.delay_ms = delay_ms
        self.verify_served_digests = verify_served_digests
        self.lock = threading.Lock()
        self.arms = {}
        origin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *_):
                pass

            def handle_owned(self, head=False):
                endpoint = PATHNAME.fullmatch(self.path)
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" or not endpoint:
                    self.send_error(404); return
                nonce, name = endpoint.groups()
                with origin.lock:
                    arm = origin.arms.get(nonce)
                    if arm:
                        arm.active += 1
                if arm is None:
                    self.send_error(404); return
                n = 0
                status = 500
                entry = origin.by_name.get(name)
                digest = hashlib.sha256() if origin.verify_served_digests and entry and not head else None
                rejection = next((h for h in EXISTING_MEDIA_HEADERS if h in self.headers), None)
                try:
                    if name != "index.m3u8" and entry is None:
                        status = 404
                        self.send_error(status); return
                    if rejection:
                        status = 416 if rejection in ("Range", "If-Range") else 412
                        self.send_error(status); return
                    if origin.delay_ms:
                        time.sleep(origin.delay_ms / 1000)
                    status = 200
                    self.send_response(status)
                    self.send_header("Content-Type", "video/mp2t" if entry else "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(entry["bytes"] if entry else len(origin.playlist)))
                    self.send_header("Cache-Control", "private, no-store, max-age=0")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    if head:
                        return
                    if entry:
                        p = origin.folder / name
                        check(regular(p) and p.stat().st_size == entry["bytes"], "Fixture changed during run.")
                        with p.open("rb") as f:
                            while chunk := f.read(BLOCK):
                                self.wfile.write(chunk)
                                n += len(chunk)
                                if digest is not None:
                                    digest.update(chunk)
                    else:
                        self.wfile.write(origin.playlist)
                        n = len(origin.playlist)
                    self.wfile.flush()
                except (OSError, RuntimeError):
                    pass  # Partial bodies remain in the audit; never count them as fresh full responses.
                finally:
                    with origin.lock:
                        arm.events.append({"object": name, "method": "HEAD" if head else "GET", "status": status,
                                           "sentBytes": n, "conditionalOrRange": rejection,
                                           "sentSha256": digest.hexdigest() if digest is not None else None})
                        arm.active -= 1

            def do_HEAD(self):
                self.handle_owned(head=True)

            def do_GET(self):
                self.handle_owned()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def register(self):
        nonce = secrets.token_hex(16)
        with self.lock:
            self.arms[nonce] = Arm()
        return nonce, f"http://127.0.0.1:{self.server.server_port}/hls/{nonce}/index.m3u8"

    def validate(self, nonce):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with self.lock:
                state = self.arms[nonce]
                if state.active == 0:
                    events = list(state.events)
                    break
            time.sleep(.02)
        else:
            raise RuntimeError("Origin still active after client save.")
        manifest = [x for x in events if x["object"] == "index.m3u8" and x["method"] == "GET"
                    and x["status"] == 200 and x["sentBytes"] == len(self.playlist)]
        check(manifest, "No complete manifest GET audited.")
        check(not any(x["conditionalOrRange"] or x["status"] != 200 for x in events), "Origin saw rejected/conditional requests.")
        good = Counter()
        for x in events:
            if x["object"] in self.by_name and x["method"] == "GET":
                check(x["sentBytes"] == self.by_name[x["object"]]["bytes"], "Incomplete source segment response detected.")
                if self.verify_served_digests:
                    check(x["sentSha256"] == self.by_name[x["object"]]["sha256"],
                          "Served bytes differ from the owned fixture digest.")
                good[x["object"]] += 1
        check(good == Counter({x: 1 for x in self.by_name}), "Not exactly one fresh full GET for each source segment.")
        return {"completePlaylistGETs": len(manifest), "bodyCount": sum(good.values()),
                "servedAssetDigestsVerified": self.verify_served_digests,
                "freshBodyBytes": sum(self.by_name[x]["bytes"] for x in good), "requestAudit": events}


def smoke_origin(work, ffmpeg, ffprobe, encoder):
    folder, playlist, info = make_fixture(work, ffmpeg, ffprobe, PILOT_VIDEO_MIN, True, encoder)
    opener = build_opener(ProxyHandler({}))
    # Positive: two fresh invocations of the exact fixture endpoint, with content hashes and no caching.
    with LocalOrigin(folder, playlist, info) as host:
        results = []
        for _ in range(2):
            nonce, url = host.register()
            with opener.open(url, timeout=5) as response:
                check(response.read() == playlist and "no-store" in response.headers["Cache-Control"], "Manifest not fresh.")
            for row in info["segments"]:
                with opener.open(url.rsplit("/", 1)[0] + "/" + row["name"], timeout=5) as r:
                    check(hashlib.file_digest(r, "sha256").hexdigest() == row["sha256"], "Served fixture hash mismatch.")
            results.append(host.validate(nonce))
        bad_nonce, bad_url = host.register()
        asset = bad_url.rsplit("/", 1)[0] + "/" + info["segments"][0]["name"]
        for url, headers, expected in [
            (bad_url.replace(bad_nonce, "0" * 32), {}, 404),
            (bad_url.rsplit("/", 1)[0] + "/s999999.ts", {}, 404),
            (asset, {"Range": "bytes=0-20"}, 416),
            (asset, {"If-None-Match": '"x"'}, 412),
        ]:
            try:
                opener.open(Request(url, headers=headers), timeout=4).close()
            except HTTPError as error:
                check(error.code == expected, "Wrong rejection status.")
            else:
                raise RuntimeError("Bad fixture request was not rejected.")
        no_fetch, _ = host.register()
        try:
            host.validate(no_fetch)
        except RuntimeError:
            pass
        else:
            raise RuntimeError("Empty audit unexpectedly qualified.")
    out = work / "reference.mp4"
    bounded_cmd([ffmpeg, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-i", folder / "index.m3u8",
                 "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-n", out], 60)
    media = probe_media(ffprobe, out)
    check(media["video"][1:] == info["video"], "Wrong remux rendition.")
    sig = stream_sig(ffmpeg, out, 60)
    from_hls = stream_sig(ffmpeg, folder / "index.m3u8", 60)
    check(from_hls == sig, "Remux did not preserve the entire decoded fixture.")
    write_json(work / "SMOKE.json", {"platform": sys.platform, "syntheticOnly": True, "qualifies": False,
                                   "fullArmsAudited": len(results), "assetBytes": info["servedAssetBytes"],
                                   "outputBytes": out.stat().st_size, "manifestSha256": info["playlistSha256"],
                                   "decoded": sig, "output": media, "negatives": 5})


def desktop_child(app_root, url, arm_dir, timeout):
    check(sys.platform == "win32", "Packaged GUI requires native Windows.")
    check(Path(sys.executable).samefile(app_root / "runtime" / "python" / "python.exe"), "Wrong bundled interpreter.")
    sys.path.insert(0, str(app_root / "desktop"))
    os.environ["QT_QPA_PLATFORM"] = "windows"
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from activity import ActivityLog
    from engine import Engine
    import main as gui
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    check(app.platformName() == "windows", "Qt did not use the native platform.")
    dest = arm_dir / "save"
    dest.mkdir()
    state = arm_dir / "state"
    activity = ActivityLog(state, version=gui.VERSION)
    engine = Engine(app_root, state, activity=activity)
    engine.save_settings({"download_folder": str(dest), "folder_confirmed": True, "output": "original",
                          "quality": "highest", "scan_after_download": False, "concurrent_downloads": 1,
                          "host_concurrent_downloads": 1})
    window = gui.MainWindow(engine)
    try:
        window.show()
        app.processEvents()
        check(window.isVisible() and int(window.winId()), "Native app window did not appear.")
        window.url_input.setText(url)
        started = time.perf_counter()
        QTest.mouseClick(window.download_button, Qt.MouseButton.LeftButton)
        deadline = time.monotonic() + timeout
        item = None
        while time.monotonic() < deadline:
            app.processEvents()
            if window.items:
                check(len(window.items) == 1, "Unexpected queued desktop job.")
                item = next(iter(window.items.values()))
                if item.stage in {"complete", "error", "cancelled"}:
                    break
            time.sleep(.02)
        elapsed = time.perf_counter() - started
        check(item is not None and item.stage == "complete", "Native app did not complete the owned download.")
        p = Path(item.filepath)
        check(p.parent.resolve() == dest.resolve() and regular(p), "Desktop output not in owned destination.")
        write_json(arm_dir / "client.json", {"elapsedSec": elapsed, "output": str(p), "guiVersion": gui.VERSION,
                                           "platform": app.platformName()})
    finally:
        window.cancel_for_shutdown()
        window.close()
        app.processEvents()


def verify_output(record, arm_dir, info, reference, options):
    p = Path(record.pop("output"))
    check(p.is_absolute() and regular(p) and trusted_dir(p.parent).is_relative_to((arm_dir / "save").resolve()),
          "Client returned a non-owned output path.")
    actual = probe_media(options.ffprobe, p)
    check(actual["video"][1:] == info["video"], "Output rendition does not match source.")
    check(abs(actual["duration"] - reference["duration"]) <= .20, "Output duration differs from reference.")
    size = p.stat().st_size
    check(size >= info["minimumSavedBytes"], "Stored output is smaller than required.")
    record.update(savedBytes=size, savedSha256=sha_file(p), probe=actual)
    too_slow = not (0 < record.get("elapsedSec", 0) < options.timeout + 10)
    check(not too_slow, "Client wall time is invalid/over the limit.")
    record["decoded"] = stream_sig(options.ffmpeg, p, options.timeout)
    return p


def windows_run(options, work):
    check(sys.platform == "win32", "This benchmark must run on native Windows.")
    check(options.pairs in range(1, 6), "Use one to five matched pairs per application.")
    check(not options.stable_only or options.small, "Stable-only mode is reserved for the tiny smoke.")
    if not options.small:
        gate_disk(work, 12 * GIB)
    if options.small:
        gate_disk(work, 300 * BLOCK)
    baseline = validate_desktop(options.desktop_base, "A")
    candidate = validate_desktop(options.desktop_candidate, "A" if options.stable_only else "B")
    check(baseline[2]["runtimeTreeSha256"] == candidate[2]["runtimeTreeSha256"] and
          baseline[2]["runtimeInputsSha256"] == candidate[2]["runtimeInputsSha256"],
          "Baseline and candidate runtime bytes or locked inputs differ.")
    check(baseline[0] != candidate[0] and baseline[0].parent == candidate[0].parent,
          "Put separately extracted baseline/candidate under one trusted parent directory.")
    locked_runtime = ("python/python.exe", "ffmpeg/ffmpeg.exe", "ffmpeg/ffprobe.exe")
    runtime_sha = {}
    for name in locked_runtime:
        left, right = (r[0] / "runtime" / name for r in (baseline, candidate))
        check(regular(left) and regular(right), "Required runtime file missing or unsafe.")
        actual = sha_file(left)
        check(actual == sha_file(right), "A/B packages do not have identical native binaries.")
        runtime_sha[name] = actual
    for key in ("runtimeCount", "runtimeTreeSha256", "runtimeInputsSha256"):
        check(baseline[2][key] == candidate[2][key], "The two packaged runtimes or dependency inputs differ.")
    ext = {}
    if options.extension_base or options.extension_candidate:
        check(options.extension_base and options.extension_candidate and options.playwright_root,
              "Both extracted extensions and an already installed pinned Playwright workspace are required.")
        for k, root, version in (("A", options.extension_base, "1.20.5"), ("B", options.extension_candidate, "1.20.6")):
            root, identity = validate_extension_release(root, version)
            ext[k] = (root, identity)
    check(options.client != "extension" or ext, "Missing extension inputs.")
    check(options.client != "both" or ext, "Both run requires two extensions.")
    folder, playlist, info = make_fixture(work, options.ffmpeg, options.ffprobe,
                                          PILOT_VIDEO_MIN if options.small else FULL, options.small, options.encoder)
    sys.stdout.flush()
    reference_media = probe_media(options.ffprobe, folder / "index.m3u8")
    reference_hash = stream_sig(options.ffmpeg, folder / "index.m3u8", options.timeout)
    products = ["desktop", "extension"] if options.client == "both" else [options.client]
    evidence = {"platform": "Windows", "scope": "owned generic HLS; not an external site",
                "qualifies": False, "timing": "GUI submit to app/browser file-complete; verification excluded",
                "sourceManifestSha256": sha_file(work / "fixture-manifest.json"), "nativeRuntimeSha256": runtime_sha,
                 "desktopRoots": [baseline[2], candidate[2]], "stableOnlySmoke": options.stable_only,
                "extensionTree": {k: v[1] for k, v in ext.items()},
                "originDelayMs": options.delay_ms, "requestedPairs": options.pairs, "armResults": []}
    with LocalOrigin(folder, playlist, info, options.delay_ms) as origin:
        for product in products:
            for i in range(options.pairs):
                for arm in ("AB" if i % 2 == 0 else "BA"):
                    gate_disk(work, 8 * GIB if not options.small else 260 * BLOCK)
                    directory = work / f"{product}-{i+1}-{arm}"
                    directory.mkdir()
                    nonce, url = origin.register()
                    env = {k: v for k, v in os.environ.items()
                           if k.lower() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}}
                    # Prevent proxy for the harness-owned loopback. No change to global environment.
                    env.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
                    if product == "desktop":
                        root, py, _identity = baseline if arm == "A" else candidate
                        appdata = directory / "localappdata"
                        appdata.mkdir()
                        env["LOCALAPPDATA"] = str(appdata)
                        bounded_cmd([py, "-I", "-B", __file__, "desktop-child", "--app-root", root,
                                     "--url", url, "--arm-dir", directory, "--timeout", options.timeout],
                                    options.timeout + 60, env=env)
                    else:
                        root, identity = ext[arm]
                        bounded_cmd([options.node, HERE / "extension-driver.mjs", options.playwright_root, root,
                                     identity["version"], identity["optionsPage"], url, directory, options.timeout],
                                    options.timeout + 90, env=env)
                    record = json.loads((directory / "client.json").read_text(encoding="utf-8"))
                    audit = origin.validate(nonce)
                    output = verify_output(record, directory, info, reference_media, options)
                    check(record["decoded"] == reference_hash, "Decoded source/video-audio fidelity guard failed.")
                    record.update(arm=arm, product=product, pair=i + 1,
                                  sourceAssetBytes=audit["freshBodyBytes"], sourceAssetCount=audit["bodyCount"])
                    write_json(directory / "origin-audit.json", audit)
                    write_json(directory / "evidence.json", record)
                    evidence["armResults"].append(record)
                    print(f"{product} {i+1}{arm}: {record['elapsedSec']:.3f}s, {record['savedBytes']} bytes", flush=True)
                    if not options.keep_output:
                        output.unlink()
                        # Private per-arm browser profile is closed/deleted by the driver.
    evidence["qualifies"] = not options.small and not options.stable_only and options.pairs >= 5
    import statistics
    evidence["comparison"] = {}
    for product in products:
        rows = [x for x in evidence["armResults"] if x["product"] == product]
        by_pair = [{r["arm"]: r for r in rows if r["pair"] == i + 1} for i in range(options.pairs)]
        check(all(x["A"]["savedBytes"] == x["B"]["savedBytes"] and
                  x["A"]["savedSha256"] == x["B"]["savedSha256"] for x in by_pair),
              "Within-app saved bytes/hash differ; no rated percentage.")
        if product == "extension":
            check(len({r["chrome"] for r in rows}) == 1, "Chrome changed between comparison arms.")
        if options.stable_only and product == "desktop":
            continue   # same package smoke, never print a desktop optimization percentage
        times = [(x["A"]["elapsedSec"], x["B"]["elapsedSec"]) for x in by_pair]
        evidence["comparison"][product] = {
            "pairs": times, "medianElapsedReductionPct": statistics.median([100*(1-b/a) for a,b in times]),
            "medianThroughputGainPct": statistics.median([100*(a/b-1) for a,b in times])}
    write_json(work / "WINDOWS-COMPARISON.json", evidence)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for command in ("smoke-origin", "windows-run"):
        a = sub.add_parser(command)
        a.add_argument("--workspace", type=Path, required=True, help="existing safe parent of a new owned test directory")
        a.add_argument("--ffmpeg", type=Path, required=True)
        a.add_argument("--ffprobe", type=Path, required=True)
        a.add_argument("--encoder", choices=("libx264", "libopenh264"))
        if command == "windows-run":
            a.add_argument("--desktop-base", type=Path, required=True)
            a.add_argument("--desktop-candidate", type=Path, required=True)
            a.add_argument("--extension-base", type=Path)
            a.add_argument("--extension-candidate", type=Path)
            a.add_argument("--playwright-root", type=Path)
            a.add_argument("--node", default="node")
            a.add_argument("--client", choices=("desktop", "extension", "both"), default="both")
            a.add_argument("--pairs", type=int, default=1)
            modes = a.add_mutually_exclusive_group()
            modes.add_argument("--small", action="store_true", default=True, help="tiny smoke (the default)")
            modes.add_argument("--full", dest="small", action="store_false", help="explicitly opt into 2 GB+ material")
            a.add_argument("--stable-only", action="store_true", help="two copies of stable desktop; smoke only")
            a.add_argument("--delay-ms", type=int, choices=(0, 30, 130), default=0)
            a.add_argument("--timeout", type=int, default=900)
            a.add_argument("--keep-output", action="store_true")
    a = sub.add_parser("desktop-child", help=argparse.SUPPRESS)
    a.add_argument("--app-root", type=Path, required=True)
    a.add_argument("--arm-dir", type=Path, required=True)
    a.add_argument("--url", required=True)
    a.add_argument("--timeout", type=int, required=True)
    args = p.parse_args()
    if args.cmd == "windows-run":
        check(60 <= args.timeout <= 2400, "Timeout out of bounds.")
    if args.cmd == "desktop-child":
        check(re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/hls/[0-9a-f]{32}/index\.m3u8", args.url),
              "The harness never opens a non-owned origin.")
        desktop_child(trusted_dir(args.app_root), args.url, trusted_dir(args.arm_dir), args.timeout)
    else:
        for attr in ("ffmpeg", "ffprobe"):
            original = getattr(args, attr).absolute()
            check(regular(original), "FFmpeg/FFprobe must be regular local files.")
            setattr(args, attr, original.resolve(strict=True))
        work = Path(tempfile.mkdtemp(prefix="myapps-owned-hls-", dir=trusted_dir(args.workspace)))
        print(f"Controlled local evidence: {work}", flush=True)
        if args.cmd == "smoke-origin":
            smoke_origin(work, args.ffmpeg, args.ffprobe, args.encoder)
        else:
            windows_run(args, work)


if __name__ == "__main__":
    main()

