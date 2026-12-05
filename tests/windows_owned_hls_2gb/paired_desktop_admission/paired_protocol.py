"""Paired owned HLS evidence policy; no dependencies or platform side effects."""
from collections import Counter
import hashlib
import itertools
import math
import statistics

SOURCE = {
    "bodyBytes": 2_304_308_480,
    "bodyCount": 307,
    "allAssetDigestsDistinct": True,
    "playlistSha256": "d6031daecc6da733d9eff9e0d6bf41eba2a6e9373858e87092ef86f9b1e0809f",
    "orderedAssetLedgerSha256": "1b32a21929c9cbcd013102b4e6ba2b2d6023ae1a2be595556c714cc945fc4b04",
}
AV = {"v": "cbe14d9523eaab3a2abc1be04315a1bbbbb55af43fe57b0b03cd926f04d209ae",
      "a": "d4b771a2e29371657de73db149f2d782c5378c030e53b405ebb14bc4af0eef7a"}
MIN_BYTES = 2_000_000_001
TARGET = 1.30
STRETCH = 1.50
DELAY_FREE_MAX_MEDIAN_RATIO = 1.05
DELAY_FREE_MAX_PAIR_RATIO = 1.10
# Freeze before any outcome. Balance 3:2 (opposite 0/130 and products) while
# permuting which pairs are AB; the first arm is not fixed for all cells.
DOMAIN = b"myapps-win-owned-hls-pair-order-v1|cee3b63eaedc37551f43f297f47cfeb25abb320f"


class EvidenceError(RuntimeError):
    pass


def need(condition, message):
    if not condition:
        raise EvidenceError(message)


def pair_order(client, delay, mode):
    need(client in ("desktop", "extension") and delay in (0, 130)
         and mode in ("admission", "acceptance"), "invalid_cell")
    key = DOMAIN + f"|{client}|{delay}|{mode}".encode("ascii")
    digest = hashlib.sha256(key).digest()
    if mode == "admission":
        return [("BA", "AB")[digest[0] % 2]]
    count_ab = 3 if (client == "desktop") == (delay == 0) else 2
    candidates = list(itertools.combinations(range(5), count_ab))
    chosen = set(candidates[int.from_bytes(digest, "big") % len(candidates)])
    return ["AB" if i in chosen else "BA" for i in range(5)]


def finite_seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 < value <= 430


def summarize(rows, *, client, delay, mode):
    order = pair_order(client, delay, mode)
    need([(x["pair"], x["arm"]) for x in rows] ==
         [(i, arm) for i, pair in enumerate(order, 1) for arm in pair],
         "missing_duplicate_or_out_of_order_arm")
    need(all(x["client"] == client and x["delayMs"] == delay for x in rows),
         "mixed_cells")
    need(all(type(x["savedBytes"]) is int and x["savedBytes"] >= MIN_BYTES
             and all(type(x[k]) is int for k in ("freshBodyBytes", "freshBodyCount"))
             and x["freshBodyBytes"] == SOURCE["bodyBytes"]
             and x["freshBodyCount"] == SOURCE["bodyCount"]
             and x["fullAssetDigestsMatch"] is True and x["outputDecodedSha256"] == AV
             and type(x["savedSha256"]) is str and len(x["savedSha256"]) == 64
             and all(c in "0123456789abcdef" for c in x["savedSha256"])
             and finite_seconds(x["elapsedSec"]) for x in rows),
         "invalid_arm_guard")
    # All successful arms in a cell must be byte-identical, not merely equal size or rendition.
    # Never pool outputs across different products or 0/130 ms.
    need(len({(x["savedSha256"], x["savedBytes"]) for x in rows}) == 1,
         "within_cell_final_file_identity_differs")
    durations = [{x["arm"]: x["elapsedSec"] for x in rows if x["pair"] == i}
                 for i in range(1, len(order) + 1)]
    speed_ratios = [d["A"] / d["B"] for d in durations]
    elapsed_ratios = [d["B"] / d["A"] for d in durations]
    min_goals = sum(r >= TARGET for r in speed_ratios)
    stretch_goals = sum(r >= STRETCH for r in speed_ratios)
    admissible = mode == "acceptance"
    # The product must pass dedicated cancellation and other guards elsewhere.
    # 0 ms is a distinct anti-regression control, not a delay-profile speed success.
    control_pass = (statistics.median(elapsed_ratios) <= DELAY_FREE_MAX_MEDIAN_RATIO
                    and max(elapsed_ratios) <= DELAY_FREE_MAX_PAIR_RATIO)
    return {
        "n": len(order),
        "order": order,
        "alternatingOrderCounts": dict(Counter(order)),
        "medianThroughputGainPct": statistics.median(100 * (r - 1) for r in speed_ratios),
        "medianElapsedReductionPct": statistics.median(100 * (1 - r) for r in elapsed_ratios),
        "pairedSpeedRatios": speed_ratios,
        "medianCaseElapsedSec": {arm: statistics.median(p[arm] for p in durations) for arm in "AB"},
        "passesDelayedMinimumInAllFivePairs": admissible and delay == 130 and min_goals == 5,
        "passesDelayedStretchInAllFivePairs": admissible and delay == 130 and stretch_goals == 5,
        "passesNoDelayControl": admissible and delay == 0 and control_pass,
        "pairsAtMinimum": min_goals,
        "pairsAtStretch": stretch_goals,
        "fullProductReleaseQualified": False,
    }
