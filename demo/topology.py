"""Generate the private Shadow network and its known relay-pair RTTs."""

import json
import sys
from pathlib import Path


RELAYS = ("relay1", "relay2", "relay3", "relay4", "exit1", "exit2", "4uthority")


def build_topology(scenario):
    if scenario not in ("baseline", "constrained"):
        raise ValueError(f"Unknown scenario: {scenario}")
    offsets = [0] + [2**index if scenario == "constrained" else 0 for index in range(len(RELAYS))]
    graph = ['graph [', '  directed 0']
    for node in range(len(offsets)):
        graph.extend([
            '  node [',
            f'    id {node}',
            '    host_bandwidth_down "1 Gbit"',
            '    host_bandwidth_up "1 Gbit"',
            '  ]',
        ])
    for source in range(len(offsets)):
        for target in range(source, len(offsets)):
            latency = 50 if source == target else 50 + offsets[source] + offsets[target]
            graph.extend([
                '  edge [',
                f'    source {source}',
                f'    target {target}',
                f'    latency "{latency} ms"',
                '    jitter "0 ms"',
                '    packet_loss 0.0',
                '  ]',
            ])
    graph.append(']')
    expected = {
        relay: {
            other: 2 * (50 + offsets[index + 1] + offsets[other_index + 1])
            for other_index, other in enumerate(RELAYS) if other != relay
        }
        for index, relay in enumerate(RELAYS)
    }
    return "\n".join(graph) + "\n", expected


if __name__ == "__main__":
    scenario, graph_path, expected_path = sys.argv[1:]
    graph, expected = build_topology(scenario)
    Path(graph_path).write_text(graph, encoding="utf-8")
    Path(expected_path).write_text(json.dumps(expected), encoding="utf-8")
