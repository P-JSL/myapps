#!/usr/bin/env python3
"""One pinned Windows x64 owned Chrome BA at 130 ms; diagnostic only."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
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
from urllib.request import ProxyHandler, Request, build_opener

HERE = Path(__file__).resolve().parent
BASE_NAME = "owned_chrome_tiny.py"
BASE_BYTES = 18_813
BASE_SHA256 = "4a589ce1b7a5990b3bcab0084aa19a1be315c03210416e45ee126dce11efef8a"
REPO = "P-JSL/myapps"
REPO_ID = 1423914206
REF = "refs/heads/codex/windows-owned-chrome-cft158-130ms-ba"
WORKFLOW = ".github/workflows/verify-windows-owned-chrome-admission.yml"
JOB = "chrome-owned-admission"
PROOF_TOKEN = "MYAPPS_TINY_WITNESS_TOKEN"
SCHEMA = "myapps-owned-native-windows-chrome-130ms-ba-v1"
TINY_RUN = 47509683945
TINY_WORKFLOW = 441843212
TINY_ARTIFACT = 15928401115
TINY_ARTIFACT_BYTES = 1214
TINY_HEAD = "6bd0514f0e1a72fcb80de9e2232cb6dd20e2517e"
TINY_BRANCH = "codex/windows-owned-chrome-tiny-cft158"
TINY_PATH = ".github/workflows/verify-windows-owned-chrome-tiny.yml"
TINY_ARCHIVE_SHA = "a00d4b72a9a5583665b18ffc664b299e623c02b246077b587fc984969fb13f42"
TINY_EXPIRY = "2026-12-08T10:31:04Z"
PREDECESSOR = {"runId": TINY_RUN, "headSha": TINY_HEAD, "artifactId": TINY_ARTIFACT,
               "artifactArchiveSha256": TINY_ARCHIVE_SHA}
API_ROOT = "https://api.github.com/repos/P-JSL/myapps/"
PROOF_COORDINATES = (("actions/runs/" + str(TINY_RUN)), ("actions/artifacts/" + str(TINY_ARTIFACT)))
MAX_METADATA = 128 * 1024
NODE_VERSION = "v24.22.3"
NODE_SHA = "86fc4785327db5f5c7558dc6156c543b433c313e813a222e088086222ab4afa6"
WINDOWS_BUILD = 26100
ORIGIN_DELAY_MS = 130
NATIVE_SECONDS = 3000
SOURCE_AV = {"v": "cbe14d9523eaab3a2abc1be04315a1bbbbb55af43fe57b0b03cd926f04d209ae",
             "a": "d4b771a2e29371657de73db149f2d782c5378c030e53b405ebb14bc4af0eef7a"}
SOURCE_PINS = {"bodyBytes": 2_304_308_480, "bodyCount": 307, "allAssetDigestsDistinct": True,
               "playlistSha256": "d6031daecc6da733d9eff9e0d6bf41eba2a6e9373858e87092ef86f9b1e0809f",
               "orderedAssetLedgerSha256": "1b32a21929c9cbcd013102b4e6ba2b2d6023ae1a2be595556c714cc945fc4b04",
               "decodedSha256": SOURCE_AV, "video": ["h264", 1280, 720], "audio": ["aac", "48000", 1]}
SUFFIX = ("true_browser_ui", "loopback_proxy_boundary", "full_wire_proof", "full_saved_av")
FULL_PHASES = frozenset(("admission_fixture", "admission_source_probe_and_decode",
                         "admission_exact_paired_saved_identity")) | frozenset(
    "admission_" + arm + "_" + suffix for arm in ("b", "a") for suffix in SUFFIX)
EVIDENCE_DIR = "owned-chrome-admission-evidence"
EVIDENCE_NAME = "chrome-130ms-admission.json"
CLOSED_ERRORS = ("HTTPError", "URLError", "Rejected", "OSError", "TimeoutExpired",
                 "RuntimeError", "PermissionError", "ValueError", "JSONDecodeError", "FileNotFoundError")
ATOM_SHA = re.compile(r"[0-9a-f]{40}")


class Rejected(RuntimeError):
    pass


def need(check):
    if not check:
        raise Rejected()


def load_frozen():
    path = HERE / BASE_NAME
    info = path.lstat()
    need(stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400 and
         info.st_size == BASE_BYTES)
    with path.open("rb") as f:
        data = f.read(BASE_BYTES + 1)
    need(len(data) == BASE_BYTES and hashlib.sha256(data).hexdigest() == BASE_SHA256)
    spec = importlib.util.spec_from_file_location("reviewed_chrome_tiny", path)
    need(spec is not None and spec.loader is not None)
    module = importlib.util.module_from_spec(spec)
    # Execute the bytes just proved rather than reopening or using an import search path.
    exec(compile(data, str(path), "exec"), vars(module))
    return module


def allocation(env, *, native, cpus):
    required = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": REPO, "GITHUB_REF": REF,
                "GITHUB_JOB": JOB, "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ATTEMPT": "1",
                "RUNNER_ENVIRONMENT": "github-hosted", "RUNNER_OS": "Windows", "RUNNER_ARCH": "X64",
                "PROCESSOR_ARCHITECTURE": "AMD64"}
    need(native and cpus == 4 and all(env.get(k) == v for k, v in required.items()))
    runid, sha = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_SHA", "")
    need(re.fullmatch(r"[1-9][0-9]{0,15}", runid) and ATOM_SHA.fullmatch(sha) and sha != TINY_HEAD and
         env.get("GITHUB_WORKFLOW_SHA") == sha and env.get("GITHUB_WORKFLOW_REF") == REPO + "/" + WORKFLOW + "@" + REF and
         env.get("PROCESSOR_ARCHITEW6432", "") in ("", "AMD64"))
    return {"runId": int(runid), "headSha": sha, "attempt": 1, "logicalCpus": cpus}


def require_metadata(base, run, artifact, now):
    need(base.exact_shape(run, {"id": TINY_RUN, "workflow_id": TINY_WORKFLOW, "head_sha": TINY_HEAD,
         "head_branch": TINY_BRANCH, "path": TINY_PATH, "event": "push", "status": "completed",
         "conclusion": "success", "run_attempt": 1}))
    for key in ("repository", "head_repository"):
        need(base.exact_shape(run.get(key), {"id": REPO_ID, "full_name": REPO, "private": False}))
    need(base.exact_shape(artifact, {"id": TINY_ARTIFACT, "name": "windows-owned-chrome-tiny-" + str(TINY_RUN),
         "size_in_bytes": TINY_ARTIFACT_BYTES, "expired": False, "expires_at": TINY_EXPIRY,
         "digest": "sha256:" + TINY_ARCHIVE_SHA}))
    need(base.exact_shape(artifact.get("workflow_run"), {"id": TINY_RUN, "repository_id": REPO_ID,
         "head_repository_id": REPO_ID, "head_branch": TINY_BRANCH, "head_sha": TINY_HEAD}))
    need(now < expiration())


def expiration():
    return datetime.strptime(TINY_EXPIRY, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def read_metadata(base, opener, relative, token):
    need(relative in PROOF_COORDINATES and type(token) is str and re.fullmatch(r"[A-Za-z0-9_.-]{16,512}", token))
    url = API_ROOT + relative
    req = Request(url, headers={"Accept": "application/vnd.github+json", "Accept-Encoding": "identity",
                               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "owned-chrome-tiny-proof",
                               "Authorization": "Bearer " + token}, method="GET")
    with opener.open(req, timeout=20) as response:
        need(response.status == 200 and response.geturl() == url and
             response.headers.get("Content-Encoding") in (None, "identity"))
        body = response.read(MAX_METADATA + 1)
    need(0 < len(body) <= MAX_METADATA)
    item = json.loads(body, object_pairs_hook=base.strict_object, parse_constant=no_constants)
    need(type(item) is dict)
    return item


def marker(identity):
    return {"schema": "myapps-owned-chrome-reviewed-tiny-prerequisite-v1",
            "allocation": identity, "reviewedPriorTiny": PREDECESSOR}


def marker_bytes(identity):
    return json.dumps(marker(identity), sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def read_marker(base, proof, identity):
    need(datetime.now(timezone.utc) < expiration())
    expected = marker_bytes(identity)
    need(base.ordinary(proof, stat.S_ISREG).st_size == len(expected))
    with proof.open("rb") as f:
        need(f.read(len(expected) + 1) == expected)


def locked_node(base, cache):
    installed = base.trusted_dir(cache / "node" / NODE_VERSION[1:])
    node = base.trusted_dir(installed / "x64") / "node.exe"
    base.ordinary(installed / "x64.complete", stat.S_ISREG)
    size = base.ordinary(node, stat.S_ISREG).st_size
    need(8 * (1 << 20) <= size <= 160 * (1 << 20) and base.hash_path(node, size) == NODE_SHA)
    return node


def native_args(python, inputs, run):
    # Unmodified runner (and immutable driver) first executes both fresh tinies, then one full BA.
    # No argument comes from a dispatch or user source.
    return [str(python), "-I", "-B", str(HERE / "chrome_pair.py"),
            "--inputs", str(inputs), "--run-dir", str(run), "--admission"]


def value_in(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def no_constants(_):
    raise Rejected()


def typed_source(base, source):
    need(base.exact_shape(source, SOURCE_PINS) and set(source) == set(SOURCE_PINS) | {"duration"} and
         type(source["audio"][2]) is int and value_in(source["duration"], 600, 2400))
    return {**SOURCE_PINS, "durationSec": source["duration"]}


def typed_row(base, row, arm, version, source):
    fixed = {"arm": arm, "extensionVersion": version, "chromeVersion": base.RUNTIME_PINS["chromium"],
             "chromeExeSha256": base.RUNTIME_PINS["chromeExeSha256"], "decodedSha256": SOURCE_AV,
             "freshBodyBytes": SOURCE_PINS["bodyBytes"], "freshBodyCount": SOURCE_PINS["bodyCount"],
             "servedAssetDigestsVerified": True, "proxyCanaries": 1, "otherProxyRequests": 0,
             "nativeChromeSaveComplete": True, "video": SOURCE_PINS["video"], "audio": SOURCE_PINS["audio"]}
    numerics = {"elapsedSec", "savedBytes", "savedSha256", "completePlaylistGETs", "duration"}
    need(base.exact_shape(row, fixed) and set(row) == set(fixed) | numerics)
    need(value_in(row["elapsedSec"], .001, 422) and type(row["savedBytes"]) is int and
         2_000_000_001 <= row["savedBytes"] <= 2_800_000_000 and type(row["savedSha256"]) is str and
         base.HEX.fullmatch(row["savedSha256"]) and type(row["completePlaylistGETs"]) is int and
         1 <= row["completePlaylistGETs"] <= 64 and type(row["audio"][2]) is int and
         value_in(row["duration"], 600, 2400) and
         abs(row["duration"] - source["durationSec"]) <= .20)
    return fixed | {key: row[key] for key in numerics}


def native_projection(base, raw, rc):
    need(base.exact_shape(raw, {**base.RAW_SCOPE, "requestedAdmission": True}))
    phase = raw.get("phase")
    tiny = raw.get("tinyPasses")
    need(type(phase) is str and phase in base.ARENA | FULL_PHASES and type(tiny) is list and
         len(tiny) <= 2 and all(base.exact_shape(x, v) and set(x) == set(v)
                                for x, v in zip(tiny, base.TINY_ROWS)))
    core = set(base.RAW_SCOPE) | {"phase", "status", "tinyPasses", "inputSha256", "extensionTrees", "runtime"}
    outcome = {"nativePhase": phase, "tinyPasses": list(base.TINY_ROWS[:len(tiny)])}
    if phase in FULL_PHASES or phase == "final_runtime_and_extensions_unchanged":
        need(len(tiny) == 2)
    if rc != 0:
        kind = raw.get("failureClass")
        need(set(raw) <= core | {"source", "failureClass", "clientFailure", "proxyBoundaryCounts"} and
             raw.get("status") == "blocked" and type(kind) is str and kind in base.NATIVE_ERRORS)
        outcome["nativeFailure"] = kind
        if "source" in raw:
            typed_source(base, raw["source"])  # never publish fixture data from a failed pair
        if "clientFailure" in raw:
            role = raw["clientFailure"]
            need(phase in {"tiny_b_true_browser_ui", "tiny_a_true_browser_ui",
                           "admission_b_true_browser_ui", "admission_a_true_browser_ui"} and
                 type(role) is dict and set(role) == {"stage", "type"} and type(role["stage"]) is str and
                 role["stage"] in base.DRIVER_STAGES and type(role["type"]) is str and role["type"] in base.DRIVER_ERRORS)
            outcome.update(driverPhase=role["stage"], driverFailure=role["type"])
        if "proxyBoundaryCounts" in raw:
            expected_rows = (base.PROXY_BOUNDARY_PHASES |
                {"admission_b_loopback_proxy_boundary": 2, "admission_a_loopback_proxy_boundary": 2})
            need(phase in expected_rows and len(tiny) == expected_rows[phase] and
                 kind == "RuntimeError" and "clientFailure" not in raw)
            outcome["proxyBoundaryCounts"] = base.typed_proxy_counts(raw["proxyBoundaryCounts"])
        return outcome

    extras = {"source", "admissionRows", "sameNativeAllocation",
              "throughputGainPctDiagnosticOnly", "elapsedReductionPctDiagnosticOnly"}
    need(set(raw) == core | extras and phase == "done" and raw["status"] == "admission_pass" and
         raw["sameNativeAllocation"] is True)
    # Reuse the exact previous tiny/input/runtime receipt contract on its known fields.
    tiny_result = base.typed_proof({**{k: raw[k] for k in core},
                                   "requestedAdmission": False, "status": "both_tiny_passed"}, 0)
    need(base.exact_shape(tiny_result["runtime"], {"nodeVersion": NODE_VERSION, "nodeSha256": NODE_SHA,
                                                 "windowsBuild": WINDOWS_BUILD}))
    source = typed_source(base, raw["source"])
    rows = raw["admissionRows"]
    need(type(rows) is list and len(rows) == 2)
    b = typed_row(base, rows[0], "B", "1.20.6", source)
    a = typed_row(base, rows[1], "A", "1.20.5", source)
    need(a["savedBytes"] == b["savedBytes"] and a["savedSha256"] == b["savedSha256"])
    gain = 100 * (a["elapsedSec"] / b["elapsedSec"] - 1)
    reduction = 100 * (1 - b["elapsedSec"] / a["elapsedSec"])
    for k, v in (("throughputGainPctDiagnosticOnly", gain), ("elapsedReductionPctDiagnosticOnly", reduction)):
        need(type(raw[k]) in (int, float) and math.isclose(raw[k], v, rel_tol=1e-12, abs_tol=1e-12))
    return tiny_result | {"source": source, "admissionRows": [b, a], "sameNativeAllocation": True,
                          "oneFullPair": True, "exactSameSavedFile": True, "noCacheOrResume": True,
                          "throughputGainPctDiagnosticOnly": gain, "elapsedReductionPctDiagnosticOnly": reduction}


def report_scope(identity):
    return {"schema": SCHEMA, "status": "blocked", "allocation": identity, "order": "BA", "originDelayMs": ORIGIN_DELAY_MS,
            "delayDefinition": "fixed_loopback_response_start_not_network_rtt",
            "noUserMedia": True, "actualSiteMeasured": False, "performanceQualified": False,
            "productReleaseQualified": False, "visualUpscaleMeasured": False,
            "requestedAdmissionOnly": True, "oneFullPair": False}


def report_error(result, error):
    name = type(error).__name__
    result["failureClass"] = name if name in CLOSED_ERRORS else "UnexpectedFailure"
    if isinstance(error, HTTPError) and type(error.code) is int and 100 <= error.code <= 599:
        result["httpStatus"] = error.code


def close_report(base, workspace, result, phase):
    directory = workspace / EVIDENCE_DIR
    directory.mkdir()
    need(base.trusted_dir(directory) == directory)
    base.safe_write(directory / EVIDENCE_NAME, {**result, "phase": phase})


def prove(base, workspace, proof, identity):
    result = report_scope(identity)
    phase = "prior_tiny_run_metadata"
    try:
        token = os.environ.pop(PROOF_TOKEN, None)
        opener = build_opener(ProxyHandler({}), base.NoAutomaticRedirect())
        run = read_metadata(base, opener, PROOF_COORDINATES[0], token)
        phase = "prior_tiny_artifact_metadata"
        artifact = read_metadata(base, opener, PROOF_COORDINATES[1], token)
        del token
        require_metadata(base, run, artifact, datetime.now(timezone.utc))
        phase = "prior_tiny_marker"
        with proof.open("xb") as out:
            out.write(marker_bytes(identity))
        return 0
    except Exception as error:
        report_error(result, error)
        close_report(base, workspace, result, phase)
        print("Owned Chrome admission blocked at " + phase + ".", file=sys.stderr)
        return 1


def launch(base, workspace, temp, proof, identity):
    result = report_scope(identity)
    phase, failure = "reviewed_prior_tiny_marker", True
    try:
        need(not any(k.lower() in {PROOF_TOKEN.lower(), "gh_token", "github_token"} for k in os.environ))
        read_marker(base, proof, identity)
        result["reviewedPriorTiny"] = PREDECESSOR
        phase = "capacity"
        need(sys.getwindowsversion().build == WINDOWS_BUILD and shutil.disk_usage(temp).free >= 16 * (1 << 30))
        phase = "exact_child_sources"
        for name, (size, digest) in base.PAIR_SOURCES.items():
            need(base.hash_path(HERE / name, size) == digest)
        phase = "exact_prior_native_node"
        node = locked_node(base, base.trusted_dir(Path(os.environ["RUNNER_TOOL_CACHE"])))
        windows = base.trusted_dir(Path(os.environ["SystemRoot"]))
        stage = temp / f"owned-chrome-cft158-130ms-ba-{identity['runId']}-1"
        stage.mkdir()
        inputs, run, home = (stage / x for x in ("inputs", "run", "private-home"))
        inputs.mkdir()
        home.mkdir()
        deadline, total = time.monotonic() + 420, 0
        opener = build_opener(ProxyHandler({}), base.NoAutomaticRedirect())
        for role, spec in base.INPUTS.items():
            phase = "stage_" + role
            with (inputs / spec[0]).open("xb") as out:
                total += base.fetch_into(spec, out, deadline=deadline, opener=opener)
            need(total <= base.MAX_INPUT_BYTES)
        result.update(stagedBytes=total, stagedInputCount=len(base.INPUTS))
        phase = "native_tiny_then_one_full_ba"
        child = subprocess.run(native_args(sys.executable, inputs, run), cwd=stage,
                               env=base.child_env(os.environ, home, node.parent, windows), timeout=NATIVE_SECONDS,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        phase = "typed_admission_receipt"
        path = base.trusted_dir(run) / "chrome-admission.json"
        need(0 < base.ordinary(path, stat.S_ISREG).st_size <= base.MAX_RAW_BYTES)
        with path.open("rb") as f:
            body = f.read(base.MAX_RAW_BYTES + 1)
        need(0 < len(body) <= base.MAX_RAW_BYTES)
        raw = json.loads(body, object_pairs_hook=base.strict_object, parse_constant=no_constants)
        projection = native_projection(base, raw, child.returncode)
        result.update(projection)
        if child.returncode == 0:
            phase = "done"
            result["status"] = "admission_pass"
            failure = False
    except Exception as error:
        report_error(result, error)
    close_report(base, workspace, result, phase)
    if failure:
        print("Owned Chrome admission blocked at " + phase + ".", file=sys.stderr)
    return int(failure)


def main():
    try:
        need(sys.argv[1:] in ([], ["--prove-prior-tiny"]))
        native = os.name == "nt" and sys.platform == "win32" and platform.machine().upper() == "AMD64"
        identity = allocation(os.environ, native=native, cpus=os.cpu_count())
        base = load_frozen()
        temp = base.trusted_dir(Path(os.environ["RUNNER_TEMP"]))
        workspace = base.trusted_dir(Path(os.environ["GITHUB_WORKSPACE"]))
        need(HERE == workspace / "tests" / "windows_owned_chrome_pair")
        base.trusted_dir(HERE)
        proof = temp / f"owned-chrome-cft158-prior-tiny-{identity['runId']}-1.json"
        if sys.argv[1:]:
            return prove(base, workspace, proof, identity)
        return launch(base, workspace, temp, proof, identity)
    except Exception:
        print("Owned Chrome admission blocked at runner scope.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
