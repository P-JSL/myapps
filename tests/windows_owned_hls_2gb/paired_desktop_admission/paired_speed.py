#!/usr/bin/env python3
"""One native Windows allocation for one product × delay; paired real UI saves."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paired_provenance import (
    CANDIDATE_CLEAN, CANDIDATE_STOCK, DIR, FROZEN, extract_desktop_pair, inputs,
    pilot, r2, unique_json, verify_frozen_siblings,
)
from paired_protocol import AV, MIN_BYTES, SOURCE, finite_seconds, need, pair_order, summarize
from origin_witness import AuditOrigin

UI_LIMIT_SEC = 210
VERIFY_LIMIT_SEC = 270


def stage_extensions(staged, package_parent):
    targets = {}
    ordered = (("A", "1.20.5", "extension-1.20.5.zip"), ("B", "1.20.6", "missav.zip"))
    for arm, version, filename in ordered:
        src = staged / filename
        need(r2.regular(src) and r2.sha_file(src) == r2.EXTENSION_RELEASES[version]["archiveSha256"],
             "official_extension_archive_sha_mismatch")
        dest = package_parent / ("extension-" + arm)
        inputs.extract_zip(src, dest, "my-video-app-missav", 8_500_000, 80)
        targets[arm] = r2.validate_extension_release(dest, version)
    return targets


def cooldown(path, seconds=1.5):
    import time
    # Let quiet cleanup finish. Never flush system cache, disable antivirus or
    # change machine policies. Range/conditional/response/fixture proofs are stronger.
    time.sleep(seconds)
    need(not list(path.iterdir()), "fresh_arm_already_has_files")


def desktop_phase_metrics(path, duration):
    expected = {"preparation.end", "extraction.end", "track.end", "probe.end", "processing.end", "publish.end"}
    if not r2.regular(path) or path.stat().st_size > 500_000:
        return None
    try:
        data = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        job = {row.get("job_id") for row in data if type(row) is dict
               and row.get("event") in expected and row.get("job_id")}
        if len(job) != 1:
            return None
        job_id = next(iter(job))
        durations = defaultdict(list)
        for row in data:
            if row.get("job_id") != job_id or row.get("event") not in expected:
                continue
            detail = row.get("detail", {})
            ms = detail.get("duration_ms")
            if detail.get("outcome") != "success" or type(ms) not in (int, float) \
                    or not math.isfinite(ms) or not 0 <= ms <= duration * 1000 + 250:
                return None
            durations[row["event"]].append(ms)
        if any(len(durations[event]) != (2 if event == "probe.end" else 1) for event in expected):
            return None
        before, final = durations["probe.end"]
        raw = durations["track.end"][0] - before
        if raw < 0:
            return None
        # Track encloses the source probe. Only subtract its actual time, do not
        # describe the remainder as exclusive I/O or add the two twice.
        return {"metadataPreparationMs": durations["preparation.end"][0],
                "metadataExtractionMs": durations["extraction.end"][0],
                "downloadAndOwnStagingApproxMs": raw, "sourceProbeMs": before,
                "processingMs": durations["processing.end"][0], "finalProbeMs": final,
                "publishMs": durations["publish.end"][0]}
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def extension_phases(record, duration):
    values = record.get("observedFirstMs")
    if not isinstance(values, dict) or set(values) != {"fetching", "processing", "saving", "downloadId"}:
        return None
    if any(t is not None and (type(t) not in (int, float) or not math.isfinite(t) or not 0 <= t <= duration * 1000)
           for t in values.values()):
        return None
    observed = [values[x] for x in ("fetching", "processing", "saving", "downloadId") if values[x] is not None]
    if observed != sorted(observed):
        return None
    return values


def measure(*, host, nonce_set, directory, product, bundle, extension, ext_id, playwright,
            pair, arm, delay, info, reference, ref_av, verifier, checkpoint):
    free = r2.gate_disk(directory.parent, pilot.phase_budget(info["servedAssetBytes"], product))
    nonce, url = host.register()
    need(nonce not in nonce_set, "nonce_reused")
    nonce_set.add(nonce)
    env = {k: v for k, v in os.environ.items()
           if k.casefold() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}}
    env.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    if product == "desktop":
        root, py, *_ = bundle
        appdata = directory / "localappdata"
        appdata.mkdir()
        env["LOCALAPPDATA"] = str(appdata)
        cmd = [py, "-I", "-B", FROZEN / "bench_owned_hls.py", "desktop-child", "--app-root", root, "--url", url,
               "--arm-dir", directory, "--timeout", UI_LIMIT_SEC]
    else:
        cmd = ["node", DIR / "extension-driver-paired.mjs", playwright, extension, ext_id["version"],
               ext_id["optionsPage"], url, directory, UI_LIMIT_SEC]
    checkpoint("owned_client_submit_and_save")
    r2.bounded_cmd(cmd, UI_LIMIT_SEC + 30, env=env)
    checkpoint("fresh_origin_body_and_sha_audit")
    audit = host.validate(nonce)
    need(audit["freshBodyBytes"] == info["servedAssetBytes"]
         and audit["bodyCount"] == len(info["segments"])
         and audit["servedAssetDigestsVerified"] is True, "not_complete_fresh_hashed_body")
    observed_origin = host.summarize_timing(nonce, audit)
    checkpoint("installed_client_and_output_identity")
    rec = unique_json(directory / "client.json", 120_000)
    need(finite_seconds(rec.get("elapsedSec")), "client_time_invalid")
    if product == "desktop":
        need(rec.get("platform") == "windows" and rec.get("guiVersion") == "1.20.6",
             "wrong_installed_native_qt")
        mobile = desktop_phase_metrics(directory / "state" / "logs" / "activity.jsonl", rec["elapsedSec"])
    else:
        need(rec.get("platform") == "win32" and rec.get("chrome") == pilot.CHROMIUM
             and rec.get("extensionVersion") == ext_id["version"], "wrong_installed_windows_extension")
        mobile = extension_phases(rec, rec["elapsedSec"])
    # Keep full output decode for each arm, even on repeated identical SHA.
    checkpoint("full_stored_file_sha_and_decoded_av")
    output = r2.verify_output(rec, directory, info, reference, verifier)
    need(rec["savedBytes"] >= MIN_BYTES and rec["decoded"] == ref_av
         and rec["probe"]["audio"] == reference["audio"] and rec["probe"]["video"] == reference["video"],
         "output_media_mismatch")
    save = directory / "save"
    own = list(save.iterdir())
    need(len(own) == 1 and r2.regular(own[0]) and output.samefile(own[0]), "unexpected_saved_temporary_file")
    checkpoint("remove_only_verified_owned_saved_file")
    output.unlink()
    need(not list(save.iterdir()), "save_cleanup_incomplete")
    return {
        "pair": pair, "arm": arm, "client": product, "delayMs": delay,
        "elapsedSec": rec["elapsedSec"], "savedBytes": rec["savedBytes"], "savedSha256": rec["savedSha256"],
        "outputDecodedSha256": rec["decoded"], "audio": rec["probe"]["audio"], "video": rec["probe"]["video"],
        "durationSec": rec["probe"]["duration"], "freshBodyCount": audit["bodyCount"],
        "freshBodyBytes": audit["freshBodyBytes"], "fullAssetDigestsMatch": True, "cacheOrResumeAccepted": False,
        "freeBytesBeforeClient": free, "originObservedMs": observed_origin,
        "desktopActivityObservedMs": mobile if product == "desktop" else None,
        "extensionStageFirstSeenMs": mobile if product == "extension" else None,
    }


def main():
    help_text = __doc__
    p = argparse.ArgumentParser(description=help_text)
    for key in ("inputs", "workspace", "report"):
        p.add_argument("--" + key, required=True, type=Path)
    p.add_argument("--client", required=True, choices=("desktop", "extension"))
    p.add_argument("--delay-ms", required=True, type=int, choices=(0, 130))
    p.add_argument("--mode", required=True, choices=("admission", "acceptance"))
    p.add_argument("--candidate-archive", type=Path)
    p.add_argument("--candidate-archive-sha256")
    p.add_argument("--candidate-variant", choices=(CANDIDATE_STOCK, CANDIDATE_CLEAN))
    a = p.parse_args()
    if sys.platform != "win32":
        print("Paired timing requires native Windows; no evidence or input staging written.", file=sys.stderr)
        return 1
    # Hard admission for the final tested candidate, not version or timing.
    required = (a.candidate_archive, a.candidate_archive_sha256, a.candidate_variant)
    if (a.client == "desktop" and not all(required)) or (a.client == "extension" and any(required)):
        p.error("desktop requires exact B archive, reviewed SHA and explicit variant; extension uses locked releases")
    if a.mode == "acceptance" and a.candidate_variant == CANDIDATE_STOCK:
        p.error("stock cleanup-unverified desktop may only run admission; do not treat as the cleaned candidate")
    verify_frozen_siblings()
    staged = r2.trusted_dir(a.inputs)
    workspace = r2.trusted_dir(a.workspace)
    need(workspace != staged and not workspace.is_relative_to(staged)
         and not staged.is_relative_to(workspace), "inputs_and_workspace_are_not_separate")
    work = workspace / "paired-owned-hls"
    r2.gate_disk(workspace, 12 * r2.GIB)
    work.mkdir()
    summary = {
        "schema": "myapps-windows-owned-hls-paired-v1",
        "status": "blocked", "pairedJsonIsNotReleaseApproval": True,
        "platform": "win32", "client": a.client, "profileDelayMs": a.delay_ms,
        "order": pair_order(a.client, a.delay_ms, a.mode), "mode": a.mode, "rows": [],
        "syntheticLoopbackOnly": True, "timing": "same Windows allocation; genuine UI submit until saved; no digest/probe time",
        "delayDefinition": "fixed local server request-entry to before writing response headers; not external RTT",
        "delayProfileOrderNotPooled": True,
    }
    result = a.report.absolute()
    r2.trusted_dir(result.parent)
    pending = result.with_name(result.name + ".next")
    need(not result.exists() and not pending.exists(), "report_path_already_exists")

    def checkpoint(phase):
        summary["phase"] = phase
        r2.write_json(pending, summary)
        os.replace(pending, result)

    try:
        checkpoint("locked_windows_applications")
        package_parent = work / "packages"
        package_parent.mkdir()
        stable, candidate = extract_desktop_pair(staged / "desktop.zip", a.candidate_archive,
                                                  a.candidate_archive_sha256, a.candidate_variant, package_parent)
        summary["stableDesktop"] = stable[3]
        if candidate:
            summary["candidateDesktop"] = candidate[3]
        ext = None
        playwright = None
        if a.client == "extension":
            ext = stage_extensions(staged, package_parent)
            playwright = r2.trusted_dir(staged / "playwright")
            summary["extensions"] = {key: value[1] for key, value in ext.items()}
            summary["chromium"] = pilot.CHROMIUM
        ffmpeg, ffprobe = pilot.ffmpeg_identity(stable[0])
        checkpoint("own_fixed_video_generation")
        seed_tool = r2.trusted_dir(staged / "owned-seed-tool")

        def seed_builder(output, smoke):
            need(not smoke, "unexpected_small_fixture")
            r2.bounded_cmd(["node", FROZEN / "owned-seed.mjs", seed_tool, "full", output], 150)

        folder, playlist, info = r2.make_fixture(work, ffmpeg, ffprobe, MIN_BYTES, False, seed_builder=seed_builder)
        checkpoint("source_byte_ledger_and_full_decoded_av")
        identity = pilot.fixture_identity(info, playlist)
        need(identity == SOURCE, "new_source_not_exact_shipping_smoke_fixture")
        media = r2.probe_media(ffprobe, folder / "index.m3u8")
        av = r2.stream_sig(ffmpeg, folder / "index.m3u8", VERIFY_LIMIT_SEC)
        need(av == AV and media["video"] == ["h264", 1280, 720]
             and media["audio"] == ["aac", "48000", 1], "owned_source_decoded_av_or_rendition_mismatch")
        summary["source"] = {**identity, "decodedSha256": av, "media": media}
        nonces = set()
        verifier = SimpleNamespace(ffmpeg=ffmpeg, ffprobe=ffprobe, timeout=VERIFY_LIMIT_SEC)
        with AuditOrigin(folder, playlist, info, a.delay_ms) as origin:
            for pair, order in enumerate(summary["order"], 1):
                for arm in order:
                    summary["currentPair"] = pair
                    summary["currentArm"] = arm
                    checkpoint("fresh_owned_client_directories")
                    directory = work / f"{pair:02}-{arm}"
                    directory.mkdir()
                    cooldown(directory)
                    bundle = stable if arm == "A" else candidate
                    extension, ext_id = ext[arm] if ext else (None, None)
                    row = measure(host=origin, nonce_set=nonces, directory=directory, product=a.client,
                                  bundle=bundle, extension=extension, ext_id=ext_id, playwright=playwright,
                                  pair=pair, arm=arm, delay=a.delay_ms, info=info, reference=media, ref_av=av,
                                  verifier=verifier, checkpoint=checkpoint)
                    summary["rows"].append(row)
                    checkpoint("current_arm_evidence_checked")
        checkpoint("same_app_output_and_pair_thresholds")
        summary["comparison"] = summarize(summary["rows"], client=a.client, delay=a.delay_ms, mode=a.mode)
        del summary["currentPair"], summary["currentArm"]
        summary["allArmNoncesDistinct"] = len(nonces) == len(summary["rows"])
        summary["status"] = "verified_cell"
        checkpoint("done")
        return 0
    except Exception as error:
        summary["exceptionClass"] = type(error).__name__
        if isinstance(error, r2.FixturePrepError):
            summary["fixtureFailureStep"] = error.step
        print(f"Paired Windows owned benchmark blocked ({summary['phase']}, {summary['exceptionClass']}).",
              flush=True, file=sys.stderr)
        checkpoint(summary["phase"])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
