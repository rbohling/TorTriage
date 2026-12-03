"""Generate the private Shadow network and its known relay-pair RTTs."""

import json
import sys
from pathlib import Path


# Node ids 1..7 must match the network_node_id values in shadow.yaml.
RELAYS = ("relay1", "relay2", "relay3", "relay4", "exit1", "exit2", "4uthority")
BASE_LATENCY_MS = 50
ADDED_DELAY_MS = 50

# Scenario name -> where the artificial delay is injected. Every constrained scenario copies the baseline and only adds latency; nothing else changes.
SCENARIOS = {
    "baseline": None,
    "constrained-1": "entire network",
    "constrained-2": "relay1",
    "constrained-3": "relay2",
    "constrained-4": "exit1",
}


def _node_offsets(target):
    """Per-node one-way offsets; an edge's extra delay is the sum of its endpoints'."""
    nodes = ("client",) + RELAYS
    if target is None:
        return {node: 0 for node in nodes}
    if target == "entire network":
        # Half per endpoint adds ADDED_DELAY_MS to every inter-node link.
        return {node: ADDED_DELAY_MS // 2 for node in nodes}
    return {node: ADDED_DELAY_MS if node == target else 0 for node in nodes}


def build_topology(scenario):
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario}")
    target = SCENARIOS[scenario]
    offsets = _node_offsets(target)
    nodes = list(offsets)
    graph = ['graph [', '  directed 0']
    for node in range(len(nodes)):
        graph.extend([
            '  node [',
            f'    id {node}',
            '    host_bandwidth_down "1 Gbit"',
            '    host_bandwidth_up "1 Gbit"',
            '  ]',
        ])
    for source in range(len(nodes)):
        for destination in range(source, len(nodes)):
            latency = BASE_LATENCY_MS if source == destination else (
                BASE_LATENCY_MS + offsets[nodes[source]] + offsets[nodes[destination]]
            )
            graph.extend([
                '  edge [',
                f'    source {source}',
                f'    target {destination}',
                f'    latency "{latency} ms"',
                '    jitter "0 ms"',
                '    packet_loss 0.0',
                '  ]',
            ])
    graph.append(']')
    network = {
        "expected_link_rtt_ms": {
            relay: {
                other: 2 * (BASE_LATENCY_MS + offsets[relay] + offsets[other])
                for other in RELAYS if other != relay
            }
            for relay in RELAYS
        },
        "delayed_target": target,
        "added_oneway_delay_ms": 0 if target is None else ADDED_DELAY_MS,
    }
    return "\n".join(graph) + "\n", network


if __name__ == "__main__":
    scenario, graph_path, network_path = sys.argv[1:]
    graph, network = build_topology(scenario)
    Path(graph_path).write_text(graph, encoding="utf-8")
    Path(network_path).write_text(json.dumps(network), encoding="utf-8")
