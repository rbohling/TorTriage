from __future__ import annotations

from .models import AggregatedMetrics, CircuitInfo, LinkDelay, MeasurementResult

# Illustrative end-to-end thresholds, not calibrated per-relay baselines.
AVERAGE_RTT_MS = 450
EXPECTED_THROUGHPUT_MBPS = 1.2
# Illustrative relay-pair round-trip threshold for Ting link estimates.
EXPECTED_LINK_RTT_MS = 43 # Average RTT between two links in tor is 43 ms according to: https://arxiv.org/pdf/2204.04489


def classify_bottleneck(  # Assigns a label to the observed end-to-end performance of a Tor CIRCUIT
    measurement: MeasurementResult,
    circuit: CircuitInfo,
    aggregate: AggregatedMetrics,
) -> tuple[str, str, str]:
    # Neither circuit names nor repeated samples establish per-relay performance.
    limitation = " End-to-end measurements cannot locate a bottleneck or diagnose individual relays."
    if measurement.rtt_ms is None or measurement.throughput_mbps is None:
        return (
            "measurement_unavailable",
            "low",
            "Measurement failed through the configured Tor proxy or endpoint; cause undetermined." + limitation,
        )

    high_latency = measurement.rtt_ms > AVERAGE_RTT_MS
    low_throughput = measurement.throughput_mbps < EXPECTED_THROUGHPUT_MBPS
    if high_latency and low_throughput:
        label = "high_latency_and_low_throughput"
    elif high_latency:
        label = "high_latency"
    elif low_throughput:
        label = "low_throughput"
    else:
        label = "within_configured_thresholds"
    return (
        label,
        "low",
        "Observed end-to-end performance compared with illustrative fixed thresholds "
        f"({AVERAGE_RTT_MS} ms time to first body chunk, {EXPECTED_THROUGHPUT_MBPS} Mbps)."
        + limitation,
    )


def classify_link(link: LinkDelay) -> str: # Assigns a label to the predicted latency of a Ting relay-pair LINK
    if link.rtt_ms is None:
        return "measurement_unavailable"
    return "high_latency" if link.rtt_ms > EXPECTED_LINK_RTT_MS else "within_configured_thresholds"


def confidence(run_count: int) -> str:
    """Compatibility helper: repetition alone does not increase diagnostic certainty."""
    return "low"
