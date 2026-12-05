#!/usr/bin/env python3
"""Private Chrome-only owned-HLS native Windows smoke and one fixed 130ms BA admission."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
FROZEN_DIR = HERE.parent / "windows_owned_hls_2gb"
FROZEN = {
    "bench_owned_hls.py": "5b1493e2f853c5fc319b1b0b181660f9c466e725336be8271c1aa0cd3d23bf5f",
    "pilot.py": "a141a15dc9638aa0a8763c164bd26db0e87dbc6d1298a95ef540a00b6d6c1f8d",
    "stage_public_inputs.py": "22d2412b30ecdec20ccc5bdb37bbcdc8e076b5f4bf70b9c9bbd06296b9c6f33a",
    "owned-seed.mjs": "e996764d55ee10728c0daba34a8e6efcfde7001d8e2fa582dfc29feb0da348ae",
}
DRIVER_SHA = "d147e63b67a15f169896db86508cdaff5c07e69afbbde4d6010f62af0224236c"
# Names are relative to the local archive folder. Size is exact where indicated.
INPUTS = {
    "A": ("my-video-app-extension-missav-1.20.5.zip", 7_563_166, True,
          "db0197fdb8a42659761466f3da7be0960099a0190ec48a29351c43713f0c6787"),
    "B": ("my-video-app-extension-missav-1.20.6.zip", 7_572_264, True,
          "d8dacea311e46907ed223eac50b3a08fa778c9f17b3a9193613af33f40a7b324"),
    "desktop-verifiers": ("my-video-app-desktop-windows-x64.zip", 450_000_000, False,
          "a0b53065ca671651f5889affb53d996f900d19b22c0efc8d3f390b4a5c0154b3"),
    "playwright": ("playwright-core-1.65.0.tgz", 3_232_467, True,
          "315247c55a793ca760b2f05bdcee0e6a53fd65b1f22d1d3de8323c8c9395add3"),
    "seed": ("ffmpeg-core-0.12.10.tgz", 21_000_000, False,
          "d00089ce82e1bdf637ddbe42e0c3d41a1ba8cf4c9e825e7fa4d0bb970e844bd4"),
    "browser": ("chrome-win64-158.0.8127.18.zip", 215_820_284, True,
          "b796e8a6231463d1a150ee679fd7cb0168b3728162d2d19bf7bbd867d60d55e2"),
}
VERIFIERS = {
    "ffmpeg.exe": "84487c9a4cce09bf212bee557463dd9b6d03746f282f49c34998c06fe84b1ac1",
    "ffprobe.exe": "a463dbb10fd58d7278d7972a7d6dc98e5b2409decb9c31fcbd47b10048264c38",
}
BROWSER_FILES = {
    "chrome.exe": (4_232_704, "dafaf388c1194eb610fc5706ba986eb38e5ebedb1fae44f39569e20940a3bae2"),
    "chrome.dll": (315_788_288, "c6b849fa1d8e4b2ddd8a8322e767b0baf00eaa3ccb3cfbe681d86daded6019ed"),
}
REGISTRY_SHA = "8058cd0e5bf0e9e20511a7052de42c1a89a8b9b36fa1b13da6d08b83d0c7f8b9"
SUPPORT = {
    "bodyBytes": 2_304_308_480, "bodyCount": 307,
    "playlistSha256": "d6031daecc6da733d9eff9e0d6bf41eba2a6e9373858e87092ef86f9b1e0809f",
    "orderedAssetLedgerSha256": "1b32a21929c9cbcd013102b4e6ba2b2d6023ae1a2be595556c714cc945fc4b04",
}
SOURCE_AV = {
    "v": "cbe14d9523eaab3a2abc1be04315a1bbbbb55af43fe57b0b03cd926f04d209ae",
    "a": "d4b771a2e29371657de73db149f2d782c5378c030e53b405ebb14bc4af0eef7a",
}
PAIR = (("B", "1.20.6"), ("A", "1.20.5"))
DRIVER_STAGES = frozenset({
    "driver_platform_args", "driver_exact_runtime", "driver_browser_start",
    "driver_launched_process_identity", "driver_official_extension_worker", "driver_owned_proxy_canary",
    "driver_real_form_and_output_folder", "driver_real_submit", "driver_real_save", "driver_profile_close",
})
DRIVER_ERRORS = frozenset({"AssertionError", "Error", "TypeError", "TimeoutError", "UnexpectedFailure"})
ORIGIN_DELAY_MS = 130
CHROMIUM = "158.0.8127.18"
PROXY_COUNT_CAP = 255
PROXY_METHOD_KINDS = ("GET", "HEAD", "CONNECT", "OPTIONS", "POST", "PUT", "DELETE", "unparsedOrUnsupported")
PROXY_CANARY_PATH = "/owned-proxy-proof"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def load_frozen():
    names = ("bench_owned_hls", "stage_public_inputs", "pilot")
    for basename, expected in FROZEN.items():
        item = FROZEN_DIR / basename
        require(item.is_file() and not item.is_symlink() and sha(item) == expected, "Frozen test dependency changed.")
    item = HERE / "chrome-pair-driver.mjs"
    require(item.is_file() and not item.is_symlink() and sha(item) == DRIVER_SHA, "Chrome UI driver changed.")
    from importlib import import_module
    sys.path.insert(0, str(FROZEN_DIR))
    try:
        result = tuple(import_module(x) for x in names)
    finally:
        del sys.path[0]
    for name, module in zip(names, result):
        require(Path(module.__file__).samefile(FROZEN_DIR / (name + ".py")), "Frozen import path changed.")
    return result


def locked_files(root, r2):
    result = {}
    for key, (basename, size, exact, digest) in INPUTS.items():
        p = root / basename
        require(r2.regular(p), "An exact input archive is missing or unsafe.")
        n = p.stat().st_size
        require((n == size if exact else 0 < n <= size) and sha(p) == digest, "An exact input archive changed.")
        result[key] = p
    return result


def assert_runtime(r2, browser, ff, pw):
    for basename, (size, digest) in BROWSER_FILES.items():
        p = browser / basename
        require(r2.regular(p) and p.stat().st_size == size and sha(p) == digest, "A pinned browser member changed.")
    for basename, digest in VERIFIERS.items():
        p = ff / basename
        require(r2.regular(p) and sha(p) == digest, "A pinned native verifier changed.")
    require(sha(pw / "node_modules" / "playwright-core" / "browsers.json") == REGISTRY_SHA,
            "Playwright Chromium registry changed.")


def extract_playwright_165(archive, dest, staging):
    # Preserve the frozen 1.64 extractor. Reuse its checked path and bounded-copy primitives.
    dest.mkdir(parents=True)
    seen = set()
    total = 0
    with tarfile.open(archive, "r:gz") as package:
        for member in package:
            rel = staging.relative_name(member.name, "package")
            key = rel.as_posix().casefold()
            total += member.size
            require(member.isfile() and key != "." and key not in seen and len(seen) < 116 and
                    0 <= member.size and total <= 13_969_978, "Unexpected fixed Playwright archive shape.")
            seen.add(key)
            with package.extractfile(member) as source:
                staging.copy_member(source, dest.joinpath(*rel.parts), member.size)
    require(len(seen) == 116 and total == 13_969_978, "Incomplete fixed Playwright archive.")
    manifest = json.loads((dest / "package.json").read_text(encoding="utf-8"))
    require(manifest["name"] == "playwright-core" and manifest["version"] == "1.65.0",
            "Wrong Playwright manifest.")


def stage_inputs(root, work, r2, staging):
    archives = locked_files(root, r2)
    ext = {}
    for label, version in PAIR:
        target = work / ("extension-" + label)
        staging.extract_zip(archives[label], target, "my-video-app-missav", 8_500_000, 80)
        ext[label] = r2.validate_extension_release(target, version)
    pw, seed, browser, ff = (work / x for x in ("playwright", "owned-seed", "browser", "native-verifiers"))
    extract_playwright_165(archives["playwright"], pw / "node_modules" / "playwright-core", staging)
    (pw / "package.json").write_text('{"private":true}\n', encoding="ascii")
    staging.extract_seed_tool(archives["seed"], seed)
    with ZipFile(archives["browser"]) as archive:
        members = archive.infolist()
        require(len(members) == 305 and all(not x.is_dir() for x in members) and
                sum(x.file_size for x in members) == 471_925_977, "The official browser archive shape differs.")
    staging.extract_zip(archives["browser"], browser, "chrome-win64", 471_925_977, 305)
    ff.mkdir()
    with ZipFile(archives["desktop-verifiers"]) as archive:
        for basename in VERIFIERS:
            name = "MyVideoApp/runtime/ffmpeg/" + basename
            require(archive.namelist().count(name) == 1, "Missing exact native verifier archive slot.")
            member = archive.getinfo(name)
            require(not member.is_dir() and 0 < member.file_size <= 250_000_000, "Native verifier size is out of bounds.")
            with archive.open(member) as src:
                staging.copy_member(src, ff / basename, member.file_size)
    assert_runtime(r2, browser, ff, pw)
    return ext, pw, seed, browser, ff


class DenyProxy:
    """Owned loopback sink; never relays. Proves even another loopback port is not bypassed."""
    def __init__(self):
        self.canary, self.other = 0, 0
        self.other_before_first_canary, self.origin_form_canary_gets = 0, 0
        self.other_methods = dict.fromkeys(PROXY_METHOD_KINDS, 0)
        self.lock = threading.Lock()
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def deny(self):
                expected = f"http://127.0.0.1:{self.server.server_port}{PROXY_CANARY_PATH}"
                if self.command == "GET" and self.path == expected:
                    with owner.lock:
                        owner.canary = min(PROXY_COUNT_CAP, owner.canary + 1)
                else:
                    owner.record_other(self.command, self.command == "GET" and self.path == PROXY_CANARY_PATH)
                self.send_response(403)
                for name, value in (("Content-Length", "0"), ("Cache-Control", "no-store"),
                        ("Access-Control-Allow-Origin", "*"), ("X-Owned-Proxy-Guard", "1"),
                        ("Access-Control-Expose-Headers", "X-Owned-Proxy-Guard")):
                    self.send_header(name, value)
                self.end_headers()
            do_GET = do_HEAD = do_CONNECT = do_OPTIONS = do_POST = do_PUT = do_DELETE = deny
            def send_error(self, code, message=None, explain=None):
                # A parser rejection or unsupported method must not escape the zero-other gate.
                owner.record_other("unparsedOrUnsupported", False)
                super().send_error(code)  # Keep the base denial status; do not echo request-derived text.
            def log_message(self, *_args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
    def __enter__(self):
        self.worker.start()
        return self
    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(5)
    def record_other(self, method, origin_form_canary):
        with self.lock:
            self.other = min(PROXY_COUNT_CAP, self.other + 1)
            kind = method if method in PROXY_METHOD_KINDS else "unparsedOrUnsupported"
            self.other_methods[kind] = min(PROXY_COUNT_CAP, self.other_methods[kind] + 1)
            if self.canary == 0:
                self.other_before_first_canary = min(PROXY_COUNT_CAP, self.other_before_first_canary + 1)
            if origin_form_canary:
                self.origin_form_canary_gets = min(PROXY_COUNT_CAP, self.origin_form_canary_gets + 1)

    def proof(self):
        with self.lock:
            return self.canary, self.other

    def boundary_counts(self):
        with self.lock:
            return {"exactCanaryGets": self.canary, "otherRequests": self.other,
                    "otherBeforeFirstExactCanary": self.other_before_first_canary,
                    "originFormCanaryGets": self.origin_form_canary_gets,
                    "otherMethodCounts": self.other_methods.copy()}


def clean_env():
    blocked = {"node_options", "node_path", "http_proxy", "https_proxy", "all_proxy", "no_proxy",
               "debug", "debug_file", "pwdebug", "node_debug", "node_debug_native"}
    env = {k: v for k, v in os.environ.items() if k.lower() not in blocked and
           not k.lower().startswith(("playwright_", "selenium_"))}
    env.update(no_proxy="127.0.0.1,localhost", NO_PROXY="127.0.0.1,localhost")
    return env


def checked_driver_failure(directory, r2):
    p = directory / "client-failure.json"
    if not r2.regular(p) or p.stat().st_size > 512:
        return None
    try:
        x = json.loads(p.read_bytes())
        if type(x) is dict and set(x) == {"stage", "type"} and type(x["stage"]) is str and \
                type(x["type"]) is str and x["stage"] in DRIVER_STAGES and x["type"] in DRIVER_ERRORS:
            return x
    except (ValueError, OSError):
        pass
    return None


def validate_client(row, version, limit):
    require(type(row) is dict and set(row) == {"output", "elapsedSec", "chrome", "chromeExeSha256",
            "extensionVersion", "platform", "sandbox", "proxyCanaryDenied", "nativeSaveComplete"},
            "Unexpected client proof fields.")
    require(row["extensionVersion"] == version and row["chrome"] == CHROMIUM and row["platform"] == "win32" and
            row["chromeExeSha256"] == BROWSER_FILES["chrome.exe"][1] and
            all(row[x] is True for x in ("sandbox", "proxyCanaryDenied", "nativeSaveComplete")) and
            isinstance(row["output"], str) and type(row["elapsedSec"]) in (int, float) and
            math.isfinite(row["elapsedSec"]) and 0 < row["elapsedSec"] <= limit, "Unexpected native client identity.")


def run_arm(host, directory, label, release, tool, data, media, av, budget, seen, state):
    node, pw, browser, ff, r2 = tool
    ext_root, ext_id = release
    directory.mkdir()
    r2.gate_disk(directory, max(8 * r2.GIB, math.ceil(3.36 * data["servedAssetBytes"]) + r2.GIB))
    nonce, url = host.register()
    require(nonce not in seen, "Owned origin nonce was reused.")
    seen.add(nonce)
    with DenyProxy() as sink:
        state("true_browser_ui")
        try:
            r2.bounded_cmd([node, HERE / "chrome-pair-driver.mjs", pw, ext_root, ext_id["version"],
                            browser / "chrome.exe", directory, url, sink.server.server_port, budget],
                           budget + 120, cwd=directory, env=clean_env())
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            typed = checked_driver_failure(directory, r2)
            if typed:
                state("true_browser_ui", typed)
            raise
        state("loopback_proxy_boundary")
        counts = sink.boundary_counts()
        if (counts["exactCanaryGets"], counts["otherRequests"]) != (1, 0):
            state("loopback_proxy_boundary", None, counts)
            raise RuntimeError("Expected exactly one proxied local canary and zero other proxy requests.")
    state("full_wire_proof")
    audit = host.validate(nonce)
    require(audit["servedAssetDigestsVerified"] is True and audit["bodyCount"] == len(data["segments"]) and
            audit["freshBodyBytes"] == data["servedAssetBytes"], "Owned origin exact full wire proof failed.")
    state("full_saved_av")
    path = directory / "client.json"
    require(r2.regular(path) and path.stat().st_size < 8192, "Invalid private client proof file.")
    row = json.loads(path.read_bytes())
    validate_client(row, ext_id["version"], budget + 2)
    saved = r2.verify_output(row, directory, data, media, SimpleNamespace(ffmpeg=ff / "ffmpeg.exe",
                             ffprobe=ff / "ffprobe.exe", timeout=420))
    require(row["decoded"] == av and row["probe"]["audio"] == media["audio"], "Saved A/V differs from the source.")
    paths = list((directory / "save").iterdir())
    require(len(paths) == 1 and saved.samefile(paths[0]), "Unexpected saved files or leftovers.")
    saved.unlink()
    path.unlink()
    return {"arm": label, "extensionVersion": row["extensionVersion"], "elapsedSec": row["elapsedSec"],
            "chromeVersion": row["chrome"], "chromeExeSha256": row["chromeExeSha256"],
            "savedBytes": row["savedBytes"], "savedSha256": row["savedSha256"], "decodedSha256": row["decoded"],
            "freshBodyBytes": audit["freshBodyBytes"], "freshBodyCount": audit["bodyCount"],
            "servedAssetDigestsVerified": True, "completePlaylistGETs": audit["completePlaylistGETs"],
            "proxyCanaries": 1, "otherProxyRequests": 0, "nativeChromeSaveComplete": True, **row["probe"]}


def checked_pair(rows):
    require([x["arm"] for x in rows] == ["B", "A"], "Expected one B then A in the same allocation.")
    b, a = rows
    require((b["extensionVersion"], a["extensionVersion"]) == ("1.20.6", "1.20.5"), "Incorrect A/B release order.")
    for k in ("decodedSha256", "savedBytes", "savedSha256", "video", "audio", "freshBodyCount",
              "freshBodyBytes", "chromeVersion", "chromeExeSha256"):
        require(a[k] == b[k], "An original stream, runtime, or exact paired save identity differs.")
    return {"throughputGainPctDiagnosticOnly": 100 * (a["elapsedSec"] / b["elapsedSec"] - 1),
            "elapsedReductionPctDiagnosticOnly": 100 * (1 - b["elapsedSec"] / a["elapsedSec"])}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--inputs", type=Path, required=True)
    args.add_argument("--run-dir", type=Path, required=True)
    args.add_argument("--admission", action="store_true", help="After two tiny passes, do one matched 2.30GB BA.")
    opt = args.parse_args()
    if not (os.name == "nt" and sys.platform == "win32" and platform.machine().upper() == "AMD64" and
            os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "AMD64" and
            os.environ.get("PROCESSOR_ARCHITEW6432", "").upper() in ("", "AMD64")):
        print("Native Windows x64 is required.", file=sys.stderr)
        return 2
    r2, staging, fixture = load_frozen()
    inputs = r2.trusted_dir(opt.inputs)
    parent = r2.trusted_dir(opt.run_dir.absolute().parent)
    required = opt.run_dir.name
    require(required not in ("", ".", "..") and not parent.is_relative_to(inputs), "Choose a separate private run folder.")
    work = parent / required
    work.mkdir()
    report = {"schema": "myapps-private-native-owned-chrome-admission-v1", "nativeWindowsX64": True,
              "status": "blocked", "performanceQualified": False, "productReleaseQualified": False,
              "actualSiteMeasured": False, "noUserMedia": True, "visualUpscaleMeasured": False,
              "requestedAdmission": opt.admission, "order": "BA", "admissionFixedResponseStartDelayMs": ORIGIN_DELAY_MS,
              "tinyPasses": []}
    def state(name, client=None, proxy=None):
        report["phase"] = name
        if client:
            report["clientFailure"] = client
        if proxy is not None:
            report["proxyBoundaryCounts"] = proxy
        r2.write_json(work / ".chrome-admission.next", report)
        os.replace(work / ".chrome-admission.next", work / "chrome-admission.json")
    try:
        state("capacity")
        r2.gate_disk(work, 12 * r2.GIB)
        state("stage_exact_inputs")
        ext, pw, seed, browser, ff = stage_inputs(inputs, work, r2, staging)
        report["inputSha256"] = {k: x[3] for k, x in INPUTS.items()}
        report["extensionTrees"] = {k: i[1]["packageTreeSha256"] for k, i in ext.items()}
        report["runtime"] = {"playwright": "1.65.0", "chromium": CHROMIUM,
                             "chromeExeSha256": BROWSER_FILES["chrome.exe"][1],
                             "chromeDllSha256": BROWSER_FILES["chrome.dll"][1],
                             "ffmpegSha256": VERIFIERS["ffmpeg.exe"], "ffprobeSha256": VERIFIERS["ffprobe.exe"],
                             "windowsBuild": sys.getwindowsversion().build, "logicalCpus": os.cpu_count()}
        state("verify_native_tools")
        node_cmd = shutil.which("node.exe")
        require(node_cmd and r2.regular(Path(node_cmd)), "Native Node 24 executable is required.")
        node = Path(node_cmd).resolve(strict=True)
        node_v = r2.bounded_cmd([node, "--version"], 20, env=clean_env(), cwd=work).strip()
        require(re.fullmatch(r"v24\.\d+\.\d+", node_v), "Expected native Node 24.")
        report["runtime"].update(nodeVersion=node_v, nodeSha256=sha(node))
        for label in ("ffprobe", "ffmpeg"):
            output = r2.bounded_cmd([ff / (label + ".exe"), "-version"], 30, cwd=work).splitlines()[0]
            require(output.startswith(label + " version ") and "g6882969ce9" in output, "Wrong native FFmpeg family.")
        def builder(out, small):
            r2.bounded_cmd([node, FROZEN_DIR / "owned-seed.mjs", seed, "tiny" if small else "full", out],
                           180, env=clean_env(), cwd=work)
        rows, scores = [], {}
        for small in ((True, False) if opt.admission else (True,)):
            mode, limit = ("tiny", 100) if small else ("admission", 420)
            run = work / mode
            run.mkdir()
            state(mode + "_fixture")
            folder, contents, data = r2.make_fixture(run, ff / "ffmpeg.exe", ff / "ffprobe.exe",
                r2.PILOT_VIDEO_MIN if small else fixture.MIN_BYTES, small, seed_builder=builder)
            state(mode + "_source_probe_and_decode")
            media = r2.probe_media(ff / "ffprobe.exe", folder / "index.m3u8")
            av = r2.stream_sig(ff / "ffmpeg.exe", folder / "index.m3u8", 420)
            if not small:
                proof = fixture.fixture_identity(data, contents)
                require(all(proof[x] == expected for x, expected in SUPPORT.items()) and av == SOURCE_AV,
                        "The locked 2.30 GB synthetic fixture did not reproduce exactly.")
                report["source"] = {**proof, "decodedSha256": av, **media}
            rows, seen = [], set()
            with r2.LocalOrigin(folder, contents, data, delay_ms=0 if small else ORIGIN_DELAY_MS,
                                verify_served_digests=True) as host:
                for label, ver in PAIR:
                    prefix = mode + "_" + label.lower() + "_"
                    rows.append(run_arm(host, run / label, label, ext[label], (node, pw, browser, ff, r2),
                        data, media, av, limit, seen, lambda n, c=None, p=None: state(prefix + n, c, p)))
                    if small:
                        report["tinyPasses"].append({"arm": label, "version": ver, "exactWireAndFullAV": True,
                                                      "realChromeSave": True, "ownedProxyCanaryDenied": True})
            require(len(seen) == 2, "Two distinct owned arm URLs required.")
            if not small:
                state("admission_exact_paired_saved_identity")
                scores = checked_pair(rows)
        state("final_runtime_and_extensions_unchanged")
        assert_runtime(r2, browser, ff, pw)
        for label, ver in PAIR:
            require(ext[label][1] == r2.validate_extension_release(ext[label][0], ver)[1], "Official extension changed.")
        if opt.admission:
            report.update(admissionRows=rows, sameNativeAllocation=True, **scores)
        report["status"] = "admission_pass" if opt.admission else "both_tiny_passed"
        state("done")
        return 0
    except Exception as error:
        report["status"] = "blocked"
        for x in ("admissionRows", "throughputGainPctDiagnosticOnly", "elapsedReductionPctDiagnosticOnly"):
            report.pop(x, None)
        report["failureClass"] = type(error).__name__ if isinstance(error, (
            OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired)) else "UnexpectedFailure"
        state(report["phase"])
        print("Owned Chrome run blocked: " + report["phase"] + " (" + report["failureClass"] + ").", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
