# TorTriage
Client-side Tor performance measurements and fault-domain diagnostics.

## Goal

Build a lightweight Tor network analyzer that helps identify likely bottlenecks in a local Tor path, including:

- Entry (guard) node issues
- Middle relay issues
- Exit node issues
- Local client-side or network saturation issues

## Minimal viable analyzer (MVP)

The first deliverable should prioritize practical diagnostics over full network-wide certainty:

1. Collect repeatable latency and throughput measurements from the local Tor client.
2. Report circuit attribution as verified only when the measurement's own stream is correlated to a circuit via the control port; otherwise report it as unverified with a reason.
3. Flag observed end-to-end degradation without assigning a relay or local fault domain.
4. Output a simple per-test report (CLI text and JSON) with:
   - timestamp
   - circuit attribution status and reason (relay fields remain empty without evidence)
   - measured RTT/throughput
   - end-to-end performance classification
   - confidence score (low/medium/high)

## Practical safe run (recommended)

Use a disposable Linux VM and a local Tor daemon so test traffic stays isolated from your normal browsing/session.

### 1) Start in an isolated environment

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

### 2) Confirm Tor is local-only before testing

Run these checks before you start measurements:

```bash
# Confirm Tor is listening on the expected ports
nc -zv 127.0.0.1 9050
nc -zv 127.0.0.1 9051

# Confirm those listeners are bound only to localhost
ss -ltn '( sport = :9050 or sport = :9051 )'
```

Expected result: listeners should show `127.0.0.1:9050` and `127.0.0.1:9051` (or `::1` for IPv6 localhost), **not** `0.0.0.0` or a public/private LAN IP.

If you see non-local bindings, fix your Tor config before testing. Do **not** expose Tor SOCKS or control ports publicly.

### 3) Run a low-impact baseline first

```bash
tortriage --runs 3 --delay-seconds 2 --timeout-seconds 20 --url https://check.torproject.org
```

This keeps request volume modest while validating your setup.

### 4) Enable Tor's control port (for circuit attribution)

TorTriage authenticates with Tor's **control cookie**; passwords are not supported.
Add this to your `torrc` and restart Tor:

```
ControlPort 127.0.0.1:9051
CookieAuthentication 1
```

The user running TorTriage must be able to read Tor's `control_auth_cookie` file
(on Debian/Ubuntu, add your user to the `debian-tor` group). If the control port
cannot be used, TorTriage prints a warning with the reason and the fix, still
measures, and reports attribution as `unverified`.

### 5) Review output safely

- CLI output prints explicit unverified circuit attribution and end-to-end observations per run
- JSON report is written to `artifacts/tortriage-report.json` by default
- Treat report artifacts as sensitive operational metadata; avoid sharing raw files publicly

### Safety notes

- Use test targets you are authorized to access
- Avoid sending authenticated/personal traffic through measurement URLs
- Keep default Tor-only routing behavior (no direct-network fallback)

## Attribution accuracy and compatibility

The prototype attributes a measurement to a circuit **only with direct evidence**
from Tor's control port; otherwise it reports `unverified` and leaves relay fields
empty. Each measurement uses unique SOCKS credentials, which Tor isolates and
echoes in STREAM events. `CircuitAttributor` in `tor_control.py` subscribes to
STREAM and CIRC events before the measurement starts, matches streams by those
credentials, and uses a stream's `SUCCEEDED` event (not NEW or `SENTCONNECT`) for
its circuit ID. The circuit path comes from the BUILT event (or a snapshot taken at
start, or a live query). Without a reachable, authenticated control port the tool
sends no credentials, behaves as before, and reports `unverified` with the reason.
Attribution stays `unverified` when:

- no STREAM event carries the measurement's credentials (e.g. an older Tor),
- no matched stream succeeded, or matched streams succeeded on different circuits,
- the circuit path is unavailable or is not exactly three identified hops,
- the control connection was lost during the measurement.

Concurrent traffic through the same Tor client does not affect matching, because
only streams with this measurement's credentials are considered. Because Tor
isolates by SOCKS credentials, each measurement now builds or uses its own circuit
instead of sharing one across runs.

### Port auto-detection

With no port options, the CLI looks for a local Tor client itself, so system Tor
and Tor Browser both work:

1. It tries the control ports `9051` (system Tor) then `9151` (Tor Browser),
   authenticating with the control cookie.
2. It asks that Tor for its SOCKS listener, so the two ports always belong to the
   same Tor instance. Only loopback listeners are used.
3. If no control port is usable, it prints a warning with the reason and how to fix
   it, then probes SOCKS ports `9050` then `9150` with a SOCKS5 greeting.
   Measurements still run, but attribution stays `unverified`.

`--tor-proxy` and `--control-port` override detection. The control port is always
reached on `127.0.0.1` (there is no option to change that), and both
ports must be loopback-only. The Shadow demo passes `--tor-proxy` explicitly.

The simulated demo client is configured like a real user's Tor: `ControlPort
127.0.0.1:9051` with `CookieAuthentication 1`, on the client only (relays have no
control port). The demo prints how many runs were attributed to a circuit. The
`get_current_circuit()` compatibility API
still returns an unverified result without querying Tor: the newest built circuit is
not evidence of the measurement path.

Remaining limits: control-port event loss other than a dropped connection cannot be
detected, and a path identifies the circuit, not each relay's latency or capacity.

Tor's [STREAM event specification](https://spec.torproject.org/control-spec/replies.html#stream-status-changed)
provides a stream ID, attached circuit ID (0 means unattached), status, and optional
SOCKS credentials.

Even verified stream-to-circuit mapping would identify a path, not measure each
relay's latency or capacity. Fixed thresholds now produce only `high_latency`,
`low_throughput`, `high_latency_and_low_throughput`, or
`within_configured_thresholds`; failed samples produce `measurement_unavailable`.
These replace the old speculative fault-domain labels. Consumers should update
label handling. Confidence stays low regardless of repetition. The legacy
`rtt_ms` field measures time to the first body chunk (including connection, TLS,
server, and buffering delays), not a network RTT. Throughput is a small HTTP
sample estimate, not a calibrated relay capacity measurement.

Offline regression checks (no Tor daemon or live HTTP measurements required):

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Shadow demo in Oracle VirtualBox

Run from the repository root on a host with Vagrant and Oracle VirtualBox.
The Ubuntu 24.04 guest uses 4 vCPUs and 6 GB of RAM. First provisioning needs
internet access and compiles Shadow v3.3.0 from source.

```powershell
vagrant up --provider=virtualbox
vagrant ssh -c "tortriage-demo baseline"
vagrant ssh -c "tortriage-demo constrained-all"
vagrant ssh -c "tortriage-demo constrained-relay1"
vagrant ssh -c "tortriage-demo constrained-relay2"
vagrant ssh -c "tortriage-demo constrained-exit1"
vagrant ssh -c "tortriage-demo constrained-pacing"
```

After updating the demo files in an existing VM, run `vagrant provision` to
install the updated configuration before running the scenarios again. Previously
saved dashboard reports retain their original settings until each scenario is
rerun. Reports saved under the former numbered scenario names remain visible
until a report with the new name is available.

Open [the dashboard](http://127.0.0.1:8787). It refreshes automatically and
compares the latest reports from all scenarios. Each command runs sixteen CLI
measurements through a private Shadow Tor client to a 512 KiB HTTP fixture,
matching the demo script's success check.
The six scenarios and their configured conditions are described under
[Experiment conditions](#experiment-conditions) below. TorTriage labels each
Ting link estimate against an illustrative fixed threshold and writes its own
best-faith delay source estimate into every report by comparing the relay
pairs it measured against each other; the dashboard shows the configured RTT
next to each Ting estimate and displays TorTriage's verdict unchanged.
Individual run details remain available in a scrollable table within each report.
TorTriage, both Tor clients, W, Z, and the echo service share one simulated
host, so W and Z have the same simulated latency to any given relay, reducing
bias in this controlled test.
The CLI's per-sample timestamps and measurements use Shadow's simulated clock.
The dashboard's completion time uses the guest's wall clock. TorTriage applies
end-to-end thresholds and attributes each sample to its circuit through the
client's control port. Shadow is limited to two worker threads to leave CPU
capacity for the guest kernel and dashboard; this is not a guarantee against
VM or kernel stalls.

The topology uses one directory authority, four guard/middle candidates and two
exits from the pinned [Shadow Tor example](https://github.com/shadow/shadow/tree/v3.3.0/examples/docs/tor).
The target uses a fixed simulated IP so the demo can run without an exit DNS
server. The HTTP fixture and SOCKS listener exist inside Shadow. Only the
dashboard has a demo port forwarded to the Windows loopback interface.

The runner prints a guest directory under `/var/lib/tortriage/` for each run.
It contains `shadow.log` and per-process stdout/stderr under `shadow.data/hosts/`.
The latest reports are also available at
[the JSON endpoint](http://127.0.0.1:8787/api/results).
Run `vagrant halt` to stop the VM and keep its reports.

### Ting relay-pair estimates

The Shadow demo runs TorTriage, its regular and Ting Tor clients, two dedicated
simulated Tor relays W and Z, and a TCP echo server on one simulated host.
The relays and clients have separate data directories and listening ports; W
and Z have distinct identities, and Z connects to the local echo server. The
separate Ting client allows TorTriage to control its probe streams without
affecting the regular client. W and Z are
excluded from the HTTP client's paths. For each attributed sample, TorTriage
probes the entry–middle and middle–exit pairs. Each pair uses three newly built
circuits: W–X–Y–Z, W–X–Z and W–Y–Z. The estimate is
`min(RTT_WXYZ) - (min(RTT_WXZ) + min(RTT_WYZ)) / 2`, as in Ting. The
dashboard and JSON report show these **round-trip estimates**, not one-way
delays, and not measurements of the original circuit. Noise may even make an
estimate negative; it is retained rather than invented or clamped. The
client–entry link is not measured. Missing attribution, failed probes, and
overlapping relay identities do not produce invented values.

Ting is disabled by default outside the demo. To use it on a live network,
provide a **dedicated** authenticated local Tor client with its own SOCKS and
control ports, distinct W and Z relay fingerprints, and an echo endpoint
reachable through Z. W and Z must be in the client's directory; Z's exit policy
must permit the endpoint. Public relays can take time to appear in the
consensus, and a VM behind NAT needs appropriate externally reachable relay and
echo addresses. TorTriage does not publish relays or configure NAT for you.
Only run an echo service and relays you are authorized to operate. The Ting
client must not be shared with browsing or other applications: TorTriage
temporarily controls stream attachment on that client.

```bash
tortriage --ting-control-port 9052 --ting-proxy socks5h://127.0.0.1:9053 \
  --ting-w W_FINGERPRINT --ting-z Z_FINGERPRINT \
  --ting-echo-host ECHO_HOST --ting-echo-port 16667
```

Replace the example SOCKS port with the dedicated client's actual SOCKS port
(normally different from its control port), and replace both fingerprints and
the echo host. Use `--ting-samples` to choose probes per circuit (default 20).
Six circuits per attributed run add time and traffic, and other Tor clients,
relay load, circuit construction failures, and differing paths affect accuracy.
The bundled 2015 Ting implementation used a patched old Tor; compatibility with
modern Tor networks depends on allowing the required custom paths.


### Experiment conditions

The demo is a controlled experiment: can client-side Ting estimates locate
artificially added network delay? Every condition shares the same topology,
Tor configuration, 512 KiB fixture, measurement settings, and sixteen-sample run.
The delay conditions differ in where network latency is added and use an
unpaced HTTP fixture, as does the baseline. The pacing condition instead keeps
the baseline network and paces the HTTP response at 64,000 bytes/second
(512 Kbit/s). Throughput can also vary with network delay and Tor behavior.
Ting probes use the echo server rather than the HTTP fixture.

| Condition | Command | Added one-way delay | Expected observation |
|---|---|---|---|
| Baseline | `tortriage-demo baseline` | None; all links 50 ms | All pairs ≈ 100 ms; verdict `no localized delay observed` (control) |
| Constrained all | `tortriage-demo constrained-all` | +50 ms on every network link | Every pair ≈ 200 ms; verdict `no localized delay observed` — uniform delay is only visible end-to-end |
| Constrained relay1 | `tortriage-demo constrained-relay1` | +50 ms on links to relay1 | relay1 pairs ≈ 200 ms, others ≈ 100 ms; verdict `relay1` |
| Constrained relay2 | `tortriage-demo constrained-relay2` | +50 ms on links to relay2 | relay2 pairs ≈ 200 ms, others ≈ 100 ms; verdict `relay2` |
| Constrained exit1 | `tortriage-demo constrained-exit1` | +50 ms on links to exit1 | exit1 pairs ≈ 200 ms, others ≈ 100 ms; verdict `exit1` |
| Constrained pacing | `tortriage-demo constrained-pacing` | None; all links 50 ms | All pairs ≈ 100 ms; HTTP response paced at 512 Kbit/s |

Procedure and interpretation:

- TorTriage computes everything inside each run from its own measurements;
  the baseline scenario is a control condition for comparison by the reader,
  not an input to any analysis. No scenario knows another exists.
- Each Ting link estimate is labeled `high_latency` above the illustrative
  live-network threshold of 43 ms round trip (`EXPECTED_LINK_RTT_MS`),
  mirroring the fixed end-to-end thresholds. Every simulated demo pair's
  configured RTT (100 or 200 ms) exceeds it, so in the demo this label
  appears on every measured link in every condition, including the
  baseline; within the demo, localization comes from the delay source
  estimate, not the label.
- The delay source estimate is relative: a node becomes the suspect when the
  pairs including it are at least 50 ms slower (median) than the pairs
  without it. With no external reference, a uniform network-wide delay is
  invisible to this comparison and appears only in end-to-end latency and
  the link labels.
- Tor chooses paths per run, so a delayed relay may not appear in a
  scenario's sixteen samples, and the measured pairs may not separate the
  hypotheses. TorTriage then reports an honest verdict instead of guessing:
  `one of X, Y` when suspect nodes always co-occur, `no localized delay
  observed` when no node stands out (including when the delayed relay was
  never measured), and `inconclusive` when too few distinct pairs exist.
  Rerun a scenario to get more pair coverage.
- Every verdict is a best-faith hypothesis, not proof: an elevated pair
  implicates a link or one of its two endpoints, and Ting estimates are noisy
  round-trip values measured on separate circuits, not the original circuit.

## Live reports on the dashboard

The dashboard can also show TorTriage JSON reports from a running local Tor
client. It reads completed reports from `TORTRIAGE_LIVE_DIR`, which defaults to
`~/tortriage-live` for the user running the dashboard. The dashboard reads reports;
it does not start Tor or launch measurements. Run the CLI on the same machine
and write its output into that directory.

For example, with a Tor client already running locally on port 9150:

```bash
mkdir -p ~/tortriage-live
tortriage --tor-proxy socks5h://127.0.0.1:9150 \
  --runs 16 --delay-seconds 2 --timeout-seconds 30 \
  --url https://check.torproject.org/ \
  --json-output "$HOME/tortriage-live/live-$(date -u +%Y%m%dT%H%M%SZ)-$$.json"
```

Use the SOCKS port of your local Tor client; a system daemon usually uses 9050.
Circuit attribution additionally needs a matching, authenticated control port;
without one, measurements still run and paths remain unverified.
The **Live Tor** tab selects the newest completed `report.json`, `report-*.json`,
or `live-*.json` report from that directory. Partial, malformed, and oversized
files (over 2 MiB) are skipped; completed reports with failed samples remain
visible. The **Shadow demo** tab keeps the baseline and constrained scenario results.
A report reflects the machine that ran the measurements; a dashboard on the VM
does not observe a teammate's separate Tor Browser automatically.

### Update the existing Chameleon dashboard

The updater targets the existing Chameleon VM with the dashboard service running
as `cc`. From an SSH session on the VM, use the full commit SHA you want to deploy:

```bash
revision=FULL_40_CHARACTER_COMMIT_SHA
update_dir=$(mktemp -d)
curl -fsSL "https://raw.githubusercontent.com/rbohling/TorTriage/$revision/demo/update-dashboard.sh" \
  -o "$update_dir/update-dashboard.sh" &&
sudo bash "$update_dir/update-dashboard.sh" "$revision"
```

It updates only the dashboard Python/HTML files and its managed systemd drop-in.
The existing service keeps running as `cc`, listens on `127.0.0.1:8787`, and reads
live reports from `/home/cc/tortriage-live`. The updater backs up the deployed
files and restores them if startup checks fail. Shadow, Tor services, simulation
runs, and saved reports stay in place. No dependencies are installed or rebuilt.

On the VM, run the CLI as `cc` and write reports to that live directory, as in the
example above. Tor Browser or another local Tor client must already be running
on the VM; the updater does not start one.

Keep the dashboard private and use SSH forwarding from your computer. In Windows
PowerShell, with the private key saved at the path shown:

```powershell
ssh -i "$env:USERPROFILE\.ssh\tortriage-testbed" -N -L 127.0.0.1:8787:127.0.0.1:8787 cc@129.114.26.213
```

On macOS/Linux:

```bash
ssh -i ~/.ssh/tortriage-testbed -N \
  -L 127.0.0.1:8787:127.0.0.1:8787 cc@129.114.26.213
```

Keep the SSH session open and visit [the dashboard](http://127.0.0.1:8787).
Your public IP must be allowed by the VM's SSH security group.

## Shadow integration in GitHub Actions

CI runs demo scenarios directly on Ubuntu 24.04 using the same Shadow
configuration and CLI as the Vagrant guest. It checks sixteen successful samples
per scenario and verifies the dashboard API. The workflow uploads JSON reports
and simulation logs as the `shadow-demo-results` artifact.

## Project scope and delivery constraints

- **Team:** 3 cybersecurity students
- **Timeline:** 8 weeks
- **Capacity:** ~2 hours/week each (32 total person-hours)
- **Primary stack:** Python
- **Test environment:** Linux VM running Tor Browser/Tor services locally

## Suggested 8-week plan (2 hours/week)

1. **Week 1:** Define success criteria, pick Python libraries, set up Linux VM + Tor test workflow.
2. **Week 2:** Implement baseline measurement script (latency + download timing through Tor).
3. **Week 3:** Integrate Tor control-port circuit metadata collection.
4. **Week 4:** Build data model and store run results (JSON files).
5. **Week 5:** Implement bottleneck classification heuristics (entry/middle/exit/local).
6. **Week 6:** Add repeated-run aggregation and confidence scoring.
7. **Week 7:** Add report formatting (human-readable + JSON), run validation scenarios in VM.
8. **Week 8:** Final polish, documentation, and demo dataset/results.

## Practical implementation notes

- Keep dependencies small and common (e.g., `stem`, `requests`, standard library).
- Prefer deterministic, scripted tests in the Linux VM so results are reproducible.
- Start with CLI-only output; delay any GUI work unless time remains.
- Track known limitations (Tor path churn, noisy measurements, unavailable node metadata).
- Measurement traffic is Tor-only (`socks5h`), with direct-network fallback disabled.
- Measurement requests ignore environment proxy variables to avoid accidental non-Tor routing.

## Python artifacts included for the MVP

- `pyproject.toml` package metadata and CLI entrypoint (`tortriage`)
- `requirements.txt` direct dependency install list
- `src/tortriage/cli.py` CLI workflow for repeated tests and report generation
- `src/tortriage/measurements.py` Tor-proxied latency/throughput measurement
- `src/tortriage/tor_control.py` Tor control-port circuit metadata collection
- `src/tortriage/classifier.py` bottleneck classification heuristics and confidence scoring
- `src/tortriage/reporting.py` CLI and JSON report formatting/output
- `src/tortriage/models.py` shared run, circuit, and aggregation data models
- `tests/test_classifier.py` baseline tests for classification behavior
