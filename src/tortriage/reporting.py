from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .analysis import estimate_delay_source
from .models import AggregatedMetrics, RunResult, hop_label


def to_json_report(aggregate: AggregatedMetrics) -> dict:
    report = {
        "summary": {
            "runs": len(aggregate.runs),
            "avg_rtt_ms": aggregate.avg_rtt_ms,
            "avg_throughput_mbps": aggregate.avg_throughput_mbps,
        },
        "results": [asdict(result) for result in aggregate.runs],
    }
    estimate = estimate_delay_source(aggregate.runs)
    if estimate is not None:
        report["delay_source_estimate"] = estimate
    return report


def write_json_report(path: Path, aggregate: AggregatedMetrics) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_json_report(aggregate), indent=2), encoding="utf-8")


def to_cli_text(run: RunResult, index: int | None = None) -> str:
    """One readable block per run; full fingerprints stay in the JSON report."""
    circuit = run.circuit
    measurement = run.measurement
    lines = [
        f"[{run.timestamp}]" + (f" Run {index}" if index is not None else ""),
        f"  Classification: {run.classification.replace('_', ' ')} (confidence {run.confidence})",
    ]
    if circuit.attribution == "verified":
        path = " -> ".join(hop_label(hop) if hop else "?"
                           for hop in (circuit.entry, circuit.middle, circuit.exit))
        lines.append(f"  Circuit: {path} (id {circuit.circuit_id or 'n/a'}, verified)")
    else:
        lines.append(f"  Circuit: unverified - {circuit.attribution_reason}")
    first_chunk = f"{measurement.rtt_ms} ms" if measurement.rtt_ms is not None else "unavailable"
    throughput = (f"{measurement.throughput_mbps} Mbps"
                  if measurement.throughput_mbps is not None else "unavailable")
    lines.append(f"  First chunk: {first_chunk} | Throughput: {throughput}")
    if run.link_delays:
        lines.append("  Ting link RTT estimates:")
        for link in run.link_delays:
            pair = f"{hop_label(link.source)} <-> {hop_label(link.destination)}"
            if link.rtt_ms is None:
                lines.append(f"    {pair}: unavailable ({link.reason})")
                continue
            label = f" [{link.classification.replace('_', ' ')}]" if link.classification else ""
            lines.append(f"    {pair}: {link.rtt_ms} ms{label}")
    lines.append(f"  Rationale: {run.rationale}")
    return "\n".join(lines)


def to_estimate_text(estimate: dict) -> str:
    lines = [
        f"Delay source estimate: {estimate['verdict']}",
        f"  {estimate['detail']}",
    ]
    for pair in estimate["pairs"]:
        label = " [elevated]" if pair["elevated"] else ""
        lines.append(f"  {pair['nodes'][0]} <-> {pair['nodes'][1]}: {pair['rtt_ms']} ms (median){label}")
    return "\n".join(lines)
