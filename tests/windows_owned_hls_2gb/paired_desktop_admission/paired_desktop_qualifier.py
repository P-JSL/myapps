"""Closed native desktop qualifier, run only by the proof-bound Actions bridge."""
from __future__ import annotations

from contextlib import ExitStack
import math
import statistics
import time
from types import SimpleNamespace

from paired_protocol import AV, DELAY_FREE_MAX_MEDIAN_RATIO, DELAY_FREE_MAX_PAIR_RATIO
from paired_protocol import MIN_BYTES, SOURCE, STRETCH, TARGET, finite_seconds, need

PLAN_ID = "owned-desktop-win-x64-0ms-ab-130ms-ba-ab-ba-ab-ba-0ms-ba-v1"
# Frozen before this run. The 0 ms controls bracket, and do not enter, the 130 ms summary.
PLAN = ((0, 1, "AB"), (130, 1, "BA"), (130, 2, "AB"), (130, 3, "BA"),
        (130, 4, "AB"), (130, 5, "BA"), (0, 2, "BA"))
SAVED_BYTES = 2_250_826_316
SAVED_SHA = "9f74a7873ab8b446456e76b19913ad716c9eaca5efcfe4523b32bcfcf78d87eb"
ADMITTED_SHA = "dbee1a4b5d4fffab746f7bcf4817b4cf09346f53df066a6902b0d4868f62546b"
QUALIFIER_BUDGET_SECONDS = 7_200
# Existing subprocess limits: 240s UI wrapper, 120s probe, 270s full decode;
# allow additional disk hashing, origin synchronization and fixed 3s cooldown.
MIN_ARM_BUDGET_SECONDS = 700
DURATION_RANGE = (1227.0, 1227.5)
AUDIO = ["aac", "48000", 1]
VIDEO = ["h264", 1280, 720]


def bounded_number(x, lo, hi):
    return type(x) in (int, float) and lo <= x <= hi and math.isfinite(x)


def checked_arm(row, delay, pair, arm):
    need(type(row) is dict and row.get("client") == "desktop" and row.get("arm") == arm
         and type(row.get("delayMs")) is int and row["delayMs"] == delay
         and type(row.get("pair")) is int and row["pair"] == pair, "wrong_closed_desktop_arm")
    need(finite_seconds(row.get("elapsedSec"))
         and type(row.get("savedBytes")) is int and row["savedBytes"] == SAVED_BYTES
         and row.get("savedSha256") == SAVED_SHA and row.get("outputDecodedSha256") == AV
         and row.get("audio") == AUDIO and row.get("video") == VIDEO
         and bounded_number(row.get("durationSec"), *DURATION_RANGE), "wrong_locked_output_identity")
    need(type(row.get("freshBodyCount")) is int and row["freshBodyCount"] == SOURCE["bodyCount"]
         and type(row.get("freshBodyBytes")) is int and row["freshBodyBytes"] == SOURCE["bodyBytes"]
         and row.get("fullAssetDigestsMatch") is True and row.get("cacheOrResumeAccepted") is False,
         "wrong_fresh_body_identity")
    # Remove all arbitrary text/paths; only fixed matching literals and typed data leave this function.
    origin = row.get("originObservedMs")
    peak = origin.get("assetRequestHandlerPeak") if type(origin) is dict else None
    span = origin.get("sourceRequestStartToLastHandlerReturnMs") if type(origin) is dict else None
    set_ms = row.get("desktopActivityObservedMs")
    staging = set_ms.get("downloadAndOwnStagingApproxMs") if type(set_ms) is dict else None
    return {"delayMs": delay, "pair": pair, "arm": arm, "elapsedSec": row["elapsedSec"],
            "savedBytes": SAVED_BYTES, "savedSha256": SAVED_SHA, "outputDecodedSha256": AV,
            "audio": AUDIO, "video": VIDEO, "durationSec": row["durationSec"],
            "freshBodyCount": SOURCE["bodyCount"], "freshBodyBytes": SOURCE["bodyBytes"],
            "fullAssetDigestsMatch": True, "cacheOrResumeAccepted": False,
            "assetRequestHandlerPeak": peak if type(peak) is int and 1 <= peak <= SOURCE["bodyCount"] else None,
            "sourceRequestToLastHandlerMs": span if bounded_number(span, 0, 430_000) else None,
            "downloadAndStagingApproxMs": staging if bounded_number(staging, 0, 430_000) else None}


def summarize_closed_plan(rows, nonce_count):
    expected = [(delay, pair, arm) for delay, pair, order in PLAN for arm in order]
    need(type(nonce_count) is int and len(rows) == nonce_count == len(expected),
         "wrong_closed_arm_or_nonce_count")
    need([(r["delayMs"], r["pair"], r["arm"]) for r in rows] == expected, "wrong_closed_schedule")
    by_profile = {0: [], 130: []}
    for p, (delay, n, _order) in enumerate(PLAN):
        before, after = rows[2*p:2*p+2]
        time_map = {r["arm"]: r["elapsedSec"] for r in (before, after)}
        a, b = time_map["A"], time_map["B"]
        ratio = a / b
        need(bounded_number(ratio, 1e-6, 1e6), "invalid_paired_duration_ratio")
        by_profile[delay].append({"pair": n, "elapsedA": a, "elapsedB": b, "throughputRatio": ratio,
                                  "candidateToBaselineElapsedRatio": b/a})
    delayed = by_profile[130]
    no_delay = by_profile[0]
    minimum = all(p["throughputRatio"] >= TARGET for p in delayed)
    stretch = all(p["throughputRatio"] >= STRETCH for p in delayed)
    ctl = [p["candidateToBaselineElapsedRatio"] for p in no_delay]
    screen = statistics.median(ctl) <= DELAY_FREE_MAX_MEDIAN_RATIO and max(ctl) <= DELAY_FREE_MAX_PAIR_RATIO
    return {"planId": PLAN_ID, "rows": rows, "allArmNoncesDistinct": True,
            "fixedOrder": [list(p) for p in PLAN], "source": SOURCE, "sourceDecodedSha256": AV,
            "observedLocalHttpDelayMs": 130, "externalNetworkBenchmark": False,
            "fullProductReleaseQualified": False,
            "delayedProfile": {"n": 5, "pairs": delayed, "allFiveMeetMinimumThroughput": minimum,
                               "allFiveMeetStretchThroughput": stretch, "minimumThroughputRatio": TARGET,
                               "stretchThroughputRatio": STRETCH,
                               "medianThroughputGainPct": statistics.median(
                                   100 * (p["throughputRatio"] - 1) for p in delayed),
                               "medianElapsedReductionPct": statistics.median(
                                   100 * (1 - p["candidateToBaselineElapsedRatio"]) for p in delayed)},
            "noDelayScreen": {"n": 2, "pairs": no_delay, "balancedBracketingOnly": True,
                              "fivePairNoDelayAcceptance": False, "passesTwoPairNonRegression": screen,
                              "medianCandidateElapsedRatio": statistics.median(ctl),
                              "maxCandidateElapsedRatio": max(ctl),
                              "medianLimit": DELAY_FREE_MAX_MEDIAN_RATIO, "maxPairLimit": DELAY_FREE_MAX_PAIR_RATIO},
            "passesOwnedDesktopMinimumAndScreen": minimum and screen,
            "passesOwnedDesktopStretchAndScreen": stretch and screen}


def run(staged, work, archive, archive_sha, *, stable_tree, candidate_tree, mark, clock=time.monotonic):
    # Import the inherited benchmark only after the bridge has consumed its same-job proof.
    from origin_witness import AuditOrigin
    from paired_provenance import CANDIDATE_CLEAN, FROZEN, extract_desktop_pair, pilot, r2
    from paired_speed import VERIFY_LIMIT_SEC, cooldown, measure

    deadline = clock() + QUALIFIER_BUDGET_SECONDS
    mark("stage_same_locked_windows_bundles")
    package_parent = work / "packages"
    package_parent.mkdir()
    stable, candidate = extract_desktop_pair(staged / "desktop.zip", archive, archive_sha,
                                             CANDIDATE_CLEAN, package_parent)
    need(stable[3]["packageTreeSha256"] == stable_tree
         and candidate[3]["packageTreeSha256"] == candidate_tree, "wrong_closed_package_trees")
    ffmpeg, ffprobe = pilot.ffmpeg_identity(stable[0])
    seed_tool = r2.trusted_dir(staged / "owned-seed-tool")

    def fixed_seed(output, smoke):
        need(not smoke, "unexpected_small_fixture")
        r2.bounded_cmd(["node", FROZEN / "owned-seed.mjs", seed_tool, "full", output], 150)

    mark("generate_and_verify_one_locked_source_fixture")
    folder, playlist, info = r2.make_fixture(work, ffmpeg, ffprobe, MIN_BYTES, False, seed_builder=fixed_seed)
    need(pilot.fixture_identity(info, playlist) == SOURCE, "not_closed_fixture_identity")
    reference = r2.probe_media(ffprobe, folder / "index.m3u8")
    decoded = r2.stream_sig(ffmpeg, folder / "index.m3u8", VERIFY_LIMIT_SEC)
    need(decoded == AV and reference["video"] == VIDEO and reference["audio"] == AUDIO
         and bounded_number(reference["duration"], *DURATION_RANGE), "not_closed_source_media_identity")
    rows = []
    nonces = set()
    verifier = SimpleNamespace(ffmpeg=ffmpeg, ffprobe=ffprobe, timeout=VERIFY_LIMIT_SEC)
    with ExitStack() as stack:
        hosts = {d: stack.enter_context(AuditOrigin(folder, playlist, info, d)) for d in (0, 130)}
        for delay, pair, pair_order in PLAN:
            for arm in pair_order:
                mark("verify_time_disk_and_fresh_client_state", delay=delay, pair=pair, arm=arm, validated=len(rows))
                need(deadline - clock() >= MIN_ARM_BUDGET_SECONDS, "closed_qualifier_time_budget")
                directory = work / f"d{delay}-{pair:02}-{arm}"
                directory.mkdir()
                cooldown(directory, seconds=3.0)
                row = measure(host=hosts[delay], nonce_set=nonces, directory=directory, product="desktop",
                              bundle=stable if arm == "A" else candidate, extension=None, ext_id=None,
                              playwright=None, pair=pair, arm=arm, delay=delay, info=info, reference=reference,
                              ref_av=decoded, verifier=verifier, checkpoint=mark)
                need(clock() <= deadline, "closed_qualifier_time_budget")
                rows.append(checked_arm(row, delay, pair, arm))
    mark("reconcile_closed_profiles_and_thresholds", validated=len(rows))
    result = summarize_closed_plan(rows, len(nonces))
    need(clock() <= deadline, "closed_qualifier_time_budget")
    return result
