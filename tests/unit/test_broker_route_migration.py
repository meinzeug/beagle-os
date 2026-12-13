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
