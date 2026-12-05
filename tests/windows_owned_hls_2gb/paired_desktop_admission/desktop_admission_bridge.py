#!/usr/bin/env python3
"""One closed, separately admitted Windows desktop HLS pair; no distribution."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paired_provenance import (
    BUILDER_BLOB, CANDIDATE_CLEAN, CANDIDATE_GIT, CHANGED, CLEAN_ENGINE, DIR,
    LOCK_BLOB, RUNTIME_TREE, inputs, r2, unique_json,
)
from paired_protocol import EvidenceError, SOURCE, need, pair_order, summarize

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
BRANCH = "codex/windows-owned-hls-paired-desktop-admission"
SCHEMA = "myapps-owned-windows-desktop-pair-admission-v1"
CANCEL_BRANCH = "codex/windows-owned-hls-matched-cancel-diagnostic"
CANCEL_WORKFLOW = ".github/workflows/verify-windows-owned-hls-matched-cancel.yml"
# Exact root-reviewed positive native receipt; not a branch-family allowlist.
CANCEL_EVIDENCE = (
    47495906657, "6c74cb36800927ddee4a3e7f922b70ac2ab6e88b", 15922777737,
    "3f14462052a15da3f41111e3b7cdb19a480c9ada02140a37cfb7f7c275e35aa0",
)
API_ROOT = "https://api.github.com/repos/P-JSL/myapps"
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


def api_public_json(relative):
    # Only exact metadata of the pinned commit/declared cancel evidence; URLs in responses are never opened.
    need(relative == "/git/commits/" + CANDIDATE_GIT
         or re.fullmatch(r"/actions/(?:runs|artifacts)/[1-9][0-9]{0,15}", relative), "nonallowed_api_path")
    coord = API_ROOT + relative
    headers = {"User-Agent": "myapps-pair-admission-public-proof", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    # Do not send auth/cookies or follow redirects; exact older evidence is read-only.
    opener = urllib.request.build_opener(StopRedirect())
    with opener.open(urllib.request.Request(coord, headers=headers), timeout=16) as resp:
        need(resp.status == 200 and resp.geturl() == coord, "noncanonical_api_response")
        data = resp.read(196_609)
        need(0 < len(data) <= 196_608, "invalid_proof_metadata_size")
        doc = json.loads(data)
    need(isinstance(doc, dict), "invalid_proof_metadata")
    return doc


def id_ok(value):
    return type(value) is POS_ID[0] and POS_ID[1].fullmatch(str(value)) is not None


def hex_ok(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def cancel_proof(lock, api=api_public_json):
    """Read exact cancel metadata only after root-attested successful private review."""
    need(isinstance(lock, dict) and set(lock) == {"schema", "approval"} and lock["schema"] == SCHEMA,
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
    run = api(f"/actions/runs/{data['cancelRunId']}")
    need(run.get("id") == data["cancelRunId"] and run.get("run_attempt") == data["cancelAttempt"]
         and run.get("status") == "completed" and run.get("conclusion") == "success"
         and run.get("head_sha") == data["cancelHeadSha"] and run.get("head_branch") == data["cancelBranch"]
         and run.get("path") == data["cancelWorkflowPath"]
         and run.get("repository", {}).get("full_name") == REPO
         and run.get("head_repository", {}).get("full_name") == REPO,
         "official_cancel_run_metadata_differs")
    artifact = api(f"/actions/artifacts/{data['cancelArtifactId']}")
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
    return {"runId": data["cancelRunId"], "attempt": data["cancelAttempt"], "headSha": data["cancelHeadSha"],
            "artifactId": artifact["id"], "artifactArchiveSha256": data["cancelArtifactDigest"],
            "candidateEngineGitBlob": CLEAN_ENGINE, "candidateRuntimeTreeSha256": RUNTIME_TREE}


def candidate_source(work):
    commit = api_public_json("/git/commits/" + CANDIDATE_GIT)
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
         and env.get("GITHUB_RUN_ATTEMPT") == "1", "unapproved_native_allocation")
    need(re.fullmatch(r"[1-9][0-9]{0,15}", env.get("GITHUB_RUN_ID", "")) and hex_ok(SHA1, env.get("GITHUB_SHA")),
         "missing_actions_identity")
    need(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?", platform.version()) and
         1 <= (os.cpu_count() or 0) <= 64, "unrecordable_cpu_or_windows_stratum")
    # Non-identifying hardware scope for candidate-stage interpretation; not proof of CPU equivalence across jobs.
    family = env.get("PROCESSOR_IDENTIFIER", "")
    cpu = family if re.fullmatch(r"[A-Za-z0-9 ,_-]{1,104}", family) else None
    image = env.get("ImageVersion", "")
    return {"runId": int(env["GITHUB_RUN_ID"]), "attempt": 1, "headSha": env["GITHUB_SHA"],
            "windowsBuild": platform.version(), "logicalCpus": os.cpu_count(), "cpuIdentifier": cpu,
            "imageVersion": image if re.fullmatch(r"[0-9.]{1,48}", image) else None,
            "adjacentPairSameAllocation": True, "singleOwnedPair": True}


def typed_benchmark_evidence(path):
    data = unique_json(path, 115_000)
    need(data.get("schema") == "myapps-windows-owned-hls-paired-v1" and data.get("client") == "desktop"
         and data.get("profileDelayMs") == 130 and data.get("mode") == "admission"
         and data.get("order") == pair_order("desktop", 130, "admission")
         and data.get("syntheticLoopbackOnly") is True, "unexpected_pair_evidence_shape")
    if data.get("status") == "verified_cell":
        measured = summarize(data["rows"], client="desktop", delay=130, mode="admission")
        need(data.get("comparison") == measured and data.get("allArmNoncesDistinct") is True
             and all(data["source"].get(k) == v for k, v in SOURCE.items())
             and data["stableDesktop"]["packageTreeSha256"] == STABLE_PACKAGE_TREE
             and data["candidateDesktop"]["packageTreeSha256"] == CANDIDATE_PACKAGE_TREE
             and data["candidateDesktop"]["candidateVariant"] == CANDIDATE_CLEAN,
             "verified_cell_claim_not_reconciled")
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--private-root", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    a = p.parse_args()
    need(sys.platform == "win32", "native_win64_required")
    report = a.report.absolute()
    r2.trusted_dir(report.parent)
    temp = report.with_name(report.name + ".next")
    need(not report.exists() and not temp.exists(), "report_path_already_exists")
    summary = {"schema": SCHEMA, "status": "blocked", "launchClass": "paired-desktop-owned-130ms-admission",
               "nativeDesktopOnly": True, "noUserMedia": True, "sourceProtectionDisabled": False,
               "performanceQualified": False, "productReleaseQualified": False}
    def checkpoint(phase):
        summary["phase"] = phase
        r2.write_json(temp, summary)
        os.replace(temp, report)
    try:
        checkpoint("verify_native_scope_and_record_hardware")
        summary["allocation"] = allocation()
        checkpoint("await_independent_candidate_cancel_proof")
        summary["cancelProof"] = cancel_proof(unique_json(DIR / "admission-lock.json", 35_000))
        checkpoint("fresh_runner_storage")
        root = r2.trusted_dir(a.private_root)
        need(not list(root.iterdir()) and report.parent != root and not report.is_relative_to(root),
             "unowned_or_reused_runner_temp")
        summary["freeBytesInitial"] = r2.gate_disk(root, 12 * r2.GIB)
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
        checkpoint("one_adjacent_native_desktop_admission_pair")
        own_evidence = root / "paired-private.json"
        result = subprocess.run([sys.executable, "-I", "-B", DIR / "paired_speed.py", "--inputs", staged,
                                 "--workspace", work, "--report", own_evidence, "--client", "desktop",
                                 "--delay-ms", "130", "--mode", "admission", "--candidate-variant", CANDIDATE_CLEAN,
                                 "--candidate-archive", archive,
                                 "--candidate-archive-sha256", candidate["actualArchiveSha256"]],
                                capture_output=True, timeout=2_880)
        if own_evidence.is_file():
            summary["pair"] = typed_benchmark_evidence(own_evidence)
        need(result.returncode == 0 and summary.get("pair", {}).get("status") == "verified_cell",
             "native_pair_blocked")
        summary["status"] = "admitted_diagnostic_pair"
        checkpoint("done")
        return 0
    except Exception as err:
        summary["failureClass"] = type(err).__name__
        # Only our short internal symbols are included; no vendor stderr/URL.
        if isinstance(err, EvidenceError) and re.fullmatch(r"[a-z][a-z0-9_]{3,100}", str(err)):
            summary["failureCode"] = str(err)
        print(f"Owned native desktop pair blocked in {summary['phase']} ({summary['failureClass']}).",
              file=sys.stderr, flush=True)
        checkpoint(summary["phase"])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
