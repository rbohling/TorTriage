"""Best-faith delay-source estimation from one report's own Ting estimates.

The comparison is relative to the report's other measurements; there is no
external reference. A node is suspected when the pairs that include it are
consistently slower than the pairs that do not. A uniform delay across the
whole network is therefore not visible here; it only shows up in end-to-end
measurements. An elevated pair implicates a link or its endpoints, so every
verdict is a hypothesis, not a confirmed node fault.
"""

from __future__ import annotations

import math
from statistics import median

from .models import RunResult, hop_label

# A node is suspected when its pairs' median is at least this much above the
# median of the pairs without it; conservative enough to ignore Ting noise.
ELEVATED_DELTA_MS = 50.0


def pair_estimates(runs: list[RunResult]) -> dict[tuple[str, str], float]:
    """Median finite Ting estimate per unordered relay pair across runs."""
    samples: dict[tuple[str, str], list[float]] = {}
    for run in runs:
        for link in run.link_delays:
            if link.rtt_ms is None or not math.isfinite(link.rtt_ms):
                continue
            pair = (hop_label(link.source), hop_label(link.destination))
            samples.setdefault(tuple(sorted(pair)), []).append(float(link.rtt_ms))
    return {pair: median(values) for pair, values in samples.items()}


def _result(verdict: str, detail: str, candidates: list, pairs: list) -> dict:
    return {"verdict": verdict, "detail": detail, "candidates": candidates, "pairs": pairs}


def estimate_delay_source(runs: list[RunResult]) -> dict | None:
    """Estimate which measured node adds delay, or None without Ting data."""
    pairs = pair_estimates(runs)
    if not pairs:
        return None
    candidates = []
    comparable = False
    for node in sorted({node for pair in pairs for node in pair}):
        with_node = [value for pair, value in pairs.items() if node in pair]
        without_node = [value for pair, value in pairs.items() if node not in pair]
        if not without_node:
            continue
        comparable = True
        delta = median(with_node) - median(without_node)
        if delta >= ELEVATED_DELTA_MS:
            candidates.append({"node": node, "delta_ms": round(delta, 1)})
    suspects = {candidate["node"] for candidate in candidates}
    pair_rows = [
        {"nodes": list(pair), "rtt_ms": round(value, 1), "elevated": bool(suspects & set(pair))}
        for pair, value in sorted(pairs.items())
    ]
    if not comparable:
        return _result("inconclusive",
                       "Too few distinct relay pairs were measured to compare against each other.",
                       candidates, pair_rows)
    if not candidates:
        return _result("no localized delay observed",
                       "All measured relay pairs are similar. A uniform network-wide delay "
                       "would not be visible in this relative comparison.",
                       candidates, pair_rows)
    if len(candidates) == 1:
        node, delta = candidates[0]["node"], candidates[0]["delta_ms"]
        return _result(node,
                       f"Pairs including {node} are {delta} ms slower (median) than pairs "
                       "without it. This implicates its links, not a confirmed node fault.",
                       candidates, pair_rows)
    names = ", ".join(candidate["node"] for candidate in candidates)
    return _result(f"one of {names}",
                   "Each of these nodes' pairs are slower than the pairs without them; "
                   "the measured pairs cannot separate them.",
                   candidates, pair_rows)
