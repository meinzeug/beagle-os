"""Run the real session parser, host selection and client registry on two synthetic nodes."""
import json
import subprocess
from pathlib import Path

import pytest

RUNTIME = Path(__file__).resolve().parents[2] / "thin-client-assistant/runtime"
SCRIPT = r"""
set -eu
export RUNTIME_SCRIPT_DIR="$1"
export PVE_THIN_CLIENT_CONNECTION_METHOD=broker
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_CONFIG="$2"
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_HOST=old.example.org
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PORT=50010
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LOCAL_HOST=10.1.0.5
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_CONNECT_HOST=10.1.0.5
export PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_API_URL=https://old.example.org:50011
export PVE_THIN_CLIENT_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_SERVER_API_URL=https://old.example.org:50011
export PVE_THIN_CLIENT_NETWORK_GATEWAY=10.1.0.1
export PVE_THIN_CLIENT_BEAGLE_VMID=297
export PVE_THIN_CLIENT_SESSION_CURRENT_NODE=node-a
source "$1/beagle_stream_client_targeting.sh"
source "$1/beagle_stream_client_api_url.sh"
source "$1/beagle_stream_client_manager_registration.sh"
render_template() { printf '%s\n' "$1"; }
resolve_preferred_beagle_stream_client_host() { printf '%s\n' "$1"; }
probe_stream_candidate() { [[ "$1" == 10.1.0.1 ]]; }
beagle_stream_client_local_host_is_direct() { return 1; }
"""

RETARGET = r"""
status=0
retarget_beagle_stream_client_host_from_session_broker_response "$3" || status=$?
printf '%s\n' "$status" "$(beagle_stream_client_host)" "$(beagle_stream_client_local_host)" \
  "$(beagle_stream_client_port)" "$PVE_THIN_CLIENT_SESSION_CURRENT_NODE" \
  "$(beagle_stream_client_connect_host)" "$(beagle_stream_server_api_url)" \
  "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_CONNECT_HOST"
"""

OLD = r"""[hosts]
1\uuid=guest-297
1\srvcert=@ByteArray(-----BEGIN CERTIFICATE-----mock)
1\manualaddress=10.1.0.5
1\manualport=50010
1\remoteaddress=old.example.org
1\remoteport=50010
1\ipv6address=fd00::1
1\ipv6port=50010
size=1
"""
ROUTE = {"ok": True, "vmid": 297, "stream_host": "new.example.org",
         "beagle_stream_client_port": "51004", "current_node": "node-b"}


def _run(tmp_path, payload, config=OLD, command=RETARGET):
    path = tmp_path / "hosts.conf"
    if config is not None:
        path.write_text(config)
    response = tmp_path / "response.json"
    response.write_text(json.dumps(payload))
    done = subprocess.run(
        ["bash", "-c", SCRIPT + command, "route", str(RUNTIME), str(path), str(response)],
        text=True, capture_output=True, timeout=12, check=True,
    )
    return done.stdout.splitlines(), path.read_text() if path.exists() else None


def test_retarget_changes_every_address_but_keeps_pairing(tmp_path):
    lines, data = _run(tmp_path, ROUTE)
    assert lines[:6] == ["0", "new.example.org", "", "51004", "node-b", "new.example.org"]
    assert lines[6:] == ["https://new.example.org:51005", ""]
    assert all(value not in data for value in ("10.1.0.5", "50010", "old.example.org", "fd00::1"))
    assert r"1\manualaddress=new.example.org" in data
    assert r"1\manualport=51004" in data
    assert "guest-297" in data and "BEGIN CERTIFICATE" in data


def test_explicit_private_route_survives_hostless_start(tmp_path):
    lines, data = _run(
        tmp_path, {**ROUTE, "beagle_stream_client_local_host": "10.8.0.5"}, None,
        'export PVE_THIN_CLIENT_BEAGLE_EGRESS_TYPE=wireguard\n' + RETARGET,
    )
    assert lines[:6] == ["0", "new.example.org", "10.8.0.5", "51004", "node-b", "10.8.0.5"]
    assert data is None


@pytest.mark.parametrize("changes", [
    {"vmid": 101}, {"ok": False}, {"stream_host": "new.example.org\n10.0.0.2"},
    {"beagle_stream_client_local_host": "addr\n50001"}, {"stream_host": "https://new.example.org"},
    {"beagle_stream_client_port": "70000"}, {"current_node": "node\nport"},
    {"beagle_stream_client_port": "-1"}, {"beagle_stream_client_port": ""}, {"stream_host": ""},
])
def test_unusable_migration_response_leaves_pairing_and_runtime_unchanged(tmp_path, changes):
    lines, data = _run(tmp_path, {**ROUTE, **changes})
    assert lines[:5] == ["1", "old.example.org", "10.1.0.5", "50010", "node-a"]
    assert data == OLD


@pytest.mark.parametrize("code, expected", [("403", "2"), ("503", "2"), ("404", "2"), ("000", "1"), ("200", "0")])
def test_authoritative_broker_rejection_is_distinct_from_no_network(tmp_path, code, expected):
    script = r"""
export PVE_THIN_CLIENT_BEAGLE_MANAGER_URL=https://manager.invalid
export PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN=test-endpoint
beagle_stream_client_curl_bin() { printf 'curl_status\n'; }
beagle_curl_tls_args() { :; }
curl_status() { printf '%s' "$code"; }
result=0
fetch_beagle_stream_client_current_session_via_manager "$3" || result=$?
printf '%s\n' "$result"
"""
    assert _run(tmp_path, {}, command="code=" + code + "\n" + script)[0] == [expected]


@pytest.mark.parametrize("name", ["beagle_stream_client_local_host", "stream_local_host", "guest_ip"])
def test_private_route_aliases_replace_old_target(tmp_path, name):
    lines, _ = _run(tmp_path, {**ROUTE, name: "10.8.0.5"})
    assert lines[:5] == ["0", "new.example.org", "10.8.0.5", "51004", "node-b"]


def test_same_desktop_accepts_legacy_empty_port_without_old_private_fallback(tmp_path):
    lines, _ = _run(tmp_path, {**ROUTE, "current_node": "node-a", "stream_host": "old.example.org",
                               "beagle_stream_client_port": ""})
    assert lines[:5] == ["0", "old.example.org", "", "50010", "node-a"]


# Use the actual manager client and registry. Only the network and passage of
# time are simulated, so a failed lease can never probe the old machine.
RECONNECT = r"""
source "$1/beagle_stream_client_runtime_exec.sh"
export PVE_THIN_CLIENT_BEAGLE_MANAGER_URL=https://manager.invalid
export PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN=test-endpoint
export TMPDIR="$(dirname "$2")"
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BROKER_HOST=old.example.org
host=old.example.org
connect_host=10.1.0.5
port=50010
BEAGLE_STREAM_CLIENT_STREAM_LOG="$TMPDIR/stream.log"
beagle_stream_client_curl_bin() { printf 'curl_status\n'; }
beagle_curl_tls_args() { :; }
beagle_log_event() { :; }
beagle_stream_startup_status_start() { :; }
beagle_stream_startup_status_step() { :; }
beagle_stream_startup_status_stop() { :; }
curl_status() {
  local file=""
  while (( $# )); do
    case "$1" in
      --output) file="$2"; shift ;;
      https://manager.invalid/api/v1/session/current?vmid=297) echo fetch >> "$TMPDIR/calls" ;;
    esac
    shift
  done
  local code
  code=$(sed -n "$(wc -l < "$TMPDIR/calls")p" "$TMPDIR/status")
  if [[ "$code" == stale ]]; then
    echo '{"vmid":297,"current_node":"node-a","stream_host":"old.example.org","beagle_stream_client_port":"50010"}' > "$file"
    code=200
  elif [[ "$code" == 200 ]]; then
    cp "$fixture_json" "$file"
  fi
  printf '%s' "${code:-000}"
}
wait_for_stream_server_ready() {
  printf 'probe %s %s\n' "$1" "$2"
  [[ "$1" == new.example.org && "$2" == 51004 ]]
}
fixture_json=$3
sleep() { SECONDS=$((SECONDS + $1)); }
result=0
wait_for_brokered_stream_return 9 || result=$?
printf 'result %s %s %s %s %s\n' "$result" "$host" "$connect_host" "$port" "$PVE_THIN_CLIENT_SESSION_CURRENT_NODE"
"""


def _reconnect(tmp_path, codes, payload=ROUTE):
    (tmp_path / "status").write_text("\n".join(codes) + "\n")
    lines, data = _run(tmp_path, payload, command=RECONNECT)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert not list(tmp_path.glob("tmp.*"))
    return calls, lines, data


@pytest.mark.parametrize("codes", [
    ["200"], ["000", "200"], ["503", "200"], ["409", "503", "200"], ["stale", "200"],
])
def test_retry_refreshes_the_route_while_the_destination_becomes_ready(tmp_path, codes):
    calls, lines, data = _reconnect(tmp_path, codes)
    assert calls == ["fetch"] * len(codes)
    probes = (["probe old.example.org 50010"] if "stale" in codes else []) + ["probe new.example.org 51004"]
    assert lines == [*probes, "result 0 new.example.org new.example.org 51004 node-b"]
    assert "guest-297" in data and "BEGIN CERTIFICATE" in data
    assert "old.example.org" not in data and "50010" not in data


@pytest.mark.parametrize("code", ["401", "403", "404", "410", "302", "200"])
def test_retry_stops_on_a_rejected_lease_or_wrong_desktop(tmp_path, code):
    calls, lines, data = _reconnect(tmp_path, [code, "200"], {**ROUTE, "vmid": 101})
    assert calls == ["fetch"]
    assert lines == ["result 1 old.example.org 10.1.0.5 50010 node-a"]
    assert data == OLD


def test_unreachable_manager_cannot_replay_a_cached_target_or_loop_forever(tmp_path):
    calls, lines, data = _reconnect(tmp_path, ["000"] * 20)
    assert 1 < len(calls) <= 6
    assert lines == ["result 1 old.example.org 10.1.0.5 50010 node-a"]
    assert data == OLD


@pytest.mark.parametrize("name, custom, expected", [
    ("old.example.org", "false", "new.example.org"),
    ("old.example.org", "true", "old.example.org"),
    ("My desktop", "false", "My desktop"),
    ("My desktop", "true", "My desktop"),
])
def test_refresh_preserves_desktop_labels_but_replaces_generated_names(tmp_path, name, custom, expected):
    config = OLD.replace("[hosts]\n", f"[hosts]\n1\\customname={custom}\n1\\hostname={name}\n")
    _, data = _run(tmp_path, ROUTE, config=config)
    assert f"1\\hostname={expected}\n" in data
    assert f"1\\customname={custom}\n" in data


@pytest.mark.parametrize("manual, local, port, authorized, valid", [
    ("new.example.org", "10.44.0.5", "51004", True, True),
    ("new.example.org", "new.example.org", "51004", True, True),
    ("new.example.org", "10.44.0.5", "51004", False, False),
    ("old.example.org", "10.44.0.5", "51004", True, False),
    ("10.44.0.5", "10.44.0.5", "51004", True, False),
    ("new.example.org", "10.1.0.5", "51004", True, False),
    ("new.example.org", "10.44.0.5", "50100", True, False),
    ("new.example.org", "new.example.org", "47984", True, False),
])
def test_native_client_can_store_broker_approved_local_ip_only_as_local_address(
    tmp_path, manual, local, port, authorized, valid,
):
    # The native receiver saves the guest's LocalIP from serverinfo alongside
    # the broker's reachable manual address after decoding the first frames.
    config = f"""[hosts]
1\\uuid=guest-297
1\\srvcert=@ByteArray(-----BEGIN CERTIFICATE-----mock)
1\\manualaddress={manual}
1\\manualport=51004
1\\localaddress={local}
1\\localport={port}
size=1
"""
    command = r"""
load_beagle_stream_client_session_route "$3"
export PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_UNIQUEID=guest-297
"""
    if not authorized:
        command += "unset PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BROKER_HOST\n"
    command += 'if beagle_stream_client_host_configured; then echo ready; else echo invalid; fi\n'
    lines, data = _run(tmp_path, {**ROUTE, "beagle_stream_client_local_host": "10.44.0.5"}, config, command)
    assert lines == ["ready" if valid else "invalid"]
    assert data == config
