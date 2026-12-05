"""Exact Windows A/B bundle input policy. Nothing is fetched or installed here."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

DIR = Path(__file__).absolute().parent
FROZEN = DIR.parent
from paired_protocol import need

STABLE_GIT = "648e5e43430c545c90a4602f3f4acff8bbc36ae8"
CANDIDATE_GIT = "a904219a89ec9a47769f01d957173fde9d6e08d8"
CANDIDATE_STOCK = "a904219-stock"
CANDIDATE_CLEAN = "a904219-cleanup-only"
LOCK_BLOB = "7968e98374cc5b23ca7913d9dfc4ecbdb7207f63"
BUILDER_BLOB = "c608df10b65d2af209c22d52401a9a7d8db1c8f9"
LAUNCHER_SHA = "5e2109ad9deb62e87065bc48c08871fe0bf0ca7a6b8db2b2ad07f51a20f6093c"
RUNTIME_TREE = "595887766ce89636204e52eab7b4439f6d152e3b67e5b5db24da7e846ee2687c"
RUNTIME_INPUTS = "5f24ab49e2abe420c0f88a891f81a26110380bf011862826703826134e886965"
FFMPEG = "84487c9a4cce09bf212bee557463dd9b6d03746f282f49c34998c06fe84b1ac1"
FFPROBE = "a463dbb10fd58d7278d7972a7d6dc98e5b2409decb9c31fcbd47b10048264c38"
CHANGED = {
    "desktop/engine.py": ("b58be1507fc2d7cecb894c0fefd61846934300bb", "ac754226a1c46b168a05b88ca738cafaa97be398"),
    "desktop/main.py": ("bba246032121e43e90622162fcbdb19f10af2854", "c0c793185393ec2a6790efd010bc5cfba9776b84"),
    "desktop/concurrency.py": ("312d6ac9cabab3933548623abf99a90146c6abc9", "398b1c254c12bdc72adb5384e26b1ef706c9adbe"),
    "desktop/storage.py": ("b8e79f100d02a660319c0b7efcb6d9183778ec6b", "3e56a0dcf9f35c5e738385c284e05fffbab6ddb7"),
    "desktop/README.ko.md": ("a7a8ebfc337f859c787b50c6c329a39b80ff71a0", "85f52d2200c834c3da8f619fe5262377ec8c23ee"),
    "README.ko.md": ("a7a8ebfc337f859c787b50c6c329a39b80ff71a0", "85f52d2200c834c3da8f619fe5262377ec8c23ee"),
}
CLEAN_ENGINE = "60c645a96d354700f34e4aaf0893ce803bc3c9ed"
FROZEN_BLOBS = {
    "bench_owned_hls.py": "0e4f74a4e7758f07a8fea13e82f05bc6f80150b5",
    "extension-driver.mjs": "f85e89de99e806c2cbd6bd1dba8c46d6b2e3c41e",
    "owned-seed.mjs": "ffb70a1f45ea74621ec7c3d7a159c12b2deb4f77",
    "pilot.py": "036ca730ed8f325109a4d89bb79f5d8050684951",
    "stage_public_inputs.py": "0deae4433696143f8ae54f85ea86520adb3c0609",
}
ALSO_PINNED_PRODUCT = {"desktop/dependencies-lock.json": LOCK_BLOB,
                       "desktop/missav.py": "01cf46bb0176e3c8999c68ba02c2b0e890061b91",
                       "desktop/activity.py": "0f4686b34886ab538a19ff012ef6c4208fbe91ef"}


def verify_frozen_siblings():
    for directory in (FROZEN, *FROZEN.parents):
        attr = directory.lstat()
        need(stat.S_ISDIR(attr.st_mode) and not getattr(attr, "st_file_attributes", 0) & 0x400,
             "frozen_helper_reparse_directory")
    for name, expected in FROZEN_BLOBS.items():
        path = FROZEN / name
        attr = path.lstat()
        need(stat.S_ISREG(attr.st_mode) and not getattr(attr, "st_file_attributes", 0) & 0x400
             and 0 < attr.st_size <= 120_000, "frozen_helper_nonregular_file")
        data = path.read_bytes()
        need(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == expected,
             "frozen_harness_mismatch")


verify_frozen_siblings()
sys.path.insert(0, str(FROZEN))
import bench_owned_hls as r2
import pilot
import stage_public_inputs as inputs
STABLE_DESKTOP_SHA = inputs.INPUTS[0][2]


def unique_json(path, max_bytes):
    def checked_dict(rows):
        result = dict(rows)
        need(len(result) == len(rows), "duplicate_json_keys")
        return result
    need(r2.regular(path) and 0 < path.stat().st_size <= max_bytes, "invalid_input_json")
    return json.loads(path.read_bytes(), object_pairs_hook=checked_dict)


def inspect_desktop(root, arm, variant=None):
    need(arm in ("A", "B"), "invalid_reference_arm")
    need((variant is None if arm == "A" else variant in (CANDIDATE_STOCK, CANDIDATE_CLEAN)),
         "invalid_candidate_variant")
    root = r2.trusted_dir(root)
    p = r2.trusted_dir(root / "runtime" / "python") / "python.exe"
    manifest = unique_json(root / "APPMANIFEST.json", 1_800_000)
    need(manifest.get("platform") == "win32-x64" and manifest.get("version") == "1.20.6",
         "desktop_package_target_mismatch")
    listed = manifest["files"]
    need(isinstance(listed, dict), "invalid_package_manifest")
    expected = {key.removeprefix("MyVideoApp/"): value for key, value in listed.items()}
    need(len(expected) == len(listed) and len({x.casefold() for x in expected}) == len(expected),
         "package_manifest_alias")
    expected_blobs = {k: v[arm == "B"] for k, v in CHANGED.items()}
    expected_blobs.update(ALSO_PINNED_PRODUCT)
    if variant == CANDIDATE_CLEAN:
        expected_blobs["desktop/engine.py"] = CLEAN_ENGINE
    observed, runtime = {}, {}
    for parent, dirs, filenames in os.walk(root, followlinks=False):
        for name in dirs:
            path = Path(parent) / name
            st = path.lstat()
            need(stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
                 "desktop_reparse_directory")
        for name in filenames:
            actual = Path(parent) / name
            key = actual.relative_to(root).as_posix()
            need(r2.regular(actual), "desktop_nonregular_packaged_file")
            if key == "APPMANIFEST.json":
                continue
            need(key in expected and key not in observed, "desktop_unlisted_or_duplicate_file")
            digest = r2.sha_file(actual)
            need(expected[key] == digest, "desktop_file_hash_mismatch")
            observed[key] = digest
            if key.startswith("runtime/"):
                runtime[key.casefold()] = digest
            if key in expected_blobs:
                need(r2.git_blob(actual) == expected_blobs.pop(key), "desktop_source_blob_mismatch")
    need(set(observed) == set(expected) and not expected_blobs, "desktop_incomplete")
    need(observed.get("My Video App.exe") == LAUNCHER_SHA and r2.regular(p), "desktop_launcher_mismatch")
    need(len(runtime) == 3_240 and hashlib.sha256(json.dumps(runtime, sort_keys=True).encode()).hexdigest() == RUNTIME_TREE,
         "desktop_runtime_tree_mismatch")
    need(isinstance(manifest["inputs"], list)
         and hashlib.sha256(json.dumps(manifest["inputs"], sort_keys=True).encode()).hexdigest() == RUNTIME_INPUTS,
         "desktop_runtime_input_mismatch")
    need(observed.get("runtime/ffmpeg/ffmpeg.exe") == FFMPEG
         and observed.get("runtime/ffmpeg/ffprobe.exe") == FFPROBE, "desktop_verifier_binary_mismatch")
    return root, p, observed, {
        "sourceCommit": STABLE_GIT if arm == "A" else CANDIDATE_GIT,
        "candidateVariant": variant,
        "packageTreeSha256": hashlib.sha256(json.dumps(observed, sort_keys=True).encode()).hexdigest(),
        "appManifestSha256": r2.sha_file(root / "APPMANIFEST.json"),
        "runtimeTreeSha256": RUNTIME_TREE, "runtimeInputsSha256": RUNTIME_INPUTS,
        "runtimeCount": len(runtime),
    }


def exact_member_delta(base, candidate):
    need(set(base) == set(candidate), "candidate_package_member_set_differs")
    delta = {p for p in base if base[p] != candidate[p]}
    need(delta == set(CHANGED), "candidate_changed_members_not_exact")
    return sorted(delta)


def extract_desktop_pair(stable_archive, candidate_archive, candidate_sha, variant, package_parent):
    need(r2.regular(stable_archive) and r2.sha_file(stable_archive) == STABLE_DESKTOP_SHA,
         "official_stable_archive_sha_mismatch")
    if candidate_archive is not None:
        need(type(candidate_sha) is str and len(candidate_sha) == 64 and r2.regular(candidate_archive)
             and r2.sha_file(candidate_archive) == candidate_sha != STABLE_DESKTOP_SHA,
             "independent_candidate_archive_sha_mismatch")
    inputs.extract_zip(stable_archive, package_parent / "desktop-A", "MyVideoApp", 1_400_000_000, 7_000)
    stable = inspect_desktop(package_parent / "desktop-A", "A")
    if candidate_archive is None:
        return stable, None
    inputs.extract_zip(candidate_archive, package_parent / "desktop-B", "MyVideoApp", 1_400_000_000, 7_000)
    candidate = inspect_desktop(package_parent / "desktop-B", "B", variant)
    candidate[3]["exactPackageDelta"] = exact_member_delta(stable[2], candidate[2])
    candidate[3]["expectedArchiveSha256"] = candidate_sha
    return stable, candidate
