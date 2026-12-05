#!/usr/bin/env python3
"""One proof-bound Windows desktop owned HLS zero-delay timing diagnostic."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import sys
import urllib.error
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paired_provenance import (
    BUILDER_BLOB, CANDIDATE_CLEAN, CANDIDATE_GIT, CHANGED, CLEAN_ENGINE, DIR,
    LOCK_BLOB, RUNTIME_TREE, inputs, r2, unique_json,
)
from paired_protocol import EvidenceError, need
from paired_desktop_qualifier import ADMITTED_SHA
from paired_desktop_0ms_telemetry import PLAN_ID

CANDIDATE_TREE = "1823d4d9cc6082a2165c15d63b940f4c17399c07"
CANDIDATE_PACKAGE_TREE = "3ba9758c15097b3d3130d63ae5691742207fa7f574ef931901cf7f468b6f8cb6"
CANDIDATE_MANIFEST = "1b7d133b280cca2f66e3cfe2041f498cf53a4d81106c7fbdaae83c39bb163736"
STABLE_PACKAGE_TREE = "c433673bf2672d9f5e8a30ee6c9f7a6d626520e0e4c3447beb232735af8cb631"
STABLE_MANIFEST = "e28ebc647d5633c42f97ebf781d007749d164bf8313e701daab6f0269b64aa1d"
PACKAGE_JSON_BLOB = "bddf5d57428fcea6ea5b386146b309c2265911af"
CANDIDATE_SOURCE_BLOBS = {
    **{name: both[1] for name, both in CHANGED.items() if name.startswith("desktop/")},
    "desktop/THIRD_PARTY_NOTICES.md": "11a5e0475c439c5c30cc73aec6587ba2a2811c97",
    "desktop/activity.py": "0f4686b34886ab538a19ff012ef6c4208fbe91ef",
    "desktop/dependencies-lock.json": LOCK_BLOB,
    "desktop/missav.py": "01cf46bb0176e3c8999c68ba02c2b0e890061b91",
    "desktop/theme.py": "1b6d000b6072b6da3f0afb73bd69d4ee96f61aac",
    "package.json": PACKAGE_JSON_BLOB,
    "scripts/build-desktop.py": BUILDER_BLOB,
}
CLEAN_OLD = rb"(?:\.part(?:-Frag\d+)?)?(?:\.ytdl)?"
CLEAN_NEW = rb"(?:\.part(?:-Frag\d+(?:\.part)?)?)?(?:\.ytdl)?"
REPO = "P-JSL/myapps"
BRANCH = "codex/windows-owned-hls-desktop-0ms-telemetry-schema-pin"
PROOF_JOB = "one-native-desktop-qualifier"
ADMISSION_SCHEMA = "myapps-owned-windows-desktop-pair-admission-v1"
SCHEMA = "myapps-owned-windows-desktop-0ms-telemetry-v1"
PROOF_SCHEMA = "myapps-owned-desktop-cancel-proof-receipt-0ms-telemetry-v1"
POSITIVE_ADMISSION = {
    "runId": 47500765527, "artifactId": 15925250536,
    "headSha": "8edcf1b873403167775d758d63c5beb0f5fb2f28", "artifactArchiveSha256": ADMITTED_SHA,
}
QUALIFIER_PARENT = {
    "runId": 47502561427, "artifactId": 15926109144,
    "headSha": "0e120d669f141f7ca04486c8008798a9c93cc69b",
    "artifactArchiveSha256": "e1a61cc02c34036d20aeb45b67bb83d37bf8ab128ef243f1952c9ea527e634d4",
}
MAX_REPORT_BYTES = 16_384
PROOF_TOKEN_ENV = "MYAPPS_CANCEL_PROOF_TOKEN"
ADMISSION_LOCK_SHA256 = "12dee488d52d7f0bed7c9abebc5df88f9d6219da87ffbde8c9c877c7c49db540"
CANCEL_BRANCH = "codex/windows-owned-hls-matched-cancel-diagnostic"
CANCEL_WORKFLOW = ".github/workflows/verify-windows-owned-hls-matched-cancel.yml"
# Exact root-reviewed positive native receipt; not a branch-family allowlist.
CANCEL_EVIDENCE = (
    47495906657, "6c74cb36800927ddee4a3e7f922b70ac2ab6e88b", 15922777737,
    "3f14462052a15da3f41111e3b7cdb19a480c9ada02140a37cfb7f7c275e35aa0",
)
API_ROOT = "https://api.github.com/repos/P-JSL/myapps"
PROOF_ROUTES = {
    "cancel_run": f"/actions/runs/{CANCEL_EVIDENCE[0]}",
    "cancel_artifact": f"/actions/artifacts/{CANCEL_EVIDENCE[2]}",
}
CANDIDATE_COMMIT_ROUTE = "/git/commits/" + CANDIDATE_GIT
PROOF_TOKEN = re.compile(r"[A-Za-z0-9_.-]{16,2048}")
AUTHORIZATION_CONDITIONS = (
    "matchedA904ParentAndCleanupVerified", "realPayloadCancelVerified", "cleanedOwnedResidueIsZero",
    "foreignOwnershipRetained", "sameRuntimeVerified",
)
POS_ID = (int, re.compile(r"[1-9][0-9]{0,15}"))
SHA1 = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")


class StopRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class MetadataError(EvidenceError):
    def __init__(self, endpoint, failure, diagnostic=None):
        super().__init__(failure)
        self.evidence = {"endpoint": endpoint, "kind": failure}
        if diagnostic is not None:
            self.evidence.update(diagnostic)


def metadata_json(endpoint, relative, *, proof_token=None):
    routes = {**PROOF_ROUTES, "candidate_commit": CANDIDATE_COMMIT_ROUTE}
    need(endpoint in routes and relative == routes[endpoint], "nonallowed_api_path")
    if endpoint in PROOF_ROUTES:
        if not isinstance(proof_token, str) or not PROOF_TOKEN.fullmatch(proof_token):
            raise MetadataError(endpoint, "missing_or_invalid_proof_credential")
    else:
        need(proof_token is None, "credential_outside_cancel_proof")
    coord = API_ROOT + relative
    request = urllib.request.Request(coord, headers={"User-Agent": "myapps-pair-admission-proof",
                                     "Accept": "application/vnd.github+json",
                                     "X-GitHub-Api-Version": "2022-11-28"}, method="GET")
    if proof_token is not None:
        request.add_unredirected_header("Authorization", "Bearer " + proof_token)
    # Only the two exact proof coordinates can receive a credential. No
    # redirects or response-derived URLs, including when those endpoints fail.
    opener = urllib.request.build_opener(StopRedirect())
    try:
        with opener.open(request, timeout=16) as resp:
            if resp.status != 200 or resp.geturl() != coord:
                raise MetadataError(endpoint, "noncanonical_api_response")
            data = resp.read(196_609)
    except urllib.error.HTTPError as err:
        with err:
            status = err.code
            headers = err.headers or {}
            remaining = headers.get("X-RateLimit-Remaining", "")
            remaining_zero = int(remaining) == 0 if isinstance(remaining, str) and re.fullmatch(r"[0-9]{1,9}", remaining) else None
            diagnostic = {"status": status if type(status) is int and 100 <= status <= 599 else None,
                          "remainingZero": remaining_zero,
                          "retryAfterPresent": "Retry-After" in headers}
        raise MetadataError(endpoint, "http", diagnostic) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        raise MetadataError(endpoint, "transport") from None
    if not 0 < len(data) <= 196_608:
        raise MetadataError(endpoint, "invalid_proof_metadata_size")
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError):
        raise MetadataError(endpoint, "invalid_proof_metadata") from None
    if not isinstance(doc, dict):
        raise MetadataError(endpoint, "invalid_proof_metadata")
    return doc


def id_ok(value):
    return type(value) is POS_ID[0] and POS_ID[1].fullmatch(str(value)) is not None


def hex_ok(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def validated_cancel_pin(lock):
    need(isinstance(lock, dict) and set(lock) == {"schema", "approval"} and lock["schema"] == ADMISSION_SCHEMA,
         "wrong_admission_lock_schema")
    data = lock["approval"]
    needed = {"scope", "cancelRunId", "cancelAttempt", "cancelHeadSha", "cancelBranch", "cancelWorkflowPath",
              "cancelArtifactId", "cancelArtifactName", "cancelArtifactDigest", "candidateEngineBlob",
              "candidateRuntimeTreeSha256", *AUTHORIZATION_CONDITIONS}
    need(isinstance(data, dict) and set(data) == needed, "cancel_proof_not_yet_approved")
    need(data["scope"] == "one-owned-native-desktop-130ms-pair-after-cancel" and
         all(data[key] is True for key in AUTHORIZATION_CONDITIONS), "cancel_root_review_not_verified")
    need(data["candidateEngineBlob"] == CLEAN_ENGINE and data["candidateRuntimeTreeSha256"] == RUNTIME_TREE,
         "cancel_proof_is_for_other_candidate")
    need(id_ok(data["cancelRunId"]) and id_ok(data["cancelArtifactId"])
         and type(data["cancelAttempt"]) is int and data["cancelAttempt"] == 1
         and hex_ok(SHA1, data["cancelHeadSha"]) and hex_ok(SHA256, data["cancelArtifactDigest"]),
         "invalid_cancel_proof_pin")
    need(data["cancelBranch"] == CANCEL_BRANCH and data["cancelWorkflowPath"] == CANCEL_WORKFLOW
         and data["cancelArtifactName"] == f"owned-windows-matched-cancel-{data['cancelRunId']}",
         "wrong_cancel_workflow_or_artifact_scope")
    need(data["cancelRunId"] not in (47487278954, 47490662394), "shipping_smoke_or_control_is_not_matched_proof")
    need((data["cancelRunId"], data["cancelHeadSha"], data["cancelArtifactId"],
          data["cancelArtifactDigest"]) == CANCEL_EVIDENCE, "wrong_reviewed_cancel_receipt")
    return data


def pinned_cancel_summary(data):
    return {"runId": data["cancelRunId"], "attempt": data["cancelAttempt"], "headSha": data["cancelHeadSha"],
            "artifactId": data["cancelArtifactId"], "artifactArchiveSha256": data["cancelArtifactDigest"],
            "candidateEngineGitBlob": CLEAN_ENGINE, "candidateRuntimeTreeSha256": RUNTIME_TREE}


def cancel_proof(data, *, api):
    """Read exact cancel metadata only after root-attested successful private review."""
    run = api("cancel_run", f"/actions/runs/{data['cancelRunId']}")
    need(run.get("id") == data["cancelRunId"] and run.get("run_attempt") == data["cancelAttempt"]
         and run.get("status") == "completed" and run.get("conclusion") == "success"
         and run.get("head_sha") == data["cancelHeadSha"] and run.get("head_branch") == data["cancelBranch"]
         and run.get("path") == data["cancelWorkflowPath"]
         and run.get("repository", {}).get("full_name") == REPO
         and run.get("head_repository", {}).get("full_name") == REPO,
         "official_cancel_run_metadata_differs")
    artifact = api("cancel_artifact", f"/actions/artifacts/{data['cancelArtifactId']}")
    owner = artifact.get("workflow_run") or {}
    need(artifact.get("id") == data["cancelArtifactId"] and artifact.get("name") == data["cancelArtifactName"]
         and artifact.get("digest") == "sha256:" + data["cancelArtifactDigest"]
         and artifact.get("expired") is False and type(artifact.get("size_in_bytes")) is int
         and 0 < artifact["size_in_bytes"] <= 196_608
         and owner.get("id") == data["cancelRunId"] and owner.get("head_sha") == data["cancelHeadSha"]
         and owner.get("head_branch") == data["cancelBranch"]
         and owner.get("repository_id") == run["repository"]["id"]
         and owner.get("head_repository_id") == run["head_repository"]["id"],
         "official_cancel_artifact_metadata_differs")
    # Metadata agreement does not examine contents; root verifies the underlying
    # artifact by complete SHA and checks the actual native evidence before pinning.
    return pinned_cancel_summary(data)


def exact_admission_pin():
    path = DIR / "admission-lock.json"
    need(r2.regular(path), "invalid_input_json")
    with path.open("rb") as body:
        raw = body.read(35_001)
    need(0 < len(raw) <= 35_000 and hashlib.sha256(raw).hexdigest() == ADMISSION_LOCK_SHA256,
         "admission_lock_digest_changed")
    return validated_cancel_pin(json.loads(raw))


def same_job_receipt_path(path, alloc):
    runner_temp = os.environ.get("RUNNER_TEMP", "")
    need(os.environ.get("GITHUB_JOB") == PROOF_JOB and Path(runner_temp).is_absolute(),
         "invalid_cancel_proof_job_scope")
    root = r2.trusted_dir(Path(runner_temp))
    expected = root / f"myapps-owned-desktop-0ms-telemetry-proof-{alloc['runId']}-{alloc['attempt']}.json"
    need(path.absolute() == expected, "noncanonical_cancel_proof_receipt_path")
    return expected


def receipt_bytes(alloc, verified_proof):
    return (json.dumps({"schema": PROOF_SCHEMA, "job": PROOF_JOB, "allocation": alloc,
                        "admissionLockSha256": ADMISSION_LOCK_SHA256, "cancelProof": verified_proof,
                        "directPositiveAdmissionParent": POSITIVE_ADMISSION,
                        "knownCompletedQualifier": QUALIFIER_PARENT, "diagnosticPlan": PLAN_ID},
                       sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def retain_cancel_receipt(path, alloc, data, token, *, api=metadata_json):
    # Only the proof process owns the credential and it does not spawn children.
    need(not os.path.lexists(path), "cancel_proof_receipt_already_exists")
    proof = cancel_proof(data, api=lambda endpoint, relative: api(endpoint, relative, proof_token=token))
    with path.open("xb") as body:
        body.write(receipt_bytes(alloc, proof))


def consume_cancel_receipt(path, alloc, data):
    need(r2.regular(path), "cancel_proof_receipt_missing_or_nonregular")
    proof = pinned_cancel_summary(data)
    expected = receipt_bytes(alloc, proof)
    with path.open("rb") as body:
        need(body.read(len(expected) + 1) == expected, "cancel_proof_receipt_content_differs")
    path.unlink()
    return proof


def candidate_source(work):
    commit = metadata_json("candidate_commit", CANDIDATE_COMMIT_ROUTE)
    need(commit.get("sha") == CANDIDATE_GIT and commit.get("tree", {}).get("sha") == CANDIDATE_TREE,
         "firstparty_candidate_commit_or_tree_mismatch")
    root = work / "candidate-src"
    root.mkdir()
    def get(item):
        name, expected_blob = item
        url = f"https://raw.githubusercontent.com/P-JSL/myapps/{CANDIDATE_GIT}/{name}"
        opener = urllib.request.build_opener(StopRedirect())
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "myapps-owned-pair-pinned-source",
                                                              "Accept-Encoding": "identity"}), timeout=24) as resp:
            need(resp.status == 200 and resp.geturl() == url, "noncanonical_source_response")
            data = resp.read(120_001)
        need(0 < len(data) <= 120_000
             and hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == expected_blob,
             "pinned_candidate_source_data_differs")
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("xb") as out:
            out.write(data)
    # Only the twelve executable/build closure files; no Git object store, repo
    # archives, product data, user URLs, test videos or checkout scripts.
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(get, CANDIDATE_SOURCE_BLOBS.items()))
    return root


def verify_stock_source_and_apply_exact_cleanup(root):
    root = r2.trusted_dir(root)
    paths = {file.relative_to(root).as_posix() for file in root.rglob("*") if file.is_file()}
    need(paths == set(CANDIDATE_SOURCE_BLOBS)
         and all(r2.git_blob(root / p) == git for p, git in CANDIDATE_SOURCE_BLOBS.items()),
         "candidate_source_blob_difference")
    engine = root / "desktop" / "engine.py"
    data = engine.read_bytes()
    need(data.count(CLEAN_OLD) == 1, "not_exact_one_line_cleanup_target")
    fixed = data.replace(CLEAN_OLD, CLEAN_NEW)
    need(hashlib.sha1(f"blob {len(fixed)}\0".encode() + fixed).hexdigest() == CLEAN_ENGINE,
         "cleanup_code_blob_not_exact")
    engine.write_bytes(fixed)
    need(r2.git_blob(engine) == CLEAN_ENGINE, "cleanup_write_not_exact")


def acquire_locked_builder_data(source, stage):
    script = source / "scripts" / "build-desktop.py"
    lock_path = source / "desktop" / "dependencies-lock.json"
    need(r2.git_blob(script) == BUILDER_BLOB and r2.git_blob(lock_path) == LOCK_BLOB, "builder_or_lock_changed")
    spec = importlib.util.spec_from_file_location("independent_pinned_desktop_builder", script)
    trusted = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trusted)
    lock = trusted.load_lock(lock_path)
    archive_inputs = lock["inputs"]
    notices = lock["notices"]
    need(len(archive_inputs) == 11 and len(notices) == 3, "unexpected_locked_dependency_count")
    cache = stage / "runtime-cache"
    cache.mkdir()
    def acquire(task):
        p = trusted.acquire(task, cache, offline=False)
        trusted.verify_input(p, task)
        need(r2.regular(p), "nonregular_locked_runtime_input")
        return task["size"]
    with ThreadPoolExecutor(max_workers=4) as workers:
        verified = list(workers.map(acquire, [*archive_inputs, *notices]))
    need(len(verified) == 14 and len(list(cache.iterdir())) == 14, "incomplete_locked_cache")
    return script, cache, sum(verified)


def zip_member_attestation(archive, expected_manifest, expected_tree):
    # The archive may be assembled with a different zlib on Windows. Pin every
    # installed member and exact manifest, not the Linux compressed byte stream.
    need(r2.regular(archive) and 0 < archive.stat().st_size <= 450_000_000, "invalid_portable_bundle_size")
    total = 0
    member_sha = {}
    manifest = None
    folded = set()
    with zipfile.ZipFile(archive) as zipped:
        need(len(zipped.infolist()) == 3_320, "wrong_portable_bundle_member_count")
        for m in zipped.infolist():
            p = inputs.relative_name(m.filename, "MyVideoApp").as_posix()
            key = p.casefold()
            total += m.file_size
            need(key != "." and key not in folded and not m.is_dir()
                 and m.file_size <= 300 * r2.BLOCK and total <= 1_400_000_000, "unsafe_portable_bundle_shape")
            folded.add(key)
            with zipped.open(m) as body:
                value = hashlib.file_digest(body, "sha256").hexdigest()
            if p == "APPMANIFEST.json":
                need(value == expected_manifest and m.file_size <= 1_800_000, "wrong_appmanifest_bytes")
                manifest = json.loads(zipped.read(m))
            else:
                member_sha[p] = value
    need(isinstance(manifest, dict), "outside_pinned_appmanifest")
    need({k.removeprefix("MyVideoApp/"): v for k, v in manifest["files"].items()} == member_sha
         and hashlib.sha256(json.dumps(member_sha, sort_keys=True).encode()).hexdigest() == expected_tree,
         "portable_bundle_members_not_equal_to_independent_reference")
    return {"packagedFiles": len(member_sha) + 1, "uncompressedBytes": total,
            "appManifestSha256": expected_manifest, "packageTreeSha256": expected_tree,
            "actualArchiveSha256": r2.sha_file(archive), "actualArchiveBytes": archive.stat().st_size}


def allocation():
    need(sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64"), "native_win64_required")
    env = os.environ
    need(env.get("GITHUB_ACTIONS") == "true" and env.get("GITHUB_REPOSITORY") == REPO
         and env.get("GITHUB_REF") == "refs/heads/" + BRANCH and env.get("GITHUB_EVENT_NAME") == "push"
         and env.get("GITHUB_RUN_ATTEMPT") == "1" and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
         and env.get("RUNNER_OS") == "Windows" and env.get("RUNNER_ARCH") == "X64", "unapproved_native_allocation")
    need(re.fullmatch(r"[1-9][0-9]{0,15}", env.get("GITHUB_RUN_ID", "")) and hex_ok(SHA1, env.get("GITHUB_SHA")),
         "missing_actions_identity")
    need(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?", platform.version()) and
         os.cpu_count() == 4, "not_fixed_four_cpu_windows_stratum")
    # Non-identifying hardware scope for candidate-stage interpretation; not proof of CPU equivalence across jobs.
    family = env.get("PROCESSOR_IDENTIFIER", "")
    cpu = family if re.fullmatch(r"[A-Za-z0-9 ,_-]{1,104}", family) else None
    image = env.get("ImageVersion", "")
    return {"runId": int(env["GITHUB_RUN_ID"]), "attempt": 1, "headSha": env["GITHUB_SHA"],
            "windowsBuild": platform.version(), "logicalCpus": os.cpu_count(), "cpuIdentifier": cpu,
            "imageVersion": image if re.fullmatch(r"[0-9.]{1,48}", image) else None,
            "bothArmsSameAllocation": True, "planId": PLAN_ID}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prove-cancel-only", action="store_true")
    mode.add_argument("--private-root", type=Path)
    p.add_argument("--proof-receipt", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    a = p.parse_args()
    token = os.environ.pop(PROOF_TOKEN_ENV, None)
    need(sys.platform == "win32", "native_win64_required")
    report = a.report.absolute()
    r2.trusted_dir(report.parent)
    temp = report.with_name(report.name + ".next")
    need(not os.path.lexists(report) and not os.path.lexists(temp), "report_path_already_exists")
    summary = {"schema": SCHEMA, "status": "blocked", "launchClass": "owned-native-desktop-0ms-telemetry",
               "nativeDesktopOnly": True, "noUserMedia": True, "sourceProtectionDisabled": False,
               "performanceQualified": False, "productReleaseQualified": False,
               "directPositiveAdmissionParent": POSITIVE_ADMISSION, "knownCompletedQualifier": QUALIFIER_PARENT,
               "planId": PLAN_ID}
    def checkpoint(phase, *, delay=None, pair=None, arm=None, validated=None):
        summary["phase"] = phase
        if validated is not None:
            need(type(validated) is int and 0 <= validated <= 2, "wrong_progress_count")
            summary["validatedArms"] = validated
        if arm is not None:
            need(type(delay) is int and delay == 0 and type(pair) is int and pair == 1
                 and arm in ("A", "B"), "wrong_progress_arm")
            summary["currentArm"] = {"delayMs": delay, "pair": pair, "arm": arm}
        raw = (json.dumps(summary, indent=2, ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
        need(0 < len(raw) <= MAX_REPORT_BYTES, "oversize_telemetry_report")
        with temp.open("xb") as out:
            out.write(raw)
        os.replace(temp, report)
    try:
        summary["phase"] = "verify_native_scope_and_record_hardware"
        if not a.prove_cancel_only:
            checkpoint(summary["phase"])
        summary["allocation"] = allocation()
        summary["phase"] = "verify_exact_admission_lock_and_receipt_scope"
        pin = exact_admission_pin()
        receipt = same_job_receipt_path(a.proof_receipt, summary["allocation"])
        if a.prove_cancel_only:
            summary["phase"] = "fetch_exact_cancel_proof_metadata"
            retain_cancel_receipt(receipt, summary["allocation"], pin, token)
            return 0
        need(token is None, "unexpected_credential_in_native_pair_step")
        checkpoint("consume_same_job_cancel_proof_receipt")
        summary["cancelProof"] = consume_cancel_receipt(receipt, summary["allocation"], pin)
        checkpoint("fresh_runner_storage")
        root = r2.trusted_dir(a.private_root)
        need(not list(root.iterdir()) and report.parent != root and not report.is_relative_to(root),
             "unowned_or_reused_runner_temp")
        summary["freeBytesInitial"] = r2.gate_disk(root, 16 * r2.GIB)
        staged = root / "inputs"
        work = root / "work"
        staged.mkdir()
        work.mkdir()
        checkpoint("stage_exact_official_desktop_and_owned_encoder")
        stable = inputs.fetch_file(staged, *inputs.INPUTS[0])
        summary["stableArchive"] = zip_member_attestation(stable, STABLE_MANIFEST, STABLE_PACKAGE_TREE)
        seed = inputs.fetch_file(staged, *inputs.INPUTS[3])
        inputs.extract_seed_tool(seed, staged / "owned-seed-tool")
        seed.unlink()
        checkpoint("reconstruct_exact_firstparty_a904_source_with_cleanup")
        source = candidate_source(root)
        verify_stock_source_and_apply_exact_cleanup(source)
        checkpoint("acquire_exact_official_locked_runtime_archives_as_data")
        builder, cache, dependency_bytes = acquire_locked_builder_data(source, root)
        summary["totalVerifiedBuildInputBytes"] = dependency_bytes
        checkpoint("offline_candidate_build")
        archive = root / "desktop-B.zip"
        r2.bounded_cmd([sys.executable, "-I", "-B", builder, "--cache", cache, "--output", archive, "--offline"], 360)
        checkpoint("attest_candidate_exact_member_tree")
        candidate = zip_member_attestation(archive, CANDIDATE_MANIFEST, CANDIDATE_PACKAGE_TREE)
        summary["candidateArchive"] = {**candidate, "sourceCommit": CANDIDATE_GIT, "sourceTree": CANDIDATE_TREE,
                                       "engineBlob": CLEAN_ENGINE, "lockedRuntimeTreeSha256": RUNTIME_TREE}
        from paired_desktop_0ms_telemetry import run
        checkpoint("execute_one_predeclared_zero_delay_telemetry_pair")
        completed = run(staged, work, archive, candidate["actualArchiveSha256"],
                        stable_tree=STABLE_PACKAGE_TREE, candidate_tree=CANDIDATE_PACKAGE_TREE,
                        mark=checkpoint)
        summary["diagnostic"] = completed
        del summary["currentArm"]
        summary["status"] = ("complete_owned_desktop_timing_diagnostic"
                             if completed["timingAttributionAvailable"]
                             else "complete_timing_attribution_unavailable")
        # Missing observer fields do not alter wire/media checks, and are never a qualification.
        checkpoint("done")
        return 0
    except Exception as err:
        summary["failureClass"] = type(err).__name__
        # Only our short internal symbols are included; no vendor stderr/URL.
        if isinstance(err, EvidenceError) and re.fullmatch(r"[a-z][a-z0-9_]{3,100}", str(err)):
            summary["failureCode"] = str(err)
        if isinstance(err, MetadataError):
            summary["failureTransport"] = err.evidence
        print(f"Owned native desktop timing diagnostic blocked in {summary['phase']} ({summary['failureClass']}).",
              file=sys.stderr, flush=True)
        checkpoint(summary["phase"])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
