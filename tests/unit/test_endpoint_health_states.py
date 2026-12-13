"""A missing runtime, a failed connection and an update are independent conditions."""

import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
SBIN = ROOT / "beagle-os/overlay/usr/local/sbin"
RUNTIME = ROOT / "thin-client-assistant/runtime"
sys.path.insert(0, str(ROOT / "beagle-host"))
sys.path.insert(0, str(ROOT / "beagle-host/services"))
from endpoint_report import EndpointReportService


@pytest.fixture
def updater(tmp_path, monkeypatch):
    namespace = runpy.run_path(str(SBIN / "beagle-update-client"))
    env = namespace["update_status"].__globals__
    monkeypatch.setitem(env, "ensure_dirs", lambda: None)
    monkeypatch.setitem(env, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setitem(env, "STAGED_MANIFEST_FILE", tmp_path / "stage.json")
    return env


@pytest.mark.parametrize("state", [
    "current", "idle", "disabled", "downloading", "staged", "deferred",
    "reboot-required", "rollback-reboot-required",
])
def test_local_runtime_health_never_changes_update_progress_or_errors(updater, state):
    before = dict(state=state, current_slot="a", staged_slot="b", last_error="bad payload SHA256",
                  pending_confirm=state.endswith("reboot-required"), last_error_at="2026-03-01T04:30:00Z")
    updater["update_status"](**before)
    reason = "beagle-stream-client binary missing"
    failed = updater["mark_health_failure"](reason)
    assert all(failed[key] == value for key, value in before.items())
    assert failed["health_failure"] and failed["rollback_recommended"]
    assert failed["health_error"] == reason
    ok = updater["clear_health_failure"]()
    assert all(ok[key] == value for key, value in before.items())
    assert not ok["health_failure"] and not ok["rollback_recommended"] and not ok["health_error"]
    assert json.loads(updater["STATUS_FILE"].read_text()) == ok


def test_success_does_not_clear_an_update_error_without_a_previous_runtime_failure(updater):
    updater["update_status"](state="deferred", last_error="cannot stage on tmpfs")
    assert updater["clear_health_failure"]()["last_error"] == "cannot stage on tmpfs"


@pytest.mark.parametrize("mismatch", ["", "installed_slot", "project_version", "payload_sha256", "missing"])
def test_clear_old_failure_recovers_only_a_matching_staged_update(updater, mismatch):
    updater["update_status"](
        state="health-failed", last_error="beagle-stream-client target unreachable;secure egress not ready",
        health_failure=True, rollback_recommended=True, current_slot="a", staged_slot="b",
        staged_version="8.3.23", next_slot="b", payload_sha256="b" * 64, available=True,
    )
    manifest = dict(installed_slot="b", project_version="8.3.23", payload_sha256="b" * 64)
    if mismatch:
        manifest[mismatch] = "a"
    if mismatch != "missing":
        updater["STAGED_MANIFEST_FILE"].write_text(json.dumps(manifest))
    result = updater["clear_health_failure"]()
    assert result["state"] == ("idle" if mismatch else "staged")
    assert not result["last_error"] and not result["rollback_recommended"]


@pytest.mark.parametrize("previous,state", [("a", "reboot-required"), ("b", "rollback-reboot-required")])
def test_legacy_repair_respects_pending_boot(updater, previous, state):
    updater["update_status"](state="health-failed", current_slot="a", next_slot="b", previous_slot=previous,
                             pending_confirm=True, pending_reboot=True, health_failure=True,
                             last_error="beagle-stream-client binary missing")
    result = updater["clear_health_failure"]()
    assert result["state"] == state and result["pending_confirm"] and result["pending_reboot"]
    assert result["last_error"] == ""


def test_unrelated_error_after_a_legacy_health_failure_is_retained(updater):
    updater["update_status"](state="health-failed", health_failure=True, last_error="payload digest mismatch")
    assert updater["clear_health_failure"]()["last_error"] == "payload digest mismatch"


@pytest.fixture
def summarize():
    service = EndpointReportService(endpoints_dir=lambda: None, load_json_file=lambda *a: None,
                                    timestamp_age_seconds=lambda _: 0)
    return service.summarize


@pytest.mark.parametrize("reasons,repair", [
    ("beagle-stream-client target unreachable;beagle-stream-server api unreachable", False),
    ("secure egress not ready", False),
    ("beagle-stream-client binary missing;secure egress not ready", True),
    ("client library missing", True),
    ("", True),
])
def test_old_reports_reclassify_only_known_network_failures(summarize, reasons, repair):
    report = summarize({"update": dict(state="health-failed", last_error=reasons, health_failure=True,
                                        rollback_recommended=True)})
    assert report["update_health_failure"] is repair and report["update_rollback_recommended"] is repair
    if not repair:
        assert report["update_state"] != "health-failed"
        assert not report["update_last_error"]
        assert report["connectivity_issues"] == reasons.split(";")


def test_update_and_stream_diagnostics_survive_endpoint_summary(summarize):
    report = summarize({"health": {"connectivity_issues": "secure egress not ready"},
                        "update": dict(state="staged", last_error="payload damaged", health_failure=True,
                                       health_error="beagle-stream binary missing", rollback_recommended=True)})
    assert report["update_state"] == "staged"
    assert report["update_last_error"] == "payload damaged"
    assert report["update_health_error"] == "beagle-stream binary missing"
    assert report["connectivity_issues"] == ["secure egress not ready"]
    assert report["update_rollback_recommended"] is True


def run_healthcheck(folder, port, *, installed=True, broker="", egress=False, api=False, mode="BEAGLE_STREAM_CLIENT",
                    owner="", getty_path=""):
    """Run the shipped check and its runtime helpers against local test doubles."""
    import shutil

    folder.mkdir()
    tools = folder / "bin"
    tools.mkdir()

    def executable(name, body):
        path = tools / name
        path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
        path.chmod(0o755)
        return path

    for command in ["python3", "tr", "sed", "awk", "head", "date", "install", "mktemp", "cp",
                    "grep", "rm", "mv", "chmod", "cut", "timeout", "base64", "cat"]:
        (tools / command).symlink_to(shutil.which(command))
    for command in ["hostname", "ip", "systemd-detect-virt", "xrandr"]:
        executable(command, "echo test")
    executable("systemctl", SYSTEMCTL)
    # ICMP never answers, even for the working stream listener.
    executable("ping", "exit 1")
    if installed:
        executable("beagle-stream-client", "exit 0")
        executable("beagle-stream", "exit 0")
    update = executable("beagle-update-client", 'echo "$@" > "$TESTDIR/result"')
    executable("curl", r'''
printf '%s\n' "$*" >> "$TESTDIR/requests"
case "$*" in
  *api.ipify.org*) exit 1 ;;
  *session/current*)
    if [[ "$BROKER" == reject ]]; then echo 403; exit 22; fi
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --output) dest=$2; shift ;;
        --header) grep -Fxq 'Authorization: Bearer qa-private' "${2#@}"; shift ;;
      esac
      shift
    done
    cat "$TESTDIR/route" > "$dest"
    printf '200';;
  */api/apps*) [[ "$API" == 1 ]];;
  *) exit 99 ;;
esac
''')
    (folder / "common.sh").write_text(r'''
source "$RUNTIME_SCRIPT_DIR/runtime_beagle_state.sh"
runtime_resolve_helper_path() { printf '%s/%s\n' "$RUNTIME_SCRIPT_DIR" "$1"; }
render_template() { printf '%s\n' "$1"; }
cmdline_var() { true; }
beagle_curl_tls_args() { true; }
load_runtime_config() { true; }
''')
    (folder / "route").write_text(json.dumps({
        "ok": True, "vmid": 297 if broker == "wrong-vm" else 296, "stream_host": "127.0.0.1",
        "beagle_stream_client_port": port, "current_node": "b",
    }))
    if broker:
        (folder / "enrollment.conf").write_text(
            "control_plane=https://manager.invalid\nenrollment_token=qa-private\ndevice_id=mock\npool_id=pool1\n"
        )
    script = (SBIN / "beagle-healthcheck").read_text()
    for path, target in [
        ("/var/lib/beagle-os", folder / "state"), ("/var/log/beagle-os", folder / "log"),
        ("/etc/beagle-os/endpoint.env", folder / "endpoint.env"),
        ("/usr/local/lib/pve-thin-client/runtime/common.sh", folder / "common.sh"),
        ("/etc/beagle/enrollment.conf", folder / "enrollment.conf"),
        ("/usr/local/sbin/beagle-update-client", update),
    ]:
        script = script.replace(path, str(target))
    completed = subprocess.run(["/bin/bash", "-s"], input=script, text=True, capture_output=True,
        cwd=folder, timeout=15, env={
            "PATH": str(tools), "TESTDIR": str(folder), "HOME": str(folder), "TMPDIR": str(folder),
            "RUNTIME_SCRIPT_DIR": str(RUNTIME), "PVE_THIN_CLIENT_MODE": mode,
            "BEAGLE_STREAM_ENROLLMENT_CONF": str(folder / "enrollment.conf"),
            "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_HOST": "" if broker else "127.0.0.1",
            "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PORT": "4" if broker else str(port),
            "PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_API_URL": "https://127.0.0.1:47990",
            "PVE_THIN_CLIENT_CONNECTION_METHOD": "broker" if broker else "direct",
            "PVE_THIN_CLIENT_BEAGLE_MANAGER_URL": "https://manager.invalid",
            "PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN": "qa-private", "PVE_THIN_CLIENT_BEAGLE_VMID": "296",
            "PVE_THIN_CLIENT_BEAGLE_EGRESS_MODE": "secure" if egress else "direct",
            "BROKER": broker, "API": str(int(api)), "OWNER": owner, "GETTY_PATH": getty_path,
        })
    assert completed.returncode == 0, completed.stderr
    health = (folder / "state/health.status").read_text()
    assert health == (folder / "log/health.status").read_text()
    requests = (folder / "requests").read_text()
    assert "qa-private" not in completed.stdout + completed.stderr + health + requests
    return (folder / "result").read_text().strip(), dict(line.split("=", 1) for line in health.splitlines()), requests


def test_tcp_and_api_failures_do_not_recommend_repair_or_depend_on_icmp(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        outcome, health, _ = run_healthcheck(tmp_path / "online", port, api=True)
        assert outcome == "clear-health-failed"
        assert health["beagle_stream_client_target_reachable"] == "1"
        assert not health["connectivity_issues"]

    outcome, health, _ = run_healthcheck(tmp_path / "lost", port, egress=True)
    assert outcome == "clear-health-failed"
    assert health["beagle_stream_client_target_reachable"] == "0"
    assert set(health["connectivity_issues"].split(";")) == {
        "beagle-stream-client target unreachable", "beagle-stream-server api unreachable", "secure egress not ready",
    }
    outcome, health, _ = run_healthcheck(tmp_path / "damaged", port, installed=False)
    assert outcome == "mark-health-failed --reason beagle-stream-client binary missing"
    assert "target unreachable" in health["connectivity_issues"]


@pytest.mark.parametrize("broker", ["approved", "wrong-vm", "reject"])
def test_periodic_broker_health_uses_the_bound_session_without_allocating_or_retargeting(tmp_path, broker):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        result, health, requests = run_healthcheck(tmp_path / "broker", listener.getsockname()[1],
                                                   broker=broker, api=True)
    assert result == "clear-health-failed"
    assert "/streams/allocate" not in requests and "/session/current?vmid=296" in requests
    if broker == "approved":
        assert health["broker_allocation_reachable"] == "1"
        assert health["beagle_stream_client_target_reachable"] == "1"
        assert not health["connectivity_issues"]
    else:
        assert health["broker_allocation_reachable"] == "0"
        assert "broker session unreachable" in health["connectivity_issues"]
        assert "/api/apps" not in requests


@pytest.mark.parametrize("mode", ["KIOSK", "GFN"])
def test_non_streaming_modes_do_not_need_a_stream_client(tmp_path, mode):
    result, health, requests = run_healthcheck(tmp_path / "other", 4, installed=False, mode=mode)
    assert result == "clear-health-failed"
    assert not health["connectivity_issues"]
    assert "/api/apps" not in requests


GETTY = "getty@tty1.service"
TTY_LOGIN = "/usr/local/bin/pve-thin-client-tty-login"
SYSTEMCTL = r'''
case "$1" in
  show) echo "{ path=$GETTY_PATH ; argv[]=$GETTY_PATH tty1 ; }" ;;
  is-active)
    if [[ "${!#}" == "$OWNER" ]]; then echo active; exit 0; fi
    echo inactive; exit 3 ;;
  restart)
    echo "${!#}" >> "$TESTDIR/restarts"
    [[ "${!#}" == "$OWNER" && "${FAIL_RESTART:-0}" == 0 ]] ;;
  *) exit 99 ;;
esac
'''


@pytest.mark.parametrize("unit, path, expected", [
    (GETTY, TTY_LOGIN, "active"),
    (GETTY, "/sbin/agetty", "inactive"),
    (GETTY, TTY_LOGIN + "-other", "inactive"),
    ("", TTY_LOGIN, "inactive"),
    ("beagle-autologin.service", "", "active"),
    ("pve-thin-client-autologin.service", "", "active"),
    ("beagle-kiosk.service", "", "active"),
])
def test_healthcheck_reports_the_actual_session_owner(tmp_path, unit, path, expected):
    _, health, _ = run_healthcheck(tmp_path / "tc", 9, owner=unit, getty_path=path)
    assert health["autologin_state"] == expected


@pytest.mark.parametrize("owner, path, failed, attempted", [
    (GETTY, TTY_LOGIN, False, [GETTY]),
    (GETTY, TTY_LOGIN, True, [GETTY]),
    (GETTY, "/sbin/agetty", False, []),
    ("beagle-kiosk.service", "", False, ["beagle-kiosk.service"]),
    ("beagle-autologin.service", "", False, ["beagle-autologin.service"]),
    ("pve-thin-client-autologin.service", "", False, ["pve-thin-client-autologin.service"]),
    ("display-manager.service", "", False, ["display-manager.service"]),
    ("", "", False, []),
])
def test_launcher_action_restarts_only_the_current_session(tmp_path, owner, path, failed, attempted):
    folder = tmp_path / "tc"
    run_healthcheck(folder, 9, owner=owner, getty_path=path)
    script = (SBIN / "beagle-endpoint-dispatch").read_text()
    function = script.split("restart_launcher_session() {", 1)[1].split("\n}", 1)[0]
    run = subprocess.run(
        ["/bin/bash", "-ec", 'source "$RUNTIME_SCRIPT_DIR/runtime_beagle_state.sh"\n'
         + "restart_launcher_session() {" + function + "\n}\nrestart_launcher_session"],
        cwd=folder, env={
            "PATH": str(folder / "bin"), "TESTDIR": str(folder), "RUNTIME_SCRIPT_DIR": str(RUNTIME),
            "OWNER": owner, "GETTY_PATH": path, "FAIL_RESTART": str(int(failed)),
        }, capture_output=True, timeout=5, check=False,
    )
    recorded = folder / "restarts"
    assert (recorded.read_text().splitlines() if recorded.exists() else []) == attempted
    assert (run.returncode == 0) == (bool(attempted) and not failed)


@pytest.mark.parametrize("command, calls, previous, expected", [
    ("report", ["check-in"], "", ""),
    ("dispatch", ["actions/pull", "actions/result", "support-bundles/upload", "actions/result"], "", "ok"),
    ("dispatch", ["actions/pull"], "skipped-streaming", "ready"),
    ("dispatch", ["actions/pull"], "skipped", "ready"),
    ("dispatch", ["actions/pull"], "pull-error", "ready"),
    ("dispatch", ["actions/pull"], "ok", "ok"),
    ("dispatch", ["actions/pull"], "error", "error"),
])
def test_endpoint_transfers_keep_the_header_out_of_process_arguments(tmp_path, command, calls, previous, expected):
    folder = tmp_path / "tc"
    run_healthcheck(folder, 9)
    status = folder / "state" / "endpoint-action.status"
    if previous:
        status.write_text(f"status={previous}\n")
        (folder / "empty").touch()
    tools = folder / "bin"
    (tools / "curl").write_text(r'''#!/bin/bash
set -eu
echo "$*" >>"$TESTDIR/argv"
url="${!#}"
route=${url#*/api/v1/endpoints/}
echo "${route%%\?*}" >>"$TESTDIR/routes"
[[ "$*" == *"--header @-"* ]]
IFS= read -r line
[[ "$line" == "Authorization: Bearer qa-private" ]]
dest=/dev/null
while (( $# )); do
    case "$1" in
      --output) dest=$2; shift ;;
      --data|--data-binary) test -s "${2#@}"; shift ;;
    esac
    shift
done
case "$route" in
  check-in) echo '{"stored_at":"now"}' >"$dest"; echo 200 ;;
  actions/pull)
    if [[ -f "$TESTDIR/empty" ]]; then echo '{"actions":[]}' >"$dest"; echo 200; exit; fi
    echo '{"actions":[{"action":"healthcheck","action_id":"a"},{"action":"support-bundle","action_id":"b"}]}' >"$dest"
    echo 200 ;;
  support-bundles/upload*) echo '{"bundle_id":"abc","stored_path":"a","download_path":"b","size":8}' >"$dest";echo 201 ;;
  actions/result) echo 200 ;;
  *) exit 99 ;;
esac
''')
    for name in ("beagle-healthcheck", "beagle-support-bundle", "beagle-usbctl.sh"):
        path = tools / name
        path.write_text("#!/bin/sh\necho \"$TESTDIR/bundle.tar.gz\"\n")
        path.chmod(0o755)
    (folder / "bundle.tar.gz").write_bytes(b"testdata")
    script = (SBIN / f"beagle-endpoint-{command}").read_text()
    for path, target in [
        ("/var/lib/beagle-os", folder / "state"), ("/var/log/beagle-os", folder / "log"),
        ("/var/lib/pve-thin-client", folder / "live"), ("/run/user/", f"{folder}/run/"),
        ("/etc/beagle-os", folder / "etc"),
        ("/usr/local/lib/pve-thin-client/runtime/common.sh", folder / "common.sh"),
        ("/usr/local/lib/pve-thin-client/runtime/beagle-usbctl.sh", tools / "beagle-usbctl.sh"),
        ("/usr/local/sbin/", f"{tools}/"),
    ]:
        script = script.replace(path, str(target))
    completed = subprocess.run(["/bin/bash", "-s"], input=script, text=True, capture_output=True,
        cwd=folder, timeout=15, env={
            "PATH": str(tools), "TESTDIR": str(folder), "HOME": str(folder), "TMPDIR": str(folder),
            "RUNTIME_SCRIPT_DIR": str(RUNTIME), "BEAGLE_ENDPOINT_MANAGER_URL": "https://manager.invalid",
            "BEAGLE_ENDPOINT_MANAGER_TOKEN": "qa-private", "BEAGLE_ENDPOINT_BEAGLE_VMID": "296",
            "BEAGLE_ENDPOINT_BEAGLE_NODE": "node-a",
        }, check=False)
    assert completed.returncode == 0, completed.stderr
    assert "qa-private" not in (folder / "argv").read_text() + completed.stdout + completed.stderr
    assert (folder / "routes").read_text().splitlines() == calls
    if expected:
        assert f"status={expected}" in status.read_text().splitlines()
    assert not list(folder.glob("tmp.*"))
