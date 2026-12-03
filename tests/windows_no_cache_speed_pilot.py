"""Matched Windows desktop Engine timing using only an owned loopback fixture."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import hashlib
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from xml.etree import ElementTree

BASE = "648e5e43430c545c90a4602f3f4acff8bbc36ae8"
CANDIDATE = "a904219a89ec9a47769f01d957173fde9d6e08d8"
ENGINE_SHA = {
    "base": "3ae989758f63208a5264af1cf6ede99afe74b409dfacca72131ef402cb7ae2c5",
    "candidate": "31a9b6b6cf2e243710b87925f591b045ca761ce8ea72545eb65d71c5d0426379",
}
SEED_SHA = "002cc5ef70ec9faed88d6220f075131f010dea2424a89e5062be938f86383692"
CASE_SPECS = (
    ("delayed-hls", "media.m3u8", 130, 1),
    ("delayed-dash", "owned.mpd", 130, 1),
    ("immediate-mp4", "owned.mp4", 0, 1),
    ("delayed-hls-four", "master.m3u8", 130, 4),
)
MEDIA_SUFFIXES = {".ts", ".m4s", ".mp4"}
MIMES = {".ts": "video/mp2t", ".m4s": "application/octet-stream", ".mp4": "video/mp4",
         ".m3u8": "application/vnd.apple.mpegurl", ".mpd": "application/dash+xml"}
COUNT = 5
now_ns = time.perf_counter_ns


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha_bytes(body):
    return hashlib.sha256(body).hexdigest()


def sha_file(path):
    with Path(path).open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def safe_detail(exc):
    return re.sub(r"(?i)(?:[a-z]:[\\/]|https?://)\S*", "[redacted]", str(exc))[-1000:]


def canonical_hash(value):
    return sha_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii"))


def run_tool(args, timeout=30, cwd=None):
    cp = subprocess.run([str(a) for a in args], capture_output=True, timeout=timeout, cwd=cwd)
    if cp.returncode:
        raise RuntimeError(f"{Path(args[0]).name} returned {cp.returncode}")
    return cp.stdout


def bin_path(root, relative):
    path = root / "runtime" / relative
    require(path.is_file(), f"Missing bundled {Path(relative).name}")
    return path


def bundle_identity(root, edition):
    manifest = json.loads((root / "APPMANIFEST.json").read_bytes())
    hashes = manifest["files"]
    for key in ("desktop/engine.py", "desktop/concurrency.py", "desktop/storage.py",
                "runtime/python/python.exe", "runtime/ffmpeg/ffmpeg.exe", "runtime/ffmpeg/ffprobe.exe"):
        require(sha_file(root / key) == hashes[key], f"{edition} {key} disagrees with bundle manifest")
    require(hashes["desktop/engine.py"] == ENGINE_SHA[edition], f"{edition} engine not pinned")
    runtime = {k: v for k, v in hashes.items() if k.startswith("runtime/")}
    require(runtime and all(sha_file(root / key) == digest for key, digest in runtime.items()),
            f"{edition} unpacked runtime does not match the pinned manifest")
    return {"engine_sha256": hashes["desktop/engine.py"],
            "concurrency_sha256": hashes["desktop/concurrency.py"],
            "storage_sha256": hashes["desktop/storage.py"],
            "runtime_sha256": canonical_hash(runtime),
            "runtime_member_count": len(runtime),
            "inputs_sha256": canonical_hash(manifest["inputs"]),
            "python_sha256": hashes["runtime/python/python.exe"],
            "ffmpeg_sha256": hashes["runtime/ffmpeg/ffmpeg.exe"],
            "ffprobe_sha256": hashes["runtime/ffmpeg/ffprobe.exe"]}


def fixture(root, source, work):
    require(sha_file(source) == SEED_SHA, "Owned fixture does not match pinned SHA-256")
    ffmpeg = bin_path(root, "ffmpeg/ffmpeg.exe")
    # dashenc locates segment output from the last slash in the MPD URL;
    # native Windows paths can use backslashes. Keep all outputs inside the
    # fixture cwd and name every DASH segment explicitly.
    run_tool((ffmpeg, "-v", "error", "-nostdin", "-stream_loop", "23", "-i", source.as_posix(),
              "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "owned.mp4"), cwd=work)
    run_tool((ffmpeg, "-v", "error", "-nostdin", "-i", "owned.mp4", "-c", "copy", "-f", "hls",
              "-hls_time", "1", "-hls_list_size", "0", "-hls_segment_filename", "chunk-%03d.ts",
              "media.m3u8"), cwd=work)
    run_tool((ffmpeg, "-v", "error", "-nostdin", "-i", "owned.mp4", "-c", "copy", "-f", "dash",
              "-seg_duration", "1", "-use_template", "0", "-use_timeline", "0", "-dash_segment_type", "mp4",
              "-init_seg_name", "init-stream$RepresentationID$.m4s",
              "-media_seg_name", "chunk-stream$RepresentationID$-$Number%05d$.m4s",
              "owned.mpd"), cwd=work)
    (work / "master.m3u8").write_bytes(
        b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=480000,RESOLUTION=320x180,CODECS="avc1.64001f,mp4a.40.2"\nmedia.m3u8\n')
    data = {p.name: p.read_bytes() for p in work.iterdir() if p.is_file() and p.suffix in MIMES}
    hls = sorted(k for k in data if k.endswith(".ts"))
    dash = sorted(k for k in data if k.endswith(".m4s"))
    vs = [n for n in dash if n.startswith("chunk-stream0-")]
    aas = [n for n in dash if n.startswith("chunk-stream1-")]
    require(len(hls) >= 16, "Too few HLS segments for this timing pilot")
    require(len(vs) >= 12 and len(aas) >= 12 and len(dash) == len(vs) + len(aas) + 2,
            f"Unexpected DASH fixture counts: video={len(vs)} audio={len(aas)} total={len(dash)}")
    expected = {"media.m3u8": hls, "master.m3u8": hls, "owned.mpd": dash, "owned.mp4": ["owned.mp4"]}
    for filename in ("media.m3u8", "master.m3u8"):
        for line in data[filename].decode("ascii").splitlines():
            if line and not line.startswith("#"):
                require(line in data, "HLS must use declared relative assets only")
            else:
                require("URI=" not in line, "Unexpected alternate URI in HLS fixture")
    links = set()
    for item in ElementTree.fromstring(data["owned.mpd"]).iter():
        tag = item.tag.rsplit("}", 1)[-1]
        require(tag not in ("Location", "PatchLocation", "BaseURL", "SegmentTemplate", "SegmentBase"),
                "DASH must use only explicit relative SegmentList entries")
        require(all(k.rsplit("}", 1)[-1] != "href" for k in item.attrib),
                "Unexpected alternate URI in DASH fixture")
        for attr in ("media", "sourceURL"):
            if attr in item.attrib:
                links.add(item.attrib[attr])
    require(links == set(dash), "DASH asset set disagrees with manifest SegmentList")
    return data, expected


class Origin(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True
    block_on_close = False

    def __init__(self, data):
        super().__init__(("127.0.0.1", 0), Handler)
        self.data = data
        self.lock = threading.Lock()
        self.scopes = {}
        self.rows = []
        self.errors = 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.reply(False)

    def do_GET(self):
        self.reply(True)

    def reply(self, is_get):
        parsed = urlsplit(self.path)
        bits = parsed.path.split("/")
        origin = self.server
        now = now_ns()
        if (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or len(bits) != 3
                or bits[1] not in origin.scopes or bits[2] not in origin.data):
            with origin.lock:
                origin.errors += 1
            self.send_error(404)
            return
        scope, filename = bits[1:]
        blob = origin.data[filename]
        supplied_range = self.headers.get("Range")
        conditional = any(self.headers.get(k) is not None for k in
                          ("If-None-Match", "If-Modified-Since", "If-Range", "If-Match", "If-Unmodified-Since"))
        status, first, last = 200, 0, len(blob) - 1
        if supplied_range:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", supplied_range)
            if not match or int(match[1]) > last or (match[2] and int(match[2]) < int(match[1])):
                status, first, last = 416, 0, -1
            else:
                status, first = 206, int(match[1])
                if match[2]:
                    last = min(last, int(match[2]))
        body = blob[first:last + 1]
        if origin.scopes[scope]:
            time.sleep(origin.scopes[scope] / 1000)
        sent = 0
        start_body = end_body = None
        digest = hashlib.sha256()
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", MIMES[Path(filename).suffix])
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {first}-{last}/{len(blob)}")
            self.end_headers()
            if is_get:
                for offset in range(0, len(body), 16384):
                    part = body[offset:offset + 16384]
                    start_body = start_body or now_ns()
                    self.wfile.write(part)
                    sent += len(part)
                    digest.update(part)
                    end_body = now_ns()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        finally:
            with origin.lock:
                origin.rows.append((scope, filename, is_get, now, status, first, last, conditional,
                                    sent, digest.hexdigest(), start_body, end_body))


class Audit:
    def __init__(self):
        self.flags = []
        self.lock = threading.Lock()

    def emit(self, event, **fields):
        if event in ("track.reused", "download.retry"):
            with self.lock:
                self.flags.append(event)

    def exception(self, *_args, **_fields):
        pass


def phase_module():
    path = Path(__file__).resolve().with_name("windows_no_cache_phase_tracer.py")
    spec = importlib.util.spec_from_file_location("windows_no_cache_phase_tracer", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def worker(root, folder, task):
    sys.path.insert(0, str(root))
    from desktop import engine
    import yt_dlp
    from yt_dlp.version import __version__ as ytdlp_version

    url = urlsplit(task["origin"])
    require(url.scheme == "http" and url.hostname == "127.0.0.1" and url.port
            and not (url.username or url.password or url.path or url.query or url.fragment),
            "Worker origin must be this local fixture")
    require(Path(engine.__file__).resolve() == (root / "desktop" / "engine.py").resolve(),
            "Desktop engine did not import from the unpacked bundle")
    require(Path(yt_dlp.__file__).resolve().is_relative_to(root / "runtime" / "python"),
            "Downloader did not import from the unpacked bundle")
    require(sys.version_info[:3] == (3, 13, 17) and ytdlp_version == "2026.10.21", "Unexpected bundled versions")

    # Observe, do not implement or replace the actual native downloader. The
    # isolated extraction child remains entirely unmodified.
    recorder = None
    if task.get("phase_probe"):
        require(len(task["scopes"]) == 1, "Phase probe is single job only")
        recorder = phase_module().Recorder(engine.Engine)
    original_dl = yt_dlp.YoutubeDL.dl
    intervals = {}
    lock = threading.Lock()

    def measured(self, filename, info, *args, **kwargs):
        parsed = urlsplit(info["url"])
        require(parsed.scheme == "http" and parsed.netloc == url.netloc, "Unexpected transfer origin")
        key = parsed.path.split("/")[1]
        if key not in task["scopes"]:
            raise RuntimeError("Unexpected transfer job scope")
        selected = {k: info.get(k) for k in ("format_id", "protocol", "width", "height", "fps", "vcodec", "acodec")}
        selected["fragment_count"] = len(info.get("fragments") or [])
        selected["workers"] = self.params["concurrent_fragment_downloads"]
        before = now_ns()
        try:
            return original_dl(self, filename, info, *args, **kwargs)
        finally:
            after = now_ns()
            with lock:
                intervals.setdefault(key, []).append((before, after, selected))

    audit = Audit()
    app = engine.Engine(root, folder / "state", activity=audit, resources=engine.ResourceBudget())
    app.save_settings({"concurrent_downloads": 4, "host_concurrent_downloads": 4})
    barrier = threading.Barrier(len(task["scopes"]) + 1, timeout=15)
    cancel = threading.Event()
    watchdog = threading.Timer(38, cancel.set)
    watchdog.daemon = True
    ffmpeg = bin_path(root, "ffmpeg/ffmpeg.exe")
    ffprobe = bin_path(root, "ffmpeg/ffprobe.exe")

    def download(key):
        output = folder / key
        output.mkdir()
        require(not list(output.iterdir()), "Output folder not empty")
        request = engine.DownloadRequest(f'{task["origin"]}/{key}/{task["filename"]}', output,
                                         quality="highest", output="mp4", scan=False)
        barrier.wait()
        value = app.download(request, lambda _: None, cancel)
        path = Path(value.filepath).resolve()
        require(path.is_relative_to(output) and path.suffix == ".mp4" and path.is_file()
                and list(output.iterdir()) == [path], "Final file or staging cleanup mismatch")
        return path

    yt_dlp.YoutubeDL.dl = measured
    try:
        watchdog.start()
        with recorder.observing() if recorder else nullcontext():
            with ThreadPoolExecutor(max_workers=len(task["scopes"])) as executor:
                futures = [executor.submit(download, key) for key in task["scopes"]]
                started = now_ns()
                barrier.wait()
                paths = [future.result() for future in futures]
                ended = now_ns()
    finally:
        watchdog.cancel()
        yt_dlp.YoutubeDL.dl = original_dl

    require(not audit.flags, "Resume/retry path entered")
    require(all(g["used"] == 0 and g["waiting"] == 0 for g in app.resources.snapshot().values()),
            "A resource lease leaked")
    proofs = {}
    verifying = now_ns()
    for path, key in zip(paths, task["scopes"], strict=True):
        check = run_tool((ffprobe, "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels",
                          "-of", "json", path), timeout=10)
        streams = json.loads(check)["streams"]
        require({(v["codec_type"], v["codec_name"]) for v in streams} == {("video", "h264"), ("audio", "aac")}
                and len(streams) == 2, "Output stream selection changed")
        packets = run_tool((ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-map", "0:a:0",
                            "-c", "copy", "-f", "streamhash", "-hash", "sha256", "-"), timeout=10)
        lines = packets.decode("ascii").splitlines()
        require(len(lines) == 2 and all(re.fullmatch(r"[01],[va],SHA256=[a-fA-F0-9]{64}", x) for x in lines),
                "Unexpected elementary stream hash output")
        proofs[key] = {"sha256": sha_file(path), "streams": streams, "av_sha256": lines, "bytes": path.stat().st_size}
        path.unlink()
        path.parent.rmdir()
    require(set(intervals) == set(task["scopes"]), "Missing downloader intervals")
    observed = {"whole_ns": ended - started, "dl": intervals, "outputs": proofs,
                "settings_concurrent_downloads": 4, "meta": [3, 13, 17, ytdlp_version]}
    if recorder:
        observed["phases"] = recorder.summary(started, ended, intervals, now_ns() - verifying)
    return observed


def overlap_peak(rows):
    changes = [(row[3], 1) for row in rows] + [(row[11], -1) for row in rows]
    current = peak = 0
    for _, change in sorted(changes):
        current += change
        peak = max(peak, current)
    return peak


def experiment(origin, root, label, group, filename, delay, jobs, expected, temporary, phase_probe=False):
    ordinal = f"job-{group}-{label}"
    keys = [f"{ordinal}-{n}" for n in range(jobs)]
    for key in keys:
        origin.scopes[key] = delay
    task = {"origin": f"http://127.0.0.1:{origin.server_port}", "filename": filename, "scopes": keys,
            "phase_probe": phase_probe}
    with tempfile.TemporaryDirectory(prefix="arm-", dir=temporary) as folder:
        command = [str(bin_path(root, "python/python.exe")), "-I", "-B", str(Path(__file__).resolve()),
                   "--worker-root", str(root), "--worker-state", folder]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                stdout, stderr = proc.communicate(json.dumps(task).encode("ascii"), timeout=55)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
                proc.kill()
                proc.communicate(timeout=4)
                raise RuntimeError(f"{ordinal} worker exceeded 55 seconds") from None
            require(proc.returncode == 0, f"{ordinal} worker failed: {stderr.decode('utf-8', 'replace').strip()[-1000:]}")
        obs = json.loads(stdout)

    with origin.lock:
        seen = [row for row in origin.rows if row[0] in keys]
        require(not origin.errors and seen, f"{ordinal} had an unexpected origin request")
    require(all(row[4] in (200, 206) and not row[7] for row in seen), f"{ordinal} invalid or conditional response")
    all_body = []
    counts = {}
    checks = []
    tracked = []
    expected_media = Counter((f, len(origin.data[f]), sha_bytes(origin.data[f])) for f in expected)
    for key in keys:
        windows = obs["dl"][key]
        # perf_counter is system-wide on supported Python/Windows. Classify
        # requests against the original native downloader call, not extension.
        is_in_dl = lambda row: any(start <= row[3] <= end for start, end, _ in windows)
        rows = [row for row in seen if row[0] == key]
        trans = [r for r in rows if r[2] and Path(r[1]).suffix in MEDIA_SUFFIXES and is_in_dl(r)]
        metaget = [r for r in rows if r[2] and Path(r[1]).suffix in (".m3u8", ".mpd") and not is_in_dl(r)]
        require(Counter((r[1], r[8], r[9]) for r in trans) == expected_media
                and all(r[5] == 0 and r[6] == len(origin.data[r[1]]) - 1 and r[10] and r[11] for r in trans),
                f"{ordinal} transfer coverage mismatch: got {len(trans)} bodies, expected {len(expected)}")
        require(all(r[8] == len(origin.data[r[1]]) and r[9] == sha_bytes(origin.data[r[1]]) for r in rows
                    if r[2] and Path(r[1]).suffix in (".m3u8", ".mpd")),
                f"{ordinal} manifest was not a fresh complete origin body")
        if filename == "media.m3u8":
            require(sum(r[1] == filename and r[4] == 200 for r in metaget) >= 2,
                    f"{ordinal} lost fresh direct HLS validation GET")
        require(all(row[3] < now_ns() for row in rows), "Counter sanity failure")
        all_body.extend(trans)
        counts[f"job{len(counts) + 1}"] = {"get": sum(r[2] for r in rows), "head": sum(not r[2] for r in rows),
                                            "metadata_manifest_get": len(metaget),
                                            "transfer_get": len(trans), "transfer_206": sum(r[4] == 206 for r in trans)}
        tracked.extend(windows)
        checks.append({"media_sha256": canonical_hash(sorted((r[1], r[8], r[9]) for r in trans)),
                       "output": obs["outputs"][key],
                       "selection": [{k: v for k, v in track.items() if k != "workers"} for _, _, track in windows]})

    peak = overlap_peak(all_body)
    require(0 < peak <= 16, f"{ordinal} exceeded 16 simultaneous media responses (observed {peak})")
    observed = {"whole_ns": obs["whole_ns"],
                "dl_interval_ns": max(t[1] for t in tracked) - min(t[0] for t in tracked),
                "origin_interval_ns": max(r[11] for r in all_body) - min(r[10] for r in all_body),
                "origin_peak_active": peak, "origin_payload_bytes": sum(r[8] for r in all_body),
                "workers": sorted(t[2]["workers"] for t in tracked), "requests": counts,
                "integrity": checks}
    if phase_probe:
        phases = obs["phases"]
        require(phases["covered_union_ns"] + phases["residual_ns"] == obs["whole_ns"],
                "Stage union does not match whole elapsed time")
        observed["phases"] = phases
    return observed


def controller(args):
    base, cand = args.base.resolve(strict=True), args.candidate.resolve(strict=True)
    require(os.name == "nt", "This pilot is Windows-only")
    roots = {"base": base, "candidate": cand}
    ids = {name: bundle_identity(root, name) for name, root in roots.items()}
    require(ids["base"]["runtime_sha256"] == ids["candidate"]["runtime_sha256"]
            and ids["base"]["inputs_sha256"] == ids["candidate"]["inputs_sha256"], "Packaged runtime bytes differ")
    summary = {"schema": 1, "completed": False, "baseline": BASE, "candidate": CANDIDATE,
               "system": {"os": platform.system(), "release": platform.release(), "version": platform.version(),
                          "logical_cpus": os.cpu_count(), "runner_image": os.environ.get("ImageOS"),
                          "image_version": os.environ.get("ImageVersion")},
               "timing": "Engine submit to all outputs saved; dl and origin payload intervals tracked separately",
               "ratio": "100*(median(base_elapsed/candidate_elapsed)-1); equal origin bytes",
               "runtime": ids, "cases": []}
    if args.phase_probe:
        summary.update({"schema": 2, "phase_probe_not_for_performance_acceptance": True,
                        "phase_format": phase_module().FORMAT})
        summary.pop("ratio")
    cases = CASE_SPECS[:3] if args.phase_probe else CASE_SPECS
    count = 3 if args.phase_probe else COUNT
    try:
        with tempfile.TemporaryDirectory(prefix="owned-windows-no-cache-") as temp:
            temp = Path(temp)
            assets = temp / "assets"
            assets.mkdir()
            data, expected = fixture(base, args.fixture.resolve(strict=True), assets)
            summary["fixture"] = {"seed_sha256": SEED_SHA,
                                  "asset_count": len(data),
                                  "generated_asset_set_sha256": canonical_hash({k: sha_bytes(v) for k, v in data.items()}),
                                  "media_counts_per_job": {k: len(v) for k, v in expected.items()}}
            shutil.rmtree(assets)
            with Origin(data) as origin:
                origin_thread = threading.Thread(target=origin.serve_forever, daemon=True)
                origin_thread.start()
                try:
                    for index, (case, filename, delay, jobs) in enumerate(cases):
                        pairs = []
                        for pair in range(count):
                            order = ("base", "candidate") if (index + pair) % 2 == 0 else ("candidate", "base")
                            out = {name: experiment(origin, roots[name], name, f"{index}-{pair}", filename,
                                                    delay, jobs, expected[filename], temp, args.phase_probe) for name in order}
                            a, b = out["base"], out["candidate"]
                            require(a["integrity"] == b["integrity"] and a["origin_payload_bytes"] == b["origin_payload_bytes"],
                                    f"{case} pair {pair + 1} different origin/selection/final bytes")
                            require(not pairs or a["integrity"] == pairs[0]["base"]["integrity"],
                                    f"{case} outputs are not reproducible across pairs")
                            pairs.append({"order": list(order), **out})
                        result = {"case": case, "injected_response_start_ms": delay, "jobs_per_arm": jobs,
                                  "same_origin_and_output": True, "pairs": pairs}
                        if args.phase_probe:
                            costs = {}
                            for name in ("base", "candidate"):
                                stage = [p[name]["phases"]["exclusive_ns"] for p in pairs]
                                costs[name] = statistics.median(
                                    r["ffmpeg_version"] + r["ffprobe_version"] for r in stage)
                            print(f"{case}: combined version-command wall ms "
                                  f"{costs['base']/1e6:.3f} -> {costs['candidate']/1e6:.3f}; "
                                  f"{len(pairs)} pairs, media={len(expected[filename])}/job", flush=True)
                        else:
                            ratios = {}
                            for key in ("whole_ns", "dl_interval_ns", "origin_interval_ns"):
                                samples = [100 * (pair["base"][key] / pair["candidate"][key] - 1) for pair in pairs]
                                ratios[key] = {"median_percent": round(statistics.median(samples), 3),
                                               "pairs_percent": [round(value, 3) for value in samples]}
                            result["ratio_summary"] = ratios
                            print(f"{case}: whole throughput {ratios['whole_ns']['median_percent']:+.3f}%, "
                                  f"{len(pairs)} pairs, media={len(expected[filename])}/job", flush=True)
                        summary["cases"].append(result)
                finally:
                    origin.shutdown()
                    origin_thread.join(5)
        summary["completed"] = True
    except Exception as exc:
        summary["error"] = f"{type(exc).__name__}: {safe_detail(exc)}"
        raise
    finally:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(summary, sort_keys=True, separators=(",", ":")) + "\n", encoding="ascii")


if __name__ == "__main__":
    os.environ.update({"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
    for key in list(os.environ):
        if key.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(key, None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--phase-probe", action="store_true")
    parser.add_argument("--worker-root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--worker-state", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker_root is not None:
        try:
            result = worker(args.worker_root.resolve(strict=True), args.worker_state.resolve(strict=True), json.load(sys.stdin))
        except Exception as error:
            sys.stderr.write(f"{type(error).__name__}: {safe_detail(error)}\n")
            raise SystemExit(1)
        sys.stdout.write(json.dumps(result, separators=(",", ":")))
    elif all((args.base, args.candidate, args.fixture, args.report)):
        try:
            controller(args)
        except Exception as error:
            sys.stderr.write(f"{type(error).__name__}: {safe_detail(error)}\n")
            raise SystemExit(1)
    else:
        parser.error("provide --base, --candidate, --fixture, --report")
