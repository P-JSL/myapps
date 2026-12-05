"""Project the owned native denoise run to one closed disclosure-only receipt."""
import argparse
import json
import math
import re
import statistics
import stat
from pathlib import Path

RAW_LIMIT = 65_536
OUTPUT_LIMIT = 32_768
FILTER = "atadenoise=0a=0.015:0b=0.030:s=5:p=1"
ENGINE = "31a9b6b6cf2e243710b87925f591b045ca761ce8ea72545eb65d71c5d0426379"
INPUTS = "0d1368279d18edda8c34e6a6c3ba349ea0e3d1634606cf20ec1942a696430d03"
SHA = re.compile(r"[0-9a-f]{64}\Z")
PHASES = ("init", "runtime", "capability", "owned_fixtures", "matched_engine_pairs",
          "opt_out_and_geometry", "actual_processing_cancellation", "complete")
FAILURE_TYPES = ("RuntimeError", "TimeoutError", "TimeoutExpired", "OSError", "FileNotFoundError",
                 "PermissionError", "ValueError", "JSONDecodeError", "KeyError")
CASES = tuple((f"{regime}-{motion}", regime)
              for regime in ("noise", "noise-compression")
              for motion in ("static", "pan", "cut", "portrait")) + (
                 ("control-clean-pan", "control-clean"), ("control-clean-portrait", "control-clean"),
                 ("control-compression-static", "control-compression"), ("control-compression-cut", "control-compression"))
RUNTIME_HASH_KEYS = ("engine_sha256", "concurrency_sha256", "storage_sha256", "runtime_sha256", "inputs_sha256",
                     "python_sha256", "ffmpeg_sha256", "ffprobe_sha256")
ROW_HASH_KEYS = ("source_and_selection_sha", "a_output_sha", "b_output_sha", "a_probe_sha", "b_probe_sha",
                 "a_b_audio_packets_sha", "a_b_pcm_sha", "source_sha", "truth_sha")
PUBLISH_COUNT_CAP = 8
SCORE_KEYS = ("ssim_y", "ssim_u", "ssim_v", "temporal_mean", "temporal_max", "cut_temporal_max", "marker_frame")


PAIR_ARM_GATES = frozenset(("filter_invocation", "baseline_lanczos", "fresh_http_contract", "resource_lease", "input_selection_hash", "publish_staging_count", "native_engine_rejected"))
PAIR_PROBE_GATES = frozenset(("packet_probe", "stream_layout", "frame_packet_count", "presentation_probe", "display_frames", "container_duration"))
PAIR_VERIFY_GATES = PAIR_PROBE_GATES | frozenset((
    "output_format_timing_parity", "selection_parity", "target_geometry", "audio_packet_parity",
    "source_video_pts", "decoded_audio", "audio_marker", "pcm_sync_parity",
    "luma_decode", "luma_frame_count", "ssim_metric", "av_marker_sync",
))
PAIR_STEP_GATE = {"arm_a": PAIR_ARM_GATES, "arm_b": PAIR_ARM_GATES, "source_probe": PAIR_PROBE_GATES,
                  "verify_pair": PAIR_VERIFY_GATES, "finalize_pair": frozenset()}


def demand(predicate):
    if not predicate:
        raise ValueError("denoise_receipt_invalid")


def exact(obj, keys):
    demand(type(obj) is dict and set(obj) == set(keys))
    return obj


def digest(value):
    demand(type(value) is str and bool(SHA.fullmatch(value)))
    return value


def number(value, low, high):
    demand(type(value) in (int, float) and low <= value <= high and math.isfinite(value))
    return value


def pairs(items):
    out = {}
    for key, value in items:
        demand(key not in out)
        out[key] = value
    return out


def reject_constant(_):
    raise ValueError("denoise_receipt_nonfinite")


def runtime(obj):
    exact(obj, (*RUNTIME_HASH_KEYS, "runtime_member_count"))
    result = {key: digest(obj[key]) for key in RUNTIME_HASH_KEYS}
    demand(obj["engine_sha256"] == ENGINE and obj["inputs_sha256"] == INPUTS)
    demand(type(obj["runtime_member_count"]) is int and obj["runtime_member_count"] == 3240)
    return dict(result, runtime_member_count=3240)


def score(obj):
    exact(obj, SCORE_KEYS)
    result = {key: number(obj[key], 0, 1) for key in SCORE_KEYS[:3]}
    result.update({key: number(obj[key], 0, 510) for key in SCORE_KEYS[3:6]})
    demand(type(obj["marker_frame"]) is int and 0 <= obj["marker_frame"] < 72)
    return dict(result, marker_frame=obj["marker_frame"])


def row(obj, spec):
    exact(obj, ("a", "b", "tag", "regime", "a_processing_ns", "b_processing_ns", *ROW_HASH_KEYS))
    tag, regime = spec
    demand(obj["tag"] == tag and obj["regime"] == regime)
    result = {"tag": tag, "regime": regime, "a": score(obj["a"]), "b": score(obj["b"])}
    demand(result["a"]["marker_frame"] == result["b"]["marker_frame"])
    for key in ("a_processing_ns", "b_processing_ns"):
        demand(type(obj[key]) is int and 0 < obj[key] <= 60_000_000_000)
        result[key] = obj[key]
    result.update({key: digest(obj[key]) for key in ROW_HASH_KEYS})
    return result


def equal_values(actual, expect):
    if type(actual) is not type(expect):
        return False
    if type(expect) is dict:
        return set(actual) == set(expect) and all(equal_values(actual[k], expect[k]) for k in expect)
    if type(expect) is list:
        return len(actual) == len(expect) and all(equal_values(a, b) for a, b in zip(actual, expect))
    return actual == expect


def frozen_summary(rows):
    out = {}
    for regime in ("noise", "noise-compression", "control-clean", "control-compression"):
        gains = [r["b"]["ssim_y"] - r["a"]["ssim_y"] for r in rows if r["regime"] == regime]
        out[regime] = {"count": len(gains), "ssim_y_gain_median": statistics.median(gains), "gains": gains}
    overhead = sorted(r["b_processing_ns"] / r["a_processing_ns"] - 1 for r in rows)
    temporal = all(r["b"][k] <= r["a"][k] * 1.05 + 0.25 for r in rows
                   for k in ("temporal_mean", "temporal_max", "cut_temporal_max"))
    chroma = all(r["b"][k] >= r["a"][k] - 0.002 for r in rows for k in ("ssim_u", "ssim_v"))
    out.update(chroma_guard=chroma, temporal_gate=temporal,
               overhead_median=statistics.median(overhead),
               overhead_p90_nearest_rank=overhead[(len(overhead)*9 + 9)//10 - 1],
               independent_visual_gate="not_tested")
    out["numeric_gate"] = (all(out[k]["ssim_y_gain_median"] >= 0.003 for k in ("noise", "noise-compression"))
                           and all(out[k]["ssim_y_gain_median"] >= -0.002 for k in ("control-clean", "control-compression"))
                           and temporal and chroma)
    out["optional_processing_budget_gate"] = out["overhead_median"] <= .25 and out["overhead_p90_nearest_rank"] <= .40
    return out


def receipt(phase="runner_boundary", failure_type="InvalidOrMissingReport"):
    return {"schema": "myapps-owned-windows-denoise-publish-identity-v1",
            "status": "not_measured", "phase": phase, "failure_type": failure_type,
            "performance_qualified": False, "release_qualified": False,
            "independent_visual_gate": "not_tested"}


def typed_publish_shape(obj):
    exact(obj, ("reason", "output_entry_count_capped", "same_job_named_stage"))
    reason, count, stage = obj["reason"], obj["output_entry_count_capped"], obj["same_job_named_stage"]
    demand(type(reason) is str and type(stage) is str)
    if reason in ("root_unavailable", "root_not_original", "root_list_unavailable"):
        demand(count is None and stage == "not_checked")
    else:
        demand(reason in ("return_outside", "return_unavailable", "return_not_ordinary", "entry_count",
                          "entry_name", "entry_unavailable", "entry_not_same_ordinary_file"))
        demand(type(count) is int and 0 <= count <= PUBLISH_COUNT_CAP)
        demand(stage == "not_checked" or (stage == "absent" and count < PUBLISH_COUNT_CAP)
               or (stage == "not_seen_with_cap" and count == PUBLISH_COUNT_CAP)
               or (stage in ("empty", "nonempty", "not_plain_dir", "unavailable") and count >= 1))
        if reason == "entry_count":
            demand(count != 1)
        if reason in ("entry_name", "entry_unavailable", "entry_not_same_ordinary_file"):
            demand(count == 1)
    return {"reason": reason, "output_entry_count_capped": count, "same_job_named_stage": stage}


def typed_pair_stop(obj, rows, failure):
    demand(type(obj) is dict)
    publish = obj.get("gate") == "publish_staging_count"
    exact(obj, ("pair_ordinal", "operation", "gate", "publish_shape") if publish else ("pair_ordinal", "operation", "gate"))
    ordinal, operation, gate = obj["pair_ordinal"], obj["operation"], obj["gate"]
    demand(type(ordinal) is int and 1 <= ordinal <= 12 and ordinal == len(rows) + 1)
    demand(type(operation) is str and operation in PAIR_STEP_GATE)
    demand(type(gate) is str and (gate == "unclassified" or
           (failure == "RuntimeError" and gate in PAIR_STEP_GATE[operation])))
    result = {"pair_ordinal": ordinal, "operation": operation, "gate": gate}
    if publish:
        result["publish_shape"] = typed_publish_shape(obj["publish_shape"])
    return result


def project(data, native_ok):
    base = {"phase", "status", "frozen_filter", "rows"}
    demand(type(data) is dict and base <= set(data) and data["frozen_filter"] == FILTER)
    phase = data["phase"]
    demand(phase in PHASES)
    raw_rows = data["rows"]
    demand(type(raw_rows) is list and len(raw_rows) <= len(CASES))
    rows = [row(item, spec) for item, spec in zip(raw_rows, CASES)]
    if not native_ok:
        demand(set(data) <= base | {"runtime", "fixture", "bypass", "cancellation", "failure_type", "pair_stop"}
               and phase != "complete" and data["status"] in ("started", "stopped"))
        if "runtime" in data:
            runtime(data["runtime"])
        failure = data.get("failure_type")
        result = dict(receipt(phase, failure if failure in FAILURE_TYPES else "NativeNonzero"), verified_row_count=len(rows))
        if "pair_stop" in data:
            demand(phase == "matched_engine_pairs" and data["status"] == "stopped" and "runtime" in data)
            result["pair_stop"] = typed_pair_stop(data["pair_stop"], rows, result["failure_type"])
        return result
    exact(data, base | {"runtime", "bypass", "cancellation", "summary"})
    demand(data["status"] == "measured" and phase == "complete" and len(rows) == len(CASES))
    runtime_row = runtime(data["runtime"])
    demand(data["bypass"] == ["opt-out", "unsupported"])
    c = exact(data["cancellation"], ("running_child_reaped", "no_residue", "source_and_selection_sha"))
    demand(c["running_child_reaped"] is True and c["no_residue"] is True)
    c = dict(running_child_reaped=True, no_residue=True, source_and_selection_sha=digest(c["source_and_selection_sha"]))
    summary = frozen_summary(rows)
    demand(equal_values(data["summary"], summary))
    out = receipt("complete")
    del out["failure_type"]
    out.update(status="measured", runtime=runtime_row, verified_row_count=12,
               rows=rows, bypass_passed=True, cancellation=c, summary=summary)
    return out


def ordinary(path):
    st = path.lstat()
    demand(stat.S_ISREG(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400)
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--export", type=Path, required=True)
    ap.add_argument("--native-rc", type=int, required=True)
    args = ap.parse_args()
    okay = False
    try:
        demand(0 < ordinary(args.raw).st_size <= RAW_LIMIT)
        with args.raw.open("rb") as stream:
            raw = stream.read(RAW_LIMIT + 1)
        demand(0 < len(raw) <= RAW_LIMIT)
        projected = project(json.loads(raw, object_pairs_hook=pairs, parse_constant=reject_constant),
                            args.native_rc == 0)
        okay = projected["status"] == "measured"
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        projected = receipt()
    payload = (json.dumps(projected, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    demand(0 < len(payload) <= OUTPUT_LIMIT)
    with args.export.open("xb") as stream:
        stream.write(payload)
    print("Owned-denoise release-gate evidence retained; outcome: " + projected["status"])
    return 0 if okay else 1


if __name__ == "__main__":
    raise SystemExit(main())
