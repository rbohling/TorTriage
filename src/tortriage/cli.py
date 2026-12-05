from __future__ import annotations

import argparse
import sys
import time
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from stem import ControllerError
from stem.connection import AuthenticationFailure

from .analysis import estimate_delay_source
from .classifier import classify_bottleneck, classify_link
from .discovery import CONTROL_PORTS, LOOPBACK_HOST, SOCKS_PORTS, discover_socks_proxy
from .measurements import DEFAULT_TOR_PROXY, run_measurement
from .models import AggregatedMetrics, LinkDelay, RunResult, now_utc_iso
from .reporting import to_cli_text, to_estimate_text, write_json_report
from .ting import TingConfig, TingProbe
from .tor_control import CircuitAttributor


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Tor bottleneck triage analyzer")
    parser.add_argument("--url", default="https://check.torproject.org", help="URL sampled through Tor")
    parser.add_argument("--runs", type=int, default=16, help="Number of repeated measurements")
    parser.add_argument("--delay-seconds", type=float, default=1.0, help="Delay between runs")
    parser.add_argument("--timeout-seconds", type=float, default=15.0, help="Request timeout in seconds")
    parser.add_argument("--control-port", type=int, default=None, help=f"Tor control port (default: try {', '.join(map(str, CONTROL_PORTS))})")
    parser.add_argument("--tor-proxy", default=None, help=("SOCKS5 hostname proxy used for measurements "f"(default: detected via the control port, else probe {', '.join(map(str, SOCKS_PORTS))})"))
    parser.add_argument("--json-output", default="artifacts/tortriage-report.json", help="JSON report path")
    parser.add_argument("--ting-control-port", type=int, help="Control port of a dedicated Ting Tor client")
    parser.add_argument("--ting-proxy", help="SOCKS5h listener belonging to the dedicated Ting client")
    parser.add_argument("--ting-w", help="Fingerprint of Ting relay W")
    parser.add_argument("--ting-z", help="Fingerprint of Ting relay Z")
    parser.add_argument("--ting-echo-host", help="Echo server reachable from relay Z")
    parser.add_argument("--ting-echo-port", type=int, help="Echo server TCP port")
    parser.add_argument("--ting-samples", type=int, default=20, help="Echo probes per Ting circuit")
    args = parser.parse_args()
    values = (args.ting_control_port, args.ting_proxy, args.ting_w, args.ting_z,
              args.ting_echo_host, args.ting_echo_port)
    if any(value is not None for value in values) and any(value is None for value in values):
        parser.error("All --ting-control-port, --ting-proxy, --ting-w, --ting-z, "
                     "--ting-echo-host and --ting-echo-port options are required together.")
    return args


def _note(message: str) -> None:
    sys.stderr.write(f"{message}\n")


ENABLE_CONTROL_PORT_HELP = (
    "  Add these lines to your torrc and restart Tor:\n"
    "    ControlPort 127.0.0.1:9051\n"
    "    CookieAuthentication 1"
)
COOKIE_ACCESS_HELP = (
    "  TorTriage authenticates with Tor's control cookie (no password). Make sure the\n"
    "  user running TorTriage can read Tor's control_auth_cookie file (on Debian/Ubuntu,\n"
    "  add your user to the debian-tor group), and that CookieAuthentication is 1 in your torrc."
)


def warn_control_port_unavailable(attributor: CircuitAttributor) -> None:
    _note(
        "WARNING: Tor's control port could not be used, so measurements will NOT be "
        "attributed to a circuit (attribution stays unverified)."
    )
    _note(f"  Reason: {attributor.unavailable_reason}")
    _note(COOKIE_ACCESS_HELP if attributor.auth_failed else ENABLE_CONTROL_PORT_HELP)


def select_proxy(explicit: str | None, attributor: CircuitAttributor) -> str:
    """Prefer the user's choice, then the SOCKS port of the Tor behind the control port, then a probe."""
    if explicit:
        return explicit
    if attributor.socks_proxy:
        _note(f"Tor SOCKS proxy {attributor.socks_proxy} (reported by control port {attributor.port})")
        return attributor.socks_proxy
    probed = discover_socks_proxy()
    if probed:
        _note(f"Tor SOCKS proxy {probed} (detected by probing)")
        return probed
    _note(f"No Tor SOCKS listener found on {LOOPBACK_HOST}; trying {DEFAULT_TOR_PROXY}. Is Tor running?")
    return DEFAULT_TOR_PROXY


def main() -> int:
    args = parse_args()
    runs = max(args.runs, 1)
    aggregate = AggregatedMetrics()
    control_ports = (args.control_port,) if args.control_port else CONTROL_PORTS

    with ExitStack() as stack:
        attributor = stack.enter_context(CircuitAttributor(control_ports))
        if not attributor.available:
            warn_control_port_unavailable(attributor)
        else:
            _note(f"Using Tor control port {LOOPBACK_HOST}:{attributor.port}")
        tor_proxy = select_proxy(args.tor_proxy, attributor)
        probe = None
        probe_error = None
        if args.ting_control_port is not None:
            try:
                if args.ting_control_port == attributor.port or args.ting_proxy == tor_proxy:
                    raise ValueError("Ting must use a separate Tor client from the HTTP measurement.")
                config = TingConfig(args.ting_control_port, args.ting_proxy, args.ting_w, args.ting_z,
                                    args.ting_echo_host, args.ting_echo_port,
                                    args.ting_samples, args.timeout_seconds)
                probe = stack.enter_context(TingProbe(config))
            except (ControllerError, AuthenticationFailure, OSError, ValueError) as exc:
                probe_error = f"{type(exc).__name__}: {exc}"
                _note(f"WARNING: Ting measurements unavailable: {probe_error}")
        for idx in range(runs):
            trace = attributor.begin()
            measurement = run_measurement(
                args.url,
                timeout_seconds=args.timeout_seconds,
                tor_proxy=tor_proxy,
                socks_credentials=trace.credentials,
            )
            circuit = attributor.resolve(trace)
            link_delays = probe.measure(circuit) if probe else []
            if probe_error and circuit.attribution == "verified" and circuit.entry and circuit.middle and circuit.exit:
                link_delays = [
                    LinkDelay(circuit.entry, circuit.middle, reason=probe_error),
                    LinkDelay(circuit.middle, circuit.exit, reason=probe_error),
                ]
            link_delays = [replace(link, classification=classify_link(link)) for link in link_delays]
            classification, confidence, rationale = classify_bottleneck(measurement, circuit, aggregate)

            run = RunResult(
                timestamp=now_utc_iso(),
                circuit=circuit,
                measurement=measurement,
                classification=classification,
                confidence=confidence,
                rationale=rationale,
                link_delays=link_delays,
            )
            aggregate.runs.append(run)
            print(to_cli_text(run, idx + 1), end="\n\n")
            if idx != runs - 1:
                time.sleep(max(args.delay_seconds, 0.0))

    estimate = estimate_delay_source(aggregate.runs)
    if estimate is not None:
        print("\n" + to_estimate_text(estimate))
    write_json_report(Path(args.json_output), aggregate)
    print(f"\nJSON report written to {args.json_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
