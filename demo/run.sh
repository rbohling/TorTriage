#!/usr/bin/env bash
set -euo pipefail

scenario=${1:-baseline}
case "$scenario" in
    baseline|constrained-all|constrained-relay1|constrained-relay2|constrained-exit1) bytes_per_second=0 ;;
    constrained-pacing) bytes_per_second=64000 ;;
    *) echo 'Usage: tortriage-demo [baseline|constrained-all|constrained-relay1|constrained-relay2|constrained-exit1|constrained-pacing]' >&2; exit 2 ;;
esac

state=/var/lib/tortriage
source=/opt/tortriage/shadow/examples/docs/tor
run_dir=$(mktemp -d "$state/$scenario.XXXXXXXX")
chmod 750 "$run_dir"
cd "$run_dir"
cp -r "$source/conf" "$source/shadow.data.template" .
chmod -R u+rwX,go-rwx shadow.data.template
sed -i '/^ControlPort /d' conf/tor.common.torrc
for relay in tingw tingz; do
    relay_dir="$run_dir/shadow.data.template/hosts/tingdevice/$relay"
    mkdir -p "$relay_dir"
    cp shadow.data.template/hosts/relay1/torrc-defaults "$relay_dir/torrc-defaults"
    : > "$relay_dir/torrc"
    /usr/bin/tor --list-fingerprint --DataDirectory "$relay_dir" --Nickname "$relay" \
        --ORPort 9111 --SocksPort 0 --Address 127.0.0.1 > "$run_dir/$relay-key.log" 2>&1
done
w=$(awk '{print $2}' shadow.data.template/hosts/tingdevice/tingw/fingerprint)
z=$(awk '{print $2}' shadow.data.template/hosts/tingdevice/tingz/fingerprint)
[[ $w =~ ^[0-9A-F]{40}$ && $z =~ ^[0-9A-F]{40}$ && $w != "$z" ]]
printf 'DataDirectory tingw\n' > shadow.data.template/hosts/tingdevice/tingw/torrc
printf 'DataDirectory tingz\nORPort 9113 IPv4Only\nDirPort 9114\nExitPolicy accept 11.0.0.21:16667\nExitPolicy reject *:*\n' > shadow.data.template/hosts/tingdevice/tingz/torrc
sed -i "s/TestingDirAuthVoteExit \\(.*\\)/TestingDirAuthVoteExit \\1,$z/" conf/tor.authority.torrc
printf 'node_id=$%s bw=1024 nick=tingw\nnode_id=$%s bw=1024 nick=tingz\n' "$w" "$z" \
    >> shadow.data.template/hosts/torflowauthority/v3bw
# Client control ports are loopback-only with cookie authentication.
cp -r shadow.data.template/hosts/torclient shadow.data.template/hosts/tingdevice/torclient
printf 'DataDirectory torclient\nControlPort 127.0.0.1:9051\nCookieAuthentication 1\n' >> shadow.data.template/hosts/tingdevice/torclient/torrc
printf 'ExcludeNodes $%s,$%s\n' "$w" "$z" >> shadow.data.template/hosts/tingdevice/torclient/torrc
cat > shadow.data.template/hosts/tingdevice/torclient/ting-torrc <<'EOF'
DataDirectory ting-data
SocksPort 127.0.0.1:9001
ControlPort 127.0.0.1:9052
CookieAuthentication 1
EOF
mkdir fixture
truncate -s 524288 fixture/payload.bin
python3 /opt/tortriage/demo/topology.py "$scenario" network.gml network-expectations.json
sed -e "s/@BYTES_PER_SECOND@/$bytes_per_second/" -e "s/@TING_W@/$w/" -e "s/@TING_Z@/$z/" \
    /opt/tortriage/demo/shadow.yaml > shadow.yaml

echo "Running $scenario in Shadow. Logs: $run_dir"
simulation_status=0
shadow --template-directory shadow.data.template shadow.yaml > shadow.log 2>&1 || simulation_status=$?
device=shadow.data/hosts/tingdevice
report="$device/tortriage-report.json"
if [[ $simulation_status -ne 0 || ! -s "$report" ]]; then
    tail -n 20 shadow.log >&2
    echo "Shadow did not complete with a CLI report. Inspect $run_dir." >&2
    exit 1
fi

for output in "$device"/python*.stdout; do
    [[ ! -f "$output" ]] || cat "$output"
done
for output in "$device"/python*.stderr; do
    [[ ! -s "$output" ]] || cat "$output" >&2
done
python3 - "$report" "$scenario" "$run_dir" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

report, scenario, run_dir = sys.argv[1:]
report = json.loads(Path(report).read_text())
successful = sum(
    result["measurement"]["rtt_ms"] is not None
    and (result["measurement"]["throughput_mbps"] or 0) > 0
    for result in report["results"]
)
attributed = sum(result["circuit"]["attribution"] == "verified" for result in report["results"])
network = json.loads(Path(run_dir, "network-expectations.json").read_text())
report["demo"] = {
    "scenario": scenario,
    "completed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "successful": successful,
    "attributed": attributed,
    "run_id": Path(run_dir).name,
    **network,
}
staged = Path(run_dir) / "dashboard-report.json"
staged.write_text(json.dumps(report, indent=2), encoding="utf-8")
latest = Path(run_dir).parent / f"{scenario}.json"
staged.replace(latest)
print(f"{successful}/{len(report['results'])} successful measurements, {attributed} attributed to a circuit. Dashboard report: {latest}")
sys.exit(0 if successful == len(report["results"]) == 16 else 1)
PY
