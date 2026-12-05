#!/usr/bin/env python3
"""Disposable Actions wrapper for the pinned, owned Windows Chrome tiny smoke only."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

REF = "refs/heads/codex/windows-owned-chrome-tiny-cft158"
REPO = "P-JSL/myapps"
JOB = "chrome-tiny-only"
WORKFLOW = ".github/workflows/verify-windows-owned-chrome-tiny.yml"
HERE = Path(__file__).resolve().parent
SCHEMA = "myapps-owned-native-windows-chrome-tiny-v1"
GITHUB_RELEASE = "https://github.com/P-JSL/myapps/releases/download/"
RELEASE_TARGETS = {
    GITHUB_RELEASE + "v1.20.5/my-video-app-extension-missav.zip": "c02edeff-1df1-43d6-b8d9-d0e5bec89b7a",
    GITHUB_RELEASE + "v1.20.6/my-video-app-extension-missav.zip": "5fbee3d9-8fcc-4ddc-ae55-015def49a2c6",
    GITHUB_RELEASE + "v1.20.6/my-video-app-desktop-windows-x64.zip": "0ff8aca0-b833-4e43-b248-0d320f5d1511",
}
BROWSER_GENERATION = "1793764435632884"
HEX = re.compile(r"[0-9a-f]{64}")
PAIR_SOURCES = {
    "chrome_pair.py": (23533, "7e771b792d9ab1650c596f984c3721b0c61b4b31a830093acd4404b84097426a"),
    "chrome-pair-driver.mjs": (11116, "d147e63b67a15f169896db86508cdaff5c07e69afbbde4d6010f62af0224236c"),
}
EXTENSIONS = {
    "A": "a15a40c852e6e2fb20cd04c7106570a1414bd7d15824e37be1ee3117f6b6c2f4",
    "B": "ed0a14c268ac335da3bdafac988fc910c1adf50977ccbeb81beb724a9b8e374d",
}
# Role: (local basename, starting URL, byte ceiling, exact length if known, SHA-256).
INPUTS = {
    "A": ("my-video-app-extension-missav-1.20.5.zip",
          GITHUB_RELEASE + "v1.20.5/my-video-app-extension-missav.zip", 7_563_166, True,
          "db0197fdb8a42659761466f3da7be0960099a0190ec48a29351c43713f0c6787"),
    "B": ("my-video-app-extension-missav-1.20.6.zip",
          GITHUB_RELEASE + "v1.20.6/my-video-app-extension-missav.zip", 7_572_264, True,
          "d8dacea311e46907ed223eac50b3a08fa778c9f17b3a9193613af33f40a7b324"),
    "desktop-verifiers": ("my-video-app-desktop-windows-x64.zip",
          GITHUB_RELEASE + "v1.20.6/my-video-app-desktop-windows-x64.zip", 249_929_103, True,
          "a0b53065ca671651f5889affb53d996f900d19b22c0efc8d3f390b4a5c0154b3"),
    "playwright": ("playwright-core-1.65.0.tgz",
          "https://registry.npmjs.org/playwright-core/-/playwright-core-1.65.0.tgz", 3_232_467, True,
          "315247c55a793ca760b2f05bdcee0e6a53fd65b1f22d1d3de8323c8c9395add3"),
    "seed": ("ffmpeg-core-0.12.10.tgz",
          "https://registry.npmjs.org/@ffmpeg/core/-/core-0.12.10.tgz", 21_000_000, False,
          "d00089ce82e1bdf637ddbe42e0c3d41a1ba8cf4c9e825e7fa4d0bb970e844bd4"),
    "browser": ("chrome-win64-158.0.8127.18.zip",
          "https://storage.googleapis.com/chrome-for-testing-public/158.0.8127.18/win64/chrome-win64.zip?generation=" + BROWSER_GENERATION,
          215_820_284, True, "b796e8a6231463d1a150ee679fd7cb0168b3728162d2d19bf7bbd867d60d55e2"),
}
ARENA = frozenset({"capacity", "stage_exact_inputs", "verify_native_tools",
                   "tiny_fixture", "tiny_source_probe_and_decode", "final_runtime_and_extensions_unchanged", "done"} |
                  {"tiny_" + arm + "_" + phase for arm in ("a", "b") for phase in (
                       "true_browser_ui", "loopback_proxy_boundary", "full_wire_proof", "full_saved_av")})
DRIVER_STAGES = frozenset({"driver_platform_args", "driver_exact_runtime", "driver_browser_start",
    "driver_launched_process_identity", "driver_official_extension_worker", "driver_owned_proxy_canary",
    "driver_real_form_and_output_folder", "driver_real_submit", "driver_real_save", "driver_profile_close"})
NATIVE_ERRORS = frozenset({"RuntimeError", "OSError", "FileNotFoundError", "PermissionError", "KeyError",
    "ValueError", "JSONDecodeError", "TimeoutExpired", "UnexpectedFailure"})
DRIVER_ERRORS = frozenset({"AssertionError", "Error", "TypeError", "TimeoutError", "UnexpectedFailure"})
PROXY_COUNT_CAP = 255
PROXY_METHOD_KINDS = ("GET", "HEAD", "CONNECT", "OPTIONS", "POST", "PUT", "DELETE", "unparsedOrUnsupported")
PROXY_COUNT_KEYS = frozenset({"exactCanaryGets", "otherRequests", "otherBeforeFirstExactCanary",
                             "originFormCanaryGets", "otherMethodCounts"})
PROXY_BOUNDARY_PHASES = {"tiny_b_loopback_proxy_boundary": 0, "tiny_a_loopback_proxy_boundary": 1}
RUNTIME_PINS = {
    "playwright": "1.65.0", "chromium": "158.0.8127.18",
    "chromeExeSha256": "dafaf388c1194eb610fc5706ba986eb38e5ebedb1fae44f39569e20940a3bae2",
    "chromeDllSha256": "c6b849fa1d8e4b2ddd8a8322e767b0baf00eaa3ccb3cfbe681d86daded6019ed",
    "ffmpegSha256": "84487c9a4cce09bf212bee557463dd9b6d03746f282f49c34998c06fe84b1ac1",
    "ffprobeSha256": "a463dbb10fd58d7278d7972a7d6dc98e5b2409decb9c31fcbd47b10048264c38",
}
RAW_SCOPE = {
    "schema": "myapps-private-native-owned-chrome-admission-v1", "nativeWindowsX64": True,
    "performanceQualified": False, "productReleaseQualified": False, "actualSiteMeasured": False,
    "noUserMedia": True, "visualUpscaleMeasured": False, "requestedAdmission": False,
    "order": "BA", "admissionFixedResponseStartDelayMs": 130,
}
TINY_ROWS = tuple(dict(arm=arm, version=version, exactWireAndFullAV=True, realChromeSave=True,
                       ownedProxyCanaryDenied=True) for arm, version in (("B", "1.20.6"), ("A", "1.20.5")))
MAX_INPUT_BYTES = sum(x[2] for x in INPUTS.values())
MAX_RAW_BYTES = 8192
SAMPLE_SECONDS = 1080


class Rejected(RuntimeError):
    pass


def need(condition):
    if not condition:
        raise Rejected()


def ordinary(path, kind):
    info = path.lstat()
    need(kind(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400)
    return info


def trusted_dir(path):
    need(path.is_absolute() and ".." not in path.parts)
    for p in (path, *path.parents):
        ordinary(p, stat.S_ISDIR)
    return path.resolve(strict=True)


def hash_path(path, size):
    need(ordinary(path, stat.S_ISREG).st_size == size)
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def allocation(env, *, native, cpus):
    fixed = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": REPO, "GITHUB_REF": REF,
             "GITHUB_EVENT_NAME": "push", "GITHUB_JOB": JOB, "GITHUB_RUN_ATTEMPT": "1",
             "RUNNER_ENVIRONMENT": "github-hosted", "RUNNER_OS": "Windows", "RUNNER_ARCH": "X64",
             "PROCESSOR_ARCHITECTURE": "AMD64"}
    need(native and cpus == 4 and all(env.get(k) == v for k, v in fixed.items()))
    run, sha = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_SHA", "")
    need(env.get("GITHUB_WORKFLOW_REF") == REPO + "/" + WORKFLOW + "@" + REF and
         env.get("GITHUB_WORKFLOW_SHA") == sha and env.get("PROCESSOR_ARCHITEW6432", "") in ("", "AMD64"))
    need(re.fullmatch(r"[1-9][0-9]{0,15}", run) and re.fullmatch(r"[0-9a-f]{40}", sha))
    return {"runId": int(run), "headSha": sha, "attempt": 1, "logicalCpus": cpus}


def is_release_target(source, url):
    # The intermediate signed URL is used once, only for this public repository.
    if not 0 < len(url) <= 8192 or any(ord(c) < 33 or ord(c) > 126 for c in url):
        return False
    p = urlsplit(url)
    return bool(source in RELEASE_TARGETS and p.scheme == "https" and
                p.netloc == "release-assets.githubusercontent.com" and p.query and not p.fragment and
                p.path == "/github-production-release-asset/1423914206/" + RELEASE_TARGETS[source])


class NoAutomaticRedirect(HTTPRedirectHandler):
    def redirect_request(self, *unused):
        return None


def open_public(opener, url):
    return opener.open(Request(url, headers={"User-Agent": "myapps-owned-chrome-tiny",
                      "Accept-Encoding": "identity"}, method="GET"), timeout=30)


def fetch_into(spec, out, *, deadline, opener):
    _basename, source, limit, exact, digest = spec
    need(spec in INPUTS.values())
    signed = False
    try:
        response = open_public(opener, source)
    except HTTPError as initial:
        with initial:
            target = initial.headers.get("Location", "") if initial.headers is not None else ""
            need(initial.code == 302 and is_release_target(source, target))
        response = open_public(opener, target)  # No subsequent redirect can be followed.
        signed = True
    kept = hashlib.sha256()
    total = 0
    with response:
        need(response.status == 200 and response.geturl() == (target if signed else source))
        if spec == INPUTS["browser"]:
            need(not signed and response.headers.get("x-goog-generation") == BROWSER_GENERATION)
        need(response.headers.get("Content-Encoding") in (None, "identity") and
             response.headers.get("Content-Range") is None)
        count = response.headers.get("Content-Length")
        if count is not None:
            need(re.fullmatch(r"[0-9]{1,9}", count) and 0 < int(count) <= limit and
                 (not exact or int(count) == limit))
        while True:
            need(time.monotonic() < deadline)
            chunk = response.read(1 << 20)
            if not chunk:
                break
            total += len(chunk)
            need(total <= limit)
            kept.update(chunk)
            out.write(chunk)
    need(total > 0 and (not exact or total == limit) and (count is None or total == int(count)) and
         kept.hexdigest() == digest)
    return total


def native_argv(python, inputs, run):
    # Deliberately no pass-through CLI, no dispatch input and no admission switch.
    return [str(python), "-I", "-B", str(HERE / "chrome_pair.py"),
            "--inputs", str(inputs), "--run-dir", str(run)]


def node_cache_dir(cache):
    root = trusted_dir(cache / "node")
    candidates = []
    for child in root.iterdir():
        if re.fullmatch(r"24\.[0-9]{1,4}\.[0-9]{1,4}", child.name):
            directory = trusted_dir(child / "x64")
            ordinary(directory / "node.exe", stat.S_ISREG)
            ordinary(child / "x64.complete", stat.S_ISREG)
            candidates.append((tuple(int(n) for n in child.name.split(".")), directory))
    need(bool(candidates))
    return max(candidates)[1]


def child_env(original, scratch, node, windows):
    keep = {"systemroot", "systemdrive", "windir", "comspec", "pathext", "programfiles",
            "programfiles(x86)", "programw6432", "commonprogramfiles", "commonprogramfiles(x86)",
            "commonprogramw6432", "programdata", "processor_architecture", "processor_architew6432",
            "number_of_processors", "processor_identifier", "os"}
    env = {k: v for k, v in original.items() if k.lower() in keep}
    env.update(HOME=str(scratch), USERPROFILE=str(scratch), LOCALAPPDATA=str(scratch),
               APPDATA=str(scratch), TEMP=str(scratch), TMP=str(scratch),
               PATH=os.pathsep.join((str(node), str(windows / "System32"), str(windows))))
    return env


def strict_object(pairs):
    data = {}
    for key, val in pairs:
        need(key not in data)
        data[key] = val
    return data


def exact_shape(data, fixed):
    return type(data) is dict and all(k in data and type(data[k]) is type(v) and data[k] == v
                                     for k, v in fixed.items())


def typed_proxy_counts(x):
    need(type(x) is dict and set(x) == PROXY_COUNT_KEYS)
    methods = x["otherMethodCounts"]
    need(type(methods) is dict and set(methods) == set(PROXY_METHOD_KINDS))
    def is_count(v):
        return type(v) is int and 0 <= v <= PROXY_COUNT_CAP
    need(all(is_count(x[k]) for k in PROXY_COUNT_KEYS - {"otherMethodCounts"})
         and all(is_count(v) for v in methods.values()))
    other = x["otherRequests"]
    before = x["otherBeforeFirstExactCanary"]
    need(other == min(PROXY_COUNT_CAP, sum(methods.values())) and before <= other
         and (x["exactCanaryGets"] > 0 or before == other)
         and x["originFormCanaryGets"] <= methods["GET"]
         and (x["exactCanaryGets"], other) != (1, 0))
    return {k: x[k] for k in PROXY_COUNT_KEYS - {"otherMethodCounts"}} | {
        "otherMethodCounts": {k: methods[k] for k in PROXY_METHOD_KINDS}}


def typed_proof(raw, rc):
    """Return only known fixed/numeric fields, never an arbitrary record from a child."""
    need(exact_shape(raw, RAW_SCOPE) and type(raw.get("tinyPasses")) is list)
    phase = raw.get("phase")
    need(type(phase) is str and phase in ARENA)
    rows = raw["tinyPasses"]
    need(len(rows) <= 2 and all(exact_shape(r, fixed) and set(r) == set(fixed)
                                for r, fixed in zip(rows, TINY_ROWS)))
    allowed = set(RAW_SCOPE) | {"phase", "status", "tinyPasses", "inputSha256", "extensionTrees", "runtime"}
    result = {"nativePhase": phase, "tinyPasses": list(TINY_ROWS[:len(rows)])}
    if rc != 0:
        error = raw.get("failureClass")
        need(set(raw) <= allowed | {"failureClass", "clientFailure", "proxyBoundaryCounts"} and
             raw.get("status") == "blocked" and
             type(error) is str and error in NATIVE_ERRORS)
        result["nativeFailure"] = error
        driver = raw.get("clientFailure")
        if driver is not None:
            need(type(driver) is dict and set(driver) == {"stage", "type"} and
                 type(driver["stage"]) is str and driver["stage"] in DRIVER_STAGES and
                 type(driver["type"]) is str and driver["type"] in DRIVER_ERRORS)
            result["driverPhase"] = driver["stage"]
            result["driverFailure"] = driver["type"]
        if "proxyBoundaryCounts" in raw:
            need(phase in PROXY_BOUNDARY_PHASES and len(rows) == PROXY_BOUNDARY_PHASES[phase]
                 and error == "RuntimeError" and "clientFailure" not in raw)
            result["proxyBoundaryCounts"] = typed_proxy_counts(raw["proxyBoundaryCounts"])
        return result
    need(set(raw) == allowed and phase == "done" and raw.get("status") == "both_tiny_passed" and len(rows) == 2)
    need(raw.get("inputSha256") == {k: row[4] for k, row in INPUTS.items()} and raw.get("extensionTrees") == EXTENSIONS)
    runtime = raw.get("runtime")
    need(exact_shape(runtime, RUNTIME_PINS) and
         set(runtime) == set(RUNTIME_PINS) | {"windowsBuild", "logicalCpus", "nodeVersion", "nodeSha256"})
    need(type(runtime["windowsBuild"]) is int and 0 < runtime["windowsBuild"] < 100_000 and
         type(runtime["logicalCpus"]) is int and runtime["logicalCpus"] == 4)
    need(type(runtime["nodeVersion"]) is str and re.fullmatch(r"v24\.[0-9]{1,4}\.[0-9]{1,4}", runtime["nodeVersion"])
         and type(runtime["nodeSha256"]) is str and HEX.fullmatch(runtime["nodeSha256"]))
    result.update(runtime=runtime, extensionTrees=EXTENSIONS, inputSha256={k: row[4] for k, row in INPUTS.items()})
    return result


def safe_write(path, payload):
    out = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
    need(0 < len(out) <= MAX_RAW_BYTES)
    with path.open("xb") as f:
        f.write(out)


def main():
    native = os.name == "nt" and sys.platform == "win32" and platform.machine().upper() == "AMD64"
    try:
        need(len(sys.argv) == 1)
        identity = allocation(os.environ, native=native, cpus=os.cpu_count())
        temp = trusted_dir(Path(os.environ["RUNNER_TEMP"]))
        workspace = trusted_dir(Path(os.environ["GITHUB_WORKSPACE"]))
        need(HERE == workspace / "tests" / "windows_owned_chrome_pair")
        trusted_dir(HERE)
        evidence_dir = workspace / "owned-chrome-tiny-evidence"
        evidence_dir.mkdir()
        destination = evidence_dir / "chrome-tiny.json"
    except Exception:
        print("Owned Chrome tiny blocked at runner scope.", file=sys.stderr)
        return 1

    phase = "scope"
    result = {"schema": SCHEMA, "status": "blocked", "allocation": identity, "tinyOnly": True,
              "noUserMedia": True, "actualSiteMeasured": False, "performanceQualified": False,
              "productReleaseQualified": False, "visualUpscaleMeasured": False, "originDelayMs": 0}
    failure = True
    try:
        phase = "capacity"
        need(shutil.disk_usage(temp).free >= 12 * (1 << 30))
        phase = "exact_child_sources"
        for name, (size, digest) in PAIR_SOURCES.items():
            need(hash_path(HERE / name, size) == digest)
        phase = "cached_native_node"
        node = node_cache_dir(trusted_dir(Path(os.environ["RUNNER_TOOL_CACHE"])))
        windows = trusted_dir(Path(os.environ["SystemRoot"]))
        stage = temp / f"owned-chrome-tiny-{identity['runId']}-1"
        stage.mkdir()
        inputs, run, home = stage / "inputs", stage / "run", stage / "private-home"
        inputs.mkdir()
        home.mkdir()
        deadline = time.monotonic() + 420
        total = 0
        opener = build_opener(ProxyHandler({}), NoAutomaticRedirect())
        for role, spec in INPUTS.items():
            phase = "stage_" + role
            with (inputs / spec[0]).open("xb") as out:
                total += fetch_into(spec, out, deadline=deadline, opener=opener)
            need(total <= MAX_INPUT_BYTES)
        result.update(stagedBytes=total, stagedInputCount=len(INPUTS))
        phase = "native_tiny"
        child = subprocess.run(native_argv(sys.executable, inputs, run), cwd=stage,
                               env=child_env(os.environ, home, node, windows), timeout=SAMPLE_SECONDS,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        phase = "typed_tiny_receipt"
        path = trusted_dir(run) / "chrome-admission.json"
        need(0 < ordinary(path, stat.S_ISREG).st_size <= MAX_RAW_BYTES)
        with path.open("rb") as f:
            body = f.read(MAX_RAW_BYTES + 1)
        need(len(body) <= MAX_RAW_BYTES)
        raw = json.loads(body, object_pairs_hook=strict_object)
        result.update(typed_proof(raw, child.returncode))
        if child.returncode == 0:
            phase = "done"
            result["status"] = "both_tiny_passed"
            failure = False
    except Exception as err:
        kind = type(err).__name__
        result["failureClass"] = (kind if kind in NATIVE_ERRORS or kind in (
            "HTTPError", "URLError", "Rejected") else "UnexpectedFailure")
        if isinstance(err, HTTPError) and type(err.code) is int and 100 <= err.code <= 599:
            result["httpStatus"] = err.code
    result["phase"] = phase
    need(trusted_dir(evidence_dir) == destination.parent)
    safe_write(destination, result)
    if failure:
        print("Owned Chrome tiny blocked at " + phase + ".", file=sys.stderr)
    return int(failure)


if __name__ == "__main__":
    raise SystemExit(main())
