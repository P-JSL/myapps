"""Pre-registered Windows ABI/quality research, only owned synthetic loopback fixtures."""
from contextlib import contextmanager
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import itertools
import json
import os
from pathlib import Path
import re
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time

FILTER = "atadenoise=0a=0.015:0b=0.030:s=5:p=1"
ENGINE_SHA = "31a9b6b6cf2e243710b87925f591b045ca761ce8ea72545eb65d71c5d0426379"
FPS, N = 24, 72
SMALL_W, SMALL_H = 160, 90
CASES = tuple(
    (f"{regime}-{motion}", regime, motion, motion == "portrait", i + 27109)
    for i, (regime, motion) in enumerate(
        [(regime, motion) for regime in ("noise", "noise-compression")
         for motion in ("static", "pan", "cut", "portrait")]
        + [("control-clean", "pan"), ("control-clean", "portrait"),
           ("control-compression", "static"), ("control-compression", "cut")]
    )
)
MASK = ("format_id", "protocol", "width", "height", "vcodec", "acodec")


PUBLISH_COUNT_CAP = 8


PAIR_GATE_CODES = {
    "unexpected filter run": "filter_invocation",
    "baseline path not original Lanczos": "baseline_lanczos",
    "fresh metadata and complete download GET contract": "fresh_http_contract",
    "lease leak": "resource_lease",
    "selected bytes changed": "input_selection_hash",
    "publish/staging count": "publish_staging_count",
    "native engine rejected owned arm": "native_engine_rejected",
    "native packet probe": "packet_probe",
    "missing A/V": "stream_layout",
    "frame/packet count": "frame_packet_count",
    "native presentation probe": "presentation_probe",
    "display frames invalid": "display_frames",
    "container duration": "container_duration",
    "output frame, PTS, metadata or duration parity": "output_format_timing_parity",
    "track/source selection parity": "selection_parity",
    "target dimensions": "target_geometry",
    "source A/V packet parity": "audio_packet_parity",
    "source video PTS": "source_video_pts",
    "decoded audio": "decoded_audio",
    "audio marker": "audio_marker",
    "PCM hashes, timing parity": "pcm_sync_parity",
    "luma read": "luma_decode",
    "luma frame count": "luma_frame_count",
    "full-resolution SSIM unavailable": "ssim_metric",
    "visual/audio marker mismatch": "av_marker_sync",
}
PAIR_ARM_GATES = frozenset(("filter_invocation", "baseline_lanczos", "fresh_http_contract", "resource_lease", "input_selection_hash", "publish_staging_count", "native_engine_rejected"))
PAIR_PROBE_GATES = frozenset(("packet_probe", "stream_layout", "frame_packet_count", "presentation_probe", "display_frames", "container_duration"))
PAIR_VERIFY_GATES = PAIR_PROBE_GATES | frozenset((
    "output_format_timing_parity", "selection_parity", "target_geometry", "audio_packet_parity",
    "source_video_pts", "decoded_audio", "audio_marker", "pcm_sync_parity",
    "luma_decode", "luma_frame_count", "ssim_metric", "av_marker_sync",
))
PAIR_STEP_GATE = {"arm_a": PAIR_ARM_GATES, "arm_b": PAIR_ARM_GATES, "source_probe": PAIR_PROBE_GATES,
                  "verify_pair": PAIR_VERIFY_GATES, "finalize_pair": frozenset()}


def require(ok, label):
    if not ok:
        error = RuntimeError(label)
        error.frozen_gate_code = PAIR_GATE_CODES.get(label)
        raise error


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def run(program, args, label, timeout=60):
    cp = subprocess.run([str(program), *map(str, args)], capture_output=True, timeout=timeout)
    require(cp.returncode == 0, label)
    return cp.stdout


def ff(program, args, label, timeout=60):
    return run(program, ["-hide_banner", "-nostdin", "-v", "error", "-filter_threads", "2", *args], label, timeout)


def capability(binary, windows):
    build = run(binary, ["-hide_banner", "-buildconf"], "buildconf").decode()
    if windows:
        require("--enable-gpl" not in build and "--enable-nonfree" not in build, "not expected LGPL build")
        require("9.0.2-36-g6882969ce9" in run(binary, ["-version"], "version").decode().splitlines()[0],
                "FFmpeg version mismatch")
    f = run(binary, ["-hide_banner", "-filters"], "filters").decode().replace("\r\n", "\n")
    # The locked BtbN FFmpeg prints timeline/thread flags only; older builds also
    # printed the command-column flag. The semantic help + actual graph are the gate.
    require(re.search(r"(?m)^[ 	]*[T.][S.][C.]?[ 	]+atadenoise[ 	]+V->V(?:[ 	]|$)", f),
            "pinned atadenoise unavailable")
    h = run(binary, ["-hide_banner", "-h", "filter=atadenoise"], "atadenoise help").decode().replace("\r\n", "\n")
    require(re.search(r"(?m)^Filter atadenoise[ 	]*$", h)
            and all(re.search(r"(?m)^[ 	]+" + name + r"[ 	]+<" + kind + r">", h)
                    for name, kind in (("0a", "float"), ("0b", "float"), ("s", "int"), ("p", "flags"))),
            "pinned atadenoise does not expose required options")
    ff(binary, ["-f", "lavfi", "-i", "testsrc2=s=64x64:r=24:d=0.5",
                "-vf", FILTER + ",scale=1280:720:flags=lanczos,setsar=1",
                "-frames:v", "12", "-f", "null", "-"], "frozen filter smoke")


GLYPHS = ("01110/11011/00011/00110/01100/11000/11111",
          "01110/11011/11011/11011/11011/11011/01110",
          "01110/11011/00011/00110/01100/11000/11111",
          "01110/11000/11000/11110/11011/11011/01110")


def raster(path, w, h, seed):
    # Analytical video textures only: small text, gradients, edges, fine texture.
    rw, rh = w + 144, h + 100
    pixels = bytearray(rw * rh)
    for y in range(rh):
        off = y * rw
        for x in range(rw):
            checker = 30 * ((x // 46 + y // 47) & 1) if x < rw // 3 else 0
            dots = ((x * 73 ^ y * 23 ^ seed) % 15 - 7) if y > rh // 2 else 0
            ramp = 46 + (x + seed) * 70 // rw + y * 40 // rh
            arc = 30 if (x - rw // 2) ** 2 + (y - rh // 2) ** 2 < (rh // 6) ** 2 else 0
            pixels[off + x] = (ramp + dots + checker + arc) % 216 + 16
    for scale in (2, 4):
        ox, oy = rw // 2 - 13 * scale, rh // 2 - (15 if scale == 2 else 52)
        for iy in range(7 * scale):
            for ix in range(24 * scale):
                g, c = divmod(ix // scale, 6)
                on = c < 5 and GLYPHS[g].split("/")[iy // scale][c] == "1"
                pixels[(oy + iy) * rw + (ox + ix)] = 232 if on else 36
    path.write_bytes(f"P5\n{rw} {rh}\n255\n".encode() + pixels)


def fixture(binary, folder, spec):
    tag, regime, motion, portrait, seed = spec
    w, h = ((720, 1280) if portrait else (1280, 720))
    image, truth, source = (folder / f"{tag}.{ext}" for ext in ("pgm", "mkv", "mp4"))
    raster(image, w, h, seed)
    x = "16" if motion == "static" else "16+floor(1.45*n)"
    y = "22" if motion in ("static", "pan") else "22+floor(0.75*n)"
    filt = f"crop={w}:{h}:x={x}:y={y},format=yuv420p"
    if motion == "cut":
        filt += ",negate=enable='gte(t,1.5)'"
    filt += ",drawbox=x=32:y=32:w=96:h=96:color=white:t=fill:enable='between(t,1.25,1.40)'"
    audio = "aevalsrc=sin(2*PI*880*t)*between(t\\,1.25\\,1.40):s=48000:d=3"
    ff(binary, ["-loop", "1", "-framerate", FPS, "-i", image, "-f", "lavfi", "-i", audio,
                "-map", "0:v:0", "-map", "1:a:0", "-vf", filt, "-t", "3", "-c:v", "ffv1",
                "-level", "3", "-c:a", "aac", "-b:a", "96k", "-threads", "2", truth], "clean fixture")
    low = f"scale={w // 2}:{h // 2}:flags=area,setsar=1"
    if regime.startswith("noise"):
        low += f",noise=alls=9:allf=t+u:all_seed={seed}"
    if regime == "unsupported-geometry":
        low += ",setsar=4/3"
    q = "12" if "compression" in regime else "2"
    ff(binary, ["-i", truth, "-map", "0:v:0", "-map", "0:a:0", "-vf", low, "-c:v", "mpeg4",
                "-q:v", q, "-threads", "2", "-c:a", "copy", "-movflags", "+faststart", source], "degraded fixture")
    image.unlink()
    return truth, source, (w, h)


def probe(binary, path):
    raw = run(binary, ["-v", "error", "-show_streams", "-show_format", "-show_packets",
                      "-show_entries",
                      "stream=codec_name,codec_type,width,height,pix_fmt,sample_aspect_ratio,color_range,color_space,color_transfer,color_primaries,time_base:"
                      "format=duration:packet=stream_index,pts,dts,duration,data_hash",
                      "-show_data_hash", "sha256", "-of", "json", path], "native packet probe")
    v = json.loads(raw)
    streams = v["streams"]
    require([s["codec_type"] for s in streams] == ["video", "audio"], "missing A/V")
    videos, audios = ([p for p in v["packets"] if p["stream_index"] == i] for i in (0, 1))
    require(len(videos) == N and len(audios) > N, "frame/packet count")
    frames = run(binary, ["-v", "error", "-select_streams", "v:0", "-show_frames", "-show_entries",
                         "frame=best_effort_timestamp_time", "-of", "json", path], "native presentation probe")
    shown = [float(f["best_effort_timestamp_time"]) for f in json.loads(frames)["frames"]]
    require(len(shown) == N and all(a < b for a, b in itertools.pairwise(shown)), "display frames invalid")
    require(abs(float(v["format"]["duration"]) - 3) <= 0.075, "container duration")
    return {
        "streams": streams,
        "display": shown,
        "audio_sha": digest([p["data_hash"] for p in audios]),
        "audio_timing_sha": digest([(p["pts"], p["dts"], p["duration"]) for p in audios]),
        "duration": float(v["format"]["duration"]),
        "probe_sha": digest(v),
    }


def pcm(binary, path):
    blob = ff(binary, ["-i", path, "-map", "0:a:0", "-f", "s16le", "-acodec", "pcm_s16le",
                       "-ar", "48000", "-ac", "1", "-"], "decoded audio")
    first = next((i // 2 / 48000 for i in range(0, len(blob), 2)
                  if abs(int.from_bytes(blob[i:i+2], "little", signed=True)) > 3000), None)
    require(first is not None and abs(first - 1.25) <= 0.075, "audio marker")
    return hashlib.sha256(blob).hexdigest(), first


def series(binary, path):
    b = ff(binary, ["-i", path, "-map", "0:v:0", "-vf", f"scale={SMALL_W}:{SMALL_H}:flags=area,format=yuv420p,extractplanes=y",
                    "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-threads", "1", "-"], "luma read")
    plane = SMALL_W * SMALL_H
    require(len(b) == plane * N, "luma frame count")
    return [b[i:i+plane] for i in range(0, len(b), plane)]


def score(binary, truth, output, gold, geometry):
    cp = subprocess.run([str(binary), "-hide_banner", "-nostdin", "-v", "info", "-filter_complex_threads", "2",
                         "-i", str(truth), "-i", str(output), "-filter_complex",
                         "[1:v]settb=AVTB,setpts=N/(24*TB)[dist];"
                         "[0:v]settb=AVTB,setpts=N/(24*TB)[ref];[dist][ref]ssim=shortest=1",
                         "-an", "-f", "null", "-"],
                        capture_output=True, timeout=60)
    match = re.search(rb"SSIM Y:([0-9.]+) \([^)]+\) U:([0-9.]+) \([^)]+\) V:([0-9.]+)", cp.stderr)
    require(cp.returncode == 0 and match, "full-resolution SSIM unavailable")
    values = series(binary, output)
    # Signed frame-difference error: low raw flicker alone is not scored as improvement.
    diff = [sum(abs((x-y)-(g-h)) for x,y,g,h in zip(value, previous, reference, old, strict=True))
            / len(value) for value, previous, reference, old in zip(values[1:], values, gold[1:], gold)]
    mark_x, mark_y = (round(80 * SMALL_W / geometry[0]), round(80 * SMALL_H / geometry[1]))
    marker_area = [y * SMALL_W + x for y in range(mark_y-1, mark_y+2) for x in range(mark_x-1, mark_x+2)]
    def marker(frames):
        baseline = sum(frames[0][i] for i in marker_area) / len(marker_area)
        return next((n for n, f in enumerate(frames) if
                    sum(f[i] for i in marker_area) / len(marker_area) > baseline + 30), None)
    return {"ssim_y": float(match[1]), "ssim_u": float(match[2]), "ssim_v": float(match[3]), "temporal_mean": statistics.mean(diff), "temporal_max": max(diff),
            "cut_temporal_max": max(diff[33:39]), "marker_frame": marker(values)}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.respond(True)

    def do_HEAD(self):
        self.respond(False)

    def respond(self, with_body):
        origin = self.server
        if self.path not in origin.payloads:
            origin.errors.append(1)
            self.send_error(404)
            return
        payload = origin.payloads[self.path]
        if self.headers.get("Range") or any(self.headers.get(k) for k in
                                            ("If-None-Match", "If-Modified-Since", "If-Range", "If-Match")):
            origin.errors.append(1)
            self.send_error(400)
            return
        row = [with_body, None]
        with origin.capture_lock:
            origin.rows[self.path].append(row)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        sent = 0
        try:
            if with_body:
                for offset in range(0, len(payload), 16384):
                    block = payload[offset:offset+16384]
                    self.wfile.write(block)
                    sent += len(block)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self.close_connection = True
        with origin.capture_lock:
            row[1] = sent


@contextmanager
def origin():
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.payloads, server.rows, server.errors, server.capture_lock = {}, {}, [], threading.Lock()
        server.daemon_threads = True
        server.block_on_close = False
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            yield server
        finally:
            server.shutdown()
            t.join(5)


def app_type(engine, packaged_ffmpeg):
    class App(engine.Engine):
        def __init__(self, root, state):
            super().__init__(root, state)
            self.mode, self.process_ns = False, None
            self.select, self.cancel_test, self.child = None, False, None
            self.active_when_cancelled = False

        def _process(self, sources, tracks, destination, output, ffmpeg, cancel, **kw):
            self.select = {"source": [sha(p) for p in sources],
                           "tracks": [{k: t.get(k) for k in MASK} for t in tracks]}
            return super()._process(sources, tracks, destination, output, ffmpeg, cancel, **kw)

        def _run(self, arguments, cancel, **kw):
            if "-vf" not in arguments:
                return super()._run(arguments, cancel, **kw)
            require(Path(arguments[0]) == packaged_ffmpeg and self.process_ns is None, "unexpected filter run")
            arguments = list(arguments)
            at = arguments.index("-vf") + 1
            require(re.fullmatch(r"scale=(1280:720|720:1280):flags=lanczos,setsar=1", arguments[at]),
                    "baseline path not original Lanczos")
            if self.mode:
                arguments[at] = FILTER + "," + arguments[at]
            real = subprocess.Popen
            def measure_popen(arg, *args, **kwargs):
                child = real(arg, *args, **kwargs)
                self.child = child
                return child
            timer, real_attach = None, None
            resumed = threading.Event()
            if self.cancel_test:
                real_attach = engine._WindowsJob.attach_and_resume
                def observe_resume(job, child):
                    result = real_attach(job, child)
                    if child is self.child:
                        resumed.set()
                    return result
                engine._WindowsJob.attach_and_resume = observe_resume
                # Observe a genuinely spawned child after _run attaches/resumes
                # its Job; no fake sleeps or alterations to child invocation.
                def check_alive():
                    ready = resumed.wait(4)
                    self.active_when_cancelled = ready and self.child is not None and self.child.poll() is None
                    cancel.set()
                timer = threading.Thread(target=check_alive, daemon=True)
                subprocess.Popen = measure_popen
                timer.start()
            start = time.perf_counter_ns()
            try:
                return super()._run(arguments, cancel, **kw)
            finally:
                self.process_ns = time.perf_counter_ns() - start
                if timer is not None:
                    timer.join(5)
                    subprocess.Popen = real
                    engine._WindowsJob.attach_and_resume = real_attach
    return App


def plain_stat(path, kind):
    # lstat does not follow name-surrogate points; check *all* Windows
    # reparse attributes before it can traverse another type.
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        attributes = ctypes.WinDLL("kernel32", use_last_error=True).GetFileAttributesW
        attributes.argtypes = (wintypes.LPCWSTR,)
        attributes.restype = wintypes.DWORD
        value = attributes(str(path))
        if value == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())
        if value & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
    info = path.lstat()
    return info if kind(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT else None


def identity(first, second):
    return first is not None and second is not None and first.st_ino != 0 and os.path.samestat(first, second)


def stop_publish(reason, count=None, stage="not_checked"):
    error = RuntimeError("publish/staging count")
    error.frozen_gate_code = PAIR_GATE_CODES["publish/staging count"]
    error.frozen_publish_shape = {"reason": reason, "output_entry_count_capped": count, "same_job_named_stage": stage}
    raise error


def publication_root(output):
    try:
        original = plain_stat(output, stat.S_ISDIR)
        canonical = output.resolve(strict=True) if original is not None else None
        resolved = plain_stat(canonical, stat.S_ISDIR) if canonical is not None else None
    except (OSError, ValueError, RuntimeError):
        stop_publish("root_unavailable")
    if not identity(original, resolved):
        stop_publish("root_not_original")
    return canonical, original


def stage_shape(root, names, job):
    if type(job) is not str or not re.fullmatch(r"[0-9a-f]{32}", job):
        return "not_checked"
    name = ".myvideoapp-" + job + ".tmp"
    if name not in names:
        return "not_seen_with_cap" if len(names) == PUBLISH_COUNT_CAP else "absent"
    stage = root / name
    try:
        if plain_stat(stage, stat.S_ISDIR) is None:
            return "not_plain_dir"
        with os.scandir(stage) as entries:
            return "nonempty" if next(entries, None) is not None else "empty"
    except OSError:
        return "unavailable"


def verified_publication(output, root, original, result):
    try:
        current, alias = (plain_stat(p, stat.S_ISDIR) for p in (root, output))
    except OSError:
        stop_publish("root_unavailable")
    if not (identity(original, current) and identity(original, alias)):
        stop_publish("root_not_original")
    try:
        with os.scandir(root) as entries:
            names = tuple(entry.name for entry in itertools.islice(entries, PUBLISH_COUNT_CAP))
    except OSError:
        stop_publish("root_list_unavailable")
    stage = stage_shape(root, names, result.job_id)

    def stop(reason):
        stop_publish(reason, len(names), stage)

    path = Path(result.filepath)
    # Only the engine's canonical parent or our original runner-created spelling
    # is allowed. The leaf is not normalized; no alternate names/streams qualify.
    if not path.is_absolute() or path.parent not in (root, output) or path.suffix != ".mp4":
        stop("return_outside")
    try:
        parent = plain_stat(path.parent, stat.S_ISDIR)
        if not identity(original, parent):
            stop("return_outside")
        returned = plain_stat(path, stat.S_ISREG)
    except OSError:
        stop("return_unavailable")
    if returned is None:
        stop("return_not_ordinary")
    if len(names) != 1:
        stop("entry_count")
    if names[0] != path.name:
        stop("entry_name")
    entry = root / names[0]
    try:
        observed = plain_stat(entry, stat.S_ISREG)
    except OSError:
        stop("entry_unavailable")
    if not identity(returned, observed):
        stop("entry_not_same_ordinary_file")
    return entry


def arm(App, engine, root, temp, server, source, label, enabled, target="720", cancelling=False):
    where = temp / label
    where.mkdir()
    output = where / "saved"
    output.mkdir()
    snapshot = publication_root(output) if not cancelling else None
    app = App(root, where / "state")
    app.mode, app.cancel_test = enabled, cancelling
    request_path = f"/{label}/owned.mp4"
    payload = source.read_bytes()
    with server.capture_lock:
        server.payloads[request_path], server.rows[request_path] = payload, []
    event = threading.Event()
    watchdog = threading.Timer(40, event.set)
    watchdog.daemon = True
    watchdog.start()
    try:
        request = engine.DownloadRequest(f"http://127.0.0.1:{server.server_port}{request_path}", output,
                                         quality="highest", output="mp4", scan=False, upscale=target)
        try:
            v = app.download(request, lambda _: None, event)
        except engine.DownloadCancelled:
            require(cancelling and app.active_when_cancelled and app.child.poll() is not None,
                    "native processing cancellation not proved")
            require(not list(output.iterdir()), "cancelled arm left staged/published output")
            v = None
        except engine.EngineError:
            require(False, "native engine rejected owned arm")
    finally:
        watchdog.cancel()
    with server.capture_lock:
        http = server.rows.pop(request_path)
        server.payloads.pop(request_path)
    # Generic metadata reads/then closes the first GET; for larger files its
    # origin-byte count is deliberately not mistaken for the real download.
    require(not server.errors and len(http) == 2 and all(row[0] for row in http)
            and http[0][1] is not None and 0 <= http[0][1] <= len(payload)
            and http[1][1] == len(payload), "fresh metadata and complete download GET contract")
    require(all(not g["waiting"] and not g["used"] for g in app.resources.snapshot().values()), "lease leak")
    require(app.select["source"] == [sha(source)], "selected bytes changed")
    if cancelling:
        require(v is None, "cancel unexpectedly published")
        return {"running_child_reaped": True, "no_residue": True, "source_and_selection_sha": digest(app.select)}
    path = verified_publication(output, *snapshot, v)
    return path, app.process_ns, app.select


def verify_ab(result_a, result_b, binary, probe_bin, expected, src, reference):
    path_a, time_a, selection_a = result_a
    path_b, time_b, selection_b = result_b
    pa, pb = probe(probe_bin, path_a), probe(probe_bin, path_b)
    require(pa["streams"] == pb["streams"] and pa["display"] == pb["display"] and pa["duration"] == pb["duration"],
            "output frame, PTS, metadata or duration parity")
    require(selection_a == selection_b, "track/source selection parity")
    require((pa["streams"][0]["width"], pa["streams"][0]["height"]) == expected, "target dimensions")
    require(pa["audio_sha"] == pb["audio_sha"] == src["audio_sha"] and
            pa["audio_timing_sha"] == pb["audio_timing_sha"] == src["audio_timing_sha"],
            "source A/V packet parity")
    require(all(abs(a-b) <= 1 / FPS for a, b in zip(src["display"], pa["display"], strict=True)), "source video PTS")
    a_pcm, b_pcm = pcm(binary, path_a), pcm(binary, path_b)
    require(a_pcm == b_pcm and abs(a_pcm[1] - 1.25) <= 1 / FPS, "PCM hashes, timing parity")
    gold = series(binary, reference)
    xa, xb = (score(binary, reference, p, gold, expected) for p in (path_a, path_b))
    require(xa["marker_frame"] is not None and xa["marker_frame"] == xb["marker_frame"] and
            abs(xa["marker_frame"] / FPS - a_pcm[1]) <= 1/FPS, "visual/audio marker mismatch")
    return {"a": xa, "b": xb, "a_processing_ns": time_a, "b_processing_ns": time_b,
            "source_and_selection_sha": digest(selection_a), "a_output_sha": sha(path_a), "b_output_sha": sha(path_b),
            "a_probe_sha": pa["probe_sha"], "b_probe_sha": pb["probe_sha"], "a_b_audio_packets_sha": pa["audio_sha"],
            "a_b_pcm_sha": a_pcm[0]}


def summary(rows):
    out = {}
    for regime in ("noise", "noise-compression", "control-clean", "control-compression"):
        relevant = [r for r in rows if r["regime"] == regime]
        gains = [r["b"]["ssim_y"] - r["a"]["ssim_y"] for r in relevant]
        out[regime] = {"count": len(gains), "ssim_y_gain_median": statistics.median(gains), "gains": gains}
    overheads = sorted(r["b_processing_ns"] / r["a_processing_ns"] - 1 for r in rows)
    temporal = all(r["b"][k] <= r["a"][k] * 1.05 + 0.25 for r in rows
                   for k in ("temporal_mean", "temporal_max", "cut_temporal_max"))
    chroma = all(r["b"][k] >= r["a"][k] - 0.002 for r in rows for k in ("ssim_u", "ssim_v"))
    out["chroma_guard"] = chroma
    out["numeric_gate"] = (all(out[k]["ssim_y_gain_median"] >= 0.003 for k in ("noise", "noise-compression"))
                           and all(out[k]["ssim_y_gain_median"] >= -0.002 for k in ("control-clean", "control-compression"))
                           and temporal and chroma)
    out["temporal_gate"] = temporal
    out["overhead_median"] = statistics.median(overheads)
    out["overhead_p90_nearest_rank"] = overheads[(len(overheads)*9 + 9)//10 - 1]
    out["optional_processing_budget_gate"] = out["overhead_median"] <= .25 and out["overhead_p90_nearest_rank"] <= .40
    out["independent_visual_gate"] = "not_tested"
    return out


def exploratory_smoke(binary, probe_bin, work):
    capability(binary, windows=False)
    for spec in (CASES[1], CASES[7], CASES[11]):
        truth, source, dims = fixture(binary, work, spec)
        s = probe(probe_bin, source)
        outputs = []
        for mode in ("a", "b"):
            path = work / f"{spec[0]}-{mode}.mp4"
            scale = f"scale={dims[0]}:{dims[1]}:flags=lanczos,setsar=1"
            ff(binary, ["-i", source, "-map", "0:v:0", "-map", "0:a:0", "-vf",
                        (FILTER + "," if mode == "b" else "") + scale,
                        "-pix_fmt", "yuv420p", "-c:v", "mpeg4", "-q:v", "2", "-threads", "2",
                        "-c:a", "copy", path], "local upscaling smoke")
            outputs.append((path, 1, {"source": [sha(source)]}))
        verify_ab(*outputs, binary, probe_bin, dims, s, truth)
    print("local harness smoke: synthetic media generating, both filter arms, A/V and metric parser validated; no Windows outcome.")


def controller(args):
    report = {"phase": "init", "status": "started", "frozen_filter": FILTER, "rows": []}
    pair_step = None
    report_path = args.report.resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    def flush():
        report_path.write_text(json.dumps(report, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    try:
        require(sys.platform == "win32", "not Windows; no evaluation")
        root = args.app_root.resolve()
        binary, probe_bin = [root / "runtime" / "ffmpeg" / f"{tool}.exe" for tool in ("ffmpeg", "ffprobe")]
        report["phase"] = "runtime"
        spec = importlib.util.spec_from_file_location("original", Path(__file__).with_name("windows_no_cache_speed_pilot.py"))
        original = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(original)
        report["runtime"] = original.bundle_identity(root, "candidate")
        require(report["runtime"]["engine_sha256"] == ENGINE_SHA and report["runtime"]["runtime_member_count"] == 3240,
                "unexpected packaged runtime")
        report["phase"] = "capability"
        capability(binary, windows=True)
        sys.path.insert(0, str(root))
        from desktop import engine
        require(Path(engine.__file__).resolve() == (root / "desktop" / "engine.py").resolve(), "app import path")
        App = app_type(engine, binary)
        report["phase"] = "owned_fixtures"
        with tempfile.TemporaryDirectory(prefix="owned-windows-video-tone-") as tmp, origin() as src:
            work = Path(tmp)
            fixtures = [(spec, *fixture(binary, work, spec)) for spec in CASES]
            report["phase"] = "matched_engine_pairs"
            for i, (spec, truth, source, geometry) in enumerate(fixtures):
                tag, regime = spec[:2]
                report["fixture"] = tag
                result = {}
                for mode in (("a", "b") if i % 2 == 0 else ("b", "a")):
                    pair_step = (i + 1, "arm_a" if mode == "a" else "arm_b")
                    result[mode] = arm(App, engine, root, work, src, source, f"{tag}-{mode}", mode == "b")
                pair_step = (i + 1, "source_probe")
                source_probe = probe(probe_bin, source)
                pair_step = (i + 1, "verify_pair")
                row = verify_ab(result["a"], result["b"], binary, probe_bin, geometry, source_probe, truth)
                pair_step = (i + 1, "finalize_pair")
                row.update({"regime": regime, "tag": tag, "source_sha": sha(source), "truth_sha": sha(truth)})
                report["rows"].append(row)
                pair_step = None
                flush()
            report["phase"] = "opt_out_and_geometry"
            source = fixtures[0][2]
            _, unsupported, _ = fixture(binary, work, ("unsupported", "unsupported-geometry", "static", False, 28371))
            report["bypass"] = []
            for name, media, target in (("opt-out", source, "off"), ("unsupported", unsupported, "720")):
                ra = arm(App, engine, root, work, src, media, name + "-a", False, target=target)
                rb = arm(App, engine, root, work, src, media, name + "-b", True, target=target)
                require(ra[1] is None and rb[1] is None and ra[2] == rb[2] and sha(ra[0]) == sha(rb[0]),
                        "default or unsupported behavior changed")
                report["bypass"].append(name)
            report["phase"] = "actual_processing_cancellation"
            report["cancellation"] = arm(App, engine, root, work, src, source, "processing-cancel", True, cancelling=True)
            report["phase"] = "complete"
            report.pop("fixture", None)
            report["status"] = "measured"
            report["summary"] = summary(report["rows"])
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired, OSError, ValueError, KeyError) as exc:
        report["status"] = "stopped"
        report["failure_type"] = type(exc).__name__
        if report["phase"] == "matched_engine_pairs" and pair_step is not None:
            ordinal, operation = pair_step
            gate = getattr(exc, "frozen_gate_code", None) if type(exc) is RuntimeError else None
            report["pair_stop"] = {"pair_ordinal": ordinal, "operation": operation,
                                   "gate": gate if type(gate) is str and gate in PAIR_STEP_GATE[operation] else "unclassified"}
            if report["pair_stop"]["gate"] == "publish_staging_count":
                report["pair_stop"]["publish_shape"] = exc.frozen_publish_shape
        raise SystemExit(f"Stopped at {report['phase']} ({report['failure_type']})") from None
    finally:
        flush()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-root", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--linux-harness-smoke-only", type=Path)
    args = ap.parse_args()
    if args.linux_harness_smoke_only:
        exploratory_smoke("ffmpeg", "ffprobe", args.linux_harness_smoke_only)
    else:
        ap.error("--app-root and --report required") if not (args.app_root and args.report) else controller(args)

