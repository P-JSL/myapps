"""Two exact native desktop observations; no product/throughput qualification."""
from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace

from paired_desktop_qualifier import AUDIO, VIDEO, bounded_number, checked_arm
from paired_protocol import AV, MIN_BYTES, SOURCE, need

PLAN_ID = "owned-desktop-win-x64-0ms-ba-timing-attribution-v1"
ORDER = "BA"
DELAY_MS = 0
PAIR_INDEX = 1
TRIAL_BUDGET_SECONDS = 2_400
MIN_ARM_BUDGET_SECONDS = 700
MAX_LOG_BYTES = 500_000
MAX_CLOCK_SKEW_MS = 250
ENVELOPE = {"timestamp", "level", "event", "session", "version", "job_id", "stage", "detail"}
INTERNAL_HEX = re.compile(r"[0-9a-f]{32}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z")
PHASE_KEYS = (
    "metadataPreparationMs", "metadataExtractionMs", "downloadAndOwnStagingApproxMs",
    "sourceProbeMs", "processingMs", "finalProbeMs", "publishMs",
)
# Only the expected lifecycle is attributed: original resolution, one owned AV track,
# one nested pre-remux probe, one final probe, no scan, resume, fallback, or retry.
TIMING_SEQUENCE = (
    ("download.requested", "validation"), ("download.started", "preparing"),
    ("preparation.begin", "preparing"), ("preparation.end", "preparing"),
    ("extraction.begin", "extracting"), ("extraction.end", "extracting"),
    ("track.begin", "downloading"), ("probe.begin", "probing"),
    ("probe.end", "probing"), ("track.end", "downloading"),
    ("processing.begin", "processing"), ("processing.end", "processing"),
    ("probe.begin", "probing"), ("probe.end", "probing"),
    ("publish.begin", "publishing"), ("publish.end", "publishing"),
    ("download.completed", "complete"), ("download.finished", "finished"),
)
TIMING_EVENTS = frozenset(event for event, _ in TIMING_SEQUENCE)
CONFOUNDED_EVENTS = frozenset({
    "scan.begin", "scan.end", "download.retry", "track.reused", "transfer.fallback",
    "download.cancelled", "download.failed", "activity.unavailable",
})


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate_json_member")
        out[key] = value
    return out


def reject_constant(_):
    raise ValueError("nonfinite_json_value")


def unavailable():
    # All or nothing: neither partial durations nor error/request details leave the runner.
    return {"status": "timing_attribution_unavailable"}


def classify_timing(raw, observed, elapsed):
    if (type(raw) is not bytes or not 0 < len(raw) <= MAX_LOG_BYTES
        or not bounded_number(elapsed, 0.000001, 430) or type(observed) is not dict
        or set(observed) != set(PHASE_KEYS)):
        return unavailable()
    upper = elapsed * 1000 + MAX_CLOCK_SKEW_MS
    if not all(bounded_number(observed[k], 0, upper) for k in PHASE_KEYS):
        return unavailable()
    try:
        rows = [json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_constant)
                for line in raw.decode("utf-8", errors="strict").splitlines()]
    except (ValueError, RecursionError, OverflowError):
        return unavailable()
    if any(type(r) is not dict or type(r.get("event")) is not str for r in rows):
        return unavailable()
    if any(r["event"] in CONFOUNDED_EVENTS for r in rows):
        return unavailable()
    selected = [r for r in rows if r["event"] in TIMING_EVENTS]
    if tuple((r["event"], r.get("stage")) for r in selected) != TIMING_SEQUENCE:
        return unavailable()
    job, session = selected[0].get("job_id"), selected[0].get("session")
    if not all(type(s) is str and INTERNAL_HEX.fullmatch(s) for s in (job, session)):
        return unavailable()
    if not all(set(r) == ENVELOPE and r.get("job_id") == job and r.get("session") == session
               and r.get("level") == "INFO" and r.get("version") == "1.20.6"
               and type(r.get("timestamp")) is str and TIMESTAMP.fullmatch(r["timestamp"])
               and type(r.get("detail")) is dict for r in selected):
        return unavailable()

    config = {"quality": "highest", "output": "original", "scan": False}
    request, start = selected[0]["detail"], selected[1]["detail"]
    if (set(request) != set(config) or set(start) != set(config) | {"source_kind", "retry"}
        or request.get("scan") is not False or start.get("scan") is not False
        or any(request[k] != config[k] or start[k] != config[k] for k in ("quality", "output"))
        or start["source_kind"] != "direct" or start["retry"] is not False):
        return unavailable()
    typed_remux = selected[11]["detail"]
    track = selected[9]["detail"]
    source_probe, final_probe = selected[8]["detail"], selected[13]["detail"]
    if (typed_remux.get("operation") != "remux" or typed_remux.get("output") != "original"
        or type(typed_remux.get("track_count")) is not int or typed_remux["track_count"] != 1
        or track.get("track_kind") != "video"
        or type(track.get("track_count")) is not int or track["track_count"] != 1
        or type(track.get("track_index")) is not int or track["track_index"] != 0
        or type(source_probe.get("track_index")) is not int or source_probe["track_index"] != 0
        or "track_index" in final_probe or selected[15]["detail"].get("container") != "mp4"):
        return unavailable()

    # Reconcile the inherited observer and this attempt on the same private session and job.
    ended = [selected[i]["detail"] for i in (3, 5, 9, 8, 11, 13, 15)]
    if not all(r.get("outcome") == "success" and bounded_number(r.get("duration_ms"), 0, upper)
               for r in ended):
        return unavailable()
    values = [r["duration_ms"] for r in ended]
    values[2] -= values[3]  # Source probe is *nested* inside track; subtract it exactly once.
    if values[2] < 0 or any(observed[key] != n for key, n in zip(PHASE_KEYS, values)):
        return unavailable()

    done, finished = selected[-2]["detail"], selected[-1]["detail"]
    if (set(done) != {"downloaded", "published", "duration_ms"} or done["published"] is not True
        or type(done["downloaded"]) is not int or not 0 < done["downloaded"] <= 4 * 1024**3
        or set(finished) != {"outcome", "duration_ms"} or finished["outcome"] != "success"):
        return unavailable()
    attempt, end = done["duration_ms"], finished["duration_ms"]
    if (not bounded_number(attempt, 0, upper) or attempt == 0
        or not bounded_number(end, attempt, upper)
        # Independent 3-digit rounding can move seven successful phases by a few microseconds.
        or sum(values) > attempt + 2):
        return unavailable()
    return {"status": "timing_attribution_available", "phases": dict(zip(PHASE_KEYS, values)),
            "engineAttemptMs": attempt}


def read_timing(path, observed, elapsed, r2):
    # Called only after the same native child has returned and completed the existing wire/output gates.
    # Do not publish a path, job/session ID, wall clock, raw exception or any unlisted detail.
    try:
        r2.trusted_dir(path.parent)
        if not r2.regular(path) or not 0 < path.stat().st_size <= MAX_LOG_BYTES:
            return unavailable()
        with path.open("rb") as stream:
            return classify_timing(stream.read(MAX_LOG_BYTES + 1), observed, elapsed)
    except (OSError, RuntimeError, ValueError):
        return unavailable()


def run(staged, work, archive, archive_sha, *, stable_tree, candidate_tree, mark, clock=time.monotonic):
    # Inherit the previous fixture, package provenance, native submission, cache exclusion, origin proof,
    # full saved-byte SHA and decoded A/V. Nothing inside the product gets altered or timed differently.
    from origin_witness import AuditOrigin
    from paired_provenance import CANDIDATE_CLEAN, FROZEN, extract_desktop_pair, pilot, r2
    from paired_speed import VERIFY_LIMIT_SEC, cooldown, measure

    deadline = clock() + TRIAL_BUDGET_SECONDS
    mark("stage_same_locked_windows_bundles")
    package_parent = work / "packages"
    package_parent.mkdir()
    stable, candidate = extract_desktop_pair(staged / "desktop.zip", archive, archive_sha,
                                             CANDIDATE_CLEAN, package_parent)
    need(stable[3]["packageTreeSha256"] == stable_tree and candidate[3]["packageTreeSha256"] == candidate_tree,
         "wrong_telemetry_package_trees")
    ffmpeg, ffprobe = pilot.ffmpeg_identity(stable[0])
    seed_tool = r2.trusted_dir(staged / "owned-seed-tool")

    def fixed_seed(output, smoke):
        need(not smoke, "unexpected_small_fixture")
        r2.bounded_cmd(["node", FROZEN / "owned-seed.mjs", seed_tool, "full", output], 150)

    mark("generate_and_verify_one_locked_source_fixture")
    folder, playlist, info = r2.make_fixture(work, ffmpeg, ffprobe, MIN_BYTES, False, seed_builder=fixed_seed)
    need(pilot.fixture_identity(info, playlist) == SOURCE, "not_telemetry_fixture_identity")
    reference = r2.probe_media(ffprobe, folder / "index.m3u8")
    decoded = r2.stream_sig(ffmpeg, folder / "index.m3u8", VERIFY_LIMIT_SEC)
    need(decoded == AV and reference["video"] == VIDEO and reference["audio"] == AUDIO
         and bounded_number(reference["duration"], 1227.0, 1227.5), "not_telemetry_source_media_identity")
    rows, observations = [], []
    nonces = set()
    verifier = SimpleNamespace(ffmpeg=ffmpeg, ffprobe=ffprobe, timeout=VERIFY_LIMIT_SEC)
    with AuditOrigin(folder, playlist, info, DELAY_MS) as host:
        for arm, bundle in zip(ORDER, (candidate, stable)):
            mark("verify_time_disk_and_fresh_client_state", delay=DELAY_MS, pair=PAIR_INDEX,
                 arm=arm, validated=len(rows))
            need(deadline - clock() >= MIN_ARM_BUDGET_SECONDS, "telemetry_trial_time_budget")
            directory = work / f"d0-01-{arm}"
            directory.mkdir()
            cooldown(directory, seconds=3.0)
            row = measure(host=host, nonce_set=nonces, directory=directory, product="desktop",
                          bundle=bundle, extension=None, ext_id=None, playwright=None,
                          pair=PAIR_INDEX, arm=arm, delay=DELAY_MS, info=info, reference=reference,
                          ref_av=decoded, verifier=verifier, checkpoint=mark)
            checked = checked_arm(row, DELAY_MS, PAIR_INDEX, arm)
            # Keep prior request witness values, but never publish a partial application phase set.
            del checked["downloadAndStagingApproxMs"]
            rows.append(checked)
            observations.append((directory, row.get("desktopActivityObservedMs"), row["elapsedSec"]))
            need(clock() <= deadline, "telemetry_trial_time_budget")

    mark("reconcile_one_predeclared_telemetry_pair", validated=len(rows))
    need(len(nonces) == len(rows) == 2, "wrong_telemetry_arm_or_nonce_count")
    # Defer new observer work until *both* timed arms and inherited gates have finished.
    timing = [read_timing(d / "state" / "logs" / "activity.jsonl", observed, elapsed, r2)
              for d, observed, elapsed in observations]
    # If either observation is incomplete, *neither* set of phase/attempt figures is comparable.
    comparable = all(row["status"] == "timing_attribution_available" for row in timing)
    result = {"planId": PLAN_ID, "fixedOrder": list(ORDER), "delayMs": DELAY_MS,
              "source": SOURCE, "sourceDecodedSha256": AV, "allArmNoncesDistinct": True,
              "comparisonClass": "single_owned_native_desktop_timing_diagnostic",
              "timingAttributionAvailable": comparable, "performanceQualified": False,
              "zeroDelayNonRegressionQualified": False, "productReleaseQualified": False,
              "rows": [{**r, "detailedTiming": t if comparable else unavailable()}
                       for r, t in zip(rows, timing)]}
    need(clock() <= deadline, "telemetry_trial_time_budget")
    return result
