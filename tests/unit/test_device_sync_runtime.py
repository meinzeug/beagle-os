from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
SCRIPT = ROOT_DIR / "thin-client-assistant" / "runtime" / "device_sync.sh"


def _write_stub(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_apply_runtime_sync_response_sets_lock_wipe_and_policy(tmp_path: Path) -> None:
    response = tmp_path / "sync.json"
    state_dir = tmp_path / "state"
    response.write_text(
        json.dumps(
            {
                "commands": {"lock_screen": True, "wipe_pending": True},
                "policy": {"policy_id": "corp", "screen_lock_timeout_seconds": 300},
            }
        ),
        encoding="utf-8",
    )

    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        f"apply_runtime_sync_response {response}\n"
    )
    subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), check=True)

    assert (state_dir / "device.locked").exists()
    assert (state_dir / "device.wipe-pending").exists()
    policy = json.loads((state_dir / "device-policy.json").read_text(encoding="utf-8"))
    assert policy["policy_id"] == "corp"


def test_apply_runtime_sync_response_writes_stream_profile_env(tmp_path: Path) -> None:
    response = tmp_path / "sync.json"
    state_dir = tmp_path / "state"
    response.write_text(
        json.dumps(
            {
                "commands": {"restart_stream": True},
                "policy": {
                    "stream_profile": {
                        "preset": "auto",
                        "resolution": "auto",
                        "fps": "auto",
                        "bitrate": "auto",
                        "packet_size": "auto",
                        "video_codec": "H.264",
                        "video_decoder": "auto",
                        "audio_config": "stereo",
                        "frame_pacing": "auto",
                        "vsync": "auto",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        f"apply_runtime_sync_response {response}\n"
    )
    subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), check=True)

    profile_env = (state_dir / "stream-profile.env").read_text(encoding="utf-8")
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET='auto'" in profile_env
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION='auto'" in profile_env
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS='auto'" in profile_env
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE='auto'" in profile_env
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING='auto'" in profile_env
    assert "BEAGLE_NETBRIDGE_STREAM_PROFILE" not in profile_env
    assert not (state_dir / "stream-profile.restart").exists()


def test_runtime_device_sync_payload_reports_local_netbridge_stream_profile(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    _write_stub(bindir / "nproc", "#!/usr/bin/env bash\nprintf '4\\n'\n")
    _write_stub(bindir / "pgrep", "#!/usr/bin/env bash\nexit 1\n")

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "stream-profile.env").write_text(
        "BEAGLE_NETBRIDGE_STREAM_PROFILE=smooth\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET=smooth\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION=1920x1080\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=60\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=32000\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE=1360\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_CODEC=H.264\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_DECODER=auto\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG=stereo\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING=0\n"
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC=0\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        "runtime_device_sync_payload endpoint-001 thin-01 wg-beagle 0 ''\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)
    payload = json.loads(result.stdout)
    profile = payload["reports"]["runtime"]["stream"]["profile"]
    assert profile["preset"] == "smooth"
    assert profile["source"] == "thinclient_netbridge"
    assert profile["local_override"] is True
    assert profile["updated_by"] == "thinclient-netbridge"
    assert profile["bitrate"] == 32000


def test_apply_runtime_sync_response_persists_update_targets_and_markers(tmp_path: Path) -> None:
    response = tmp_path / "sync.json"
    state_dir = tmp_path / "state"
    response.write_text(
        json.dumps(
            {
                "commands": {"install_update": True, "install_sys_update": True},
                "updates": {
                    "beagle_os": {
                        "auto_update": False,
                        "channel": "rolling",
                        "behavior": "auto",
                        "target_version": "v8.4.0",
                        "status": "installing",
                        "install_requested": True,
                    },
                    "system": {
                        "auto_update": True,
                        "target": "security",
                        "status": "installing",
                        "install_requested": True,
                    },
                    "logging": {
                        "enabled": False,
                        "retention_seconds": 43200,
                    },
                },
                "policy": {},
            }
        ),
        encoding="utf-8",
    )

    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        f"apply_runtime_sync_response {response}\n"
    )
    subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), check=True)

    updates = json.loads((state_dir / "device-updates.json").read_text(encoding="utf-8"))
    assert updates["beagle_os"]["target_version"] == "v8.4.0"
    update_env = (state_dir / "device-updates.env").read_text(encoding="utf-8")
    assert "PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED='0'" in update_env
    assert "PVE_THIN_CLIENT_BEAGLE_UPDATE_CHANNEL='rolling'" in update_env
    assert "PVE_THIN_CLIENT_BEAGLE_UPDATE_BEHAVIOR='auto'" in update_env
    assert "PVE_THIN_CLIENT_BEAGLE_UPDATE_VERSION_PIN='v8.4.0'" in update_env
    assert "PVE_THIN_CLIENT_SYSTEM_UPDATE_ENABLED='1'" in update_env
    assert "PVE_THIN_CLIENT_SYSTEM_UPDATE_TARGET='security'" in update_env
    assert "PVE_THIN_CLIENT_BEAGLE_LOG_CAPTURE_ENABLED='0'" in update_env
    assert "PVE_THIN_CLIENT_BEAGLE_LOG_RETENTION_SECONDS='43200'" in update_env
    assert (state_dir / "beagle-os-update.requested").read_text(encoding="utf-8").strip() == "v8.4.0"
    assert (state_dir / "system-update.requested").read_text(encoding="utf-8").strip() == "security"


def test_runtime_device_sync_payload_respects_log_capture_flag_from_update_env(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    _write_stub(
        bindir / "nproc",
        "#!/usr/bin/env bash\nprintf '4\\n'\n",
    )

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "device-updates.env").write_text(
        "export PVE_THIN_CLIENT_BEAGLE_LOG_CAPTURE_ENABLED='0'\n",
        encoding="utf-8",
    )
    (state_dir / "runtime-trace.log").write_text("trace-entry\n", encoding="utf-8")
    (state_dir / "runtime-heartbeat.status").write_text("heartbeat-entry\n", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        "runtime_device_sync_payload endpoint-001 thin-01 wg-beagle 0 ''\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)
    payload = json.loads(result.stdout)

    assert payload["logs"]["entries"] == []


def test_runtime_device_sync_payload_marks_wireguard_state(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    _write_stub(
        bindir / "nproc",
        "#!/usr/bin/env bash\nprintf '4\\n'\n",
    )

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    cmd = (
        f"source {SCRIPT}\n"
        "runtime_device_sync_payload endpoint-001 thin-01 wg-beagle 1 10.88.0.10/32\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)
    payload = json.loads(result.stdout)
    assert payload["device_id"] == "endpoint-001"
    assert payload["vpn"]["active"] is True
    assert payload["vpn"]["assigned_ip"] == "10.88.0.10/32"
    assert "uptime_hours" in payload["metrics"]
    assert "reboot_count_7d" in payload["metrics"]
    assert "cpu_temp_c" in payload["metrics"]
    assert "network_errors" in payload["metrics"]


def test_runtime_device_sync_payload_includes_wipe_report(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    _write_stub(
        bindir / "nproc",
        "#!/usr/bin/env bash\nprintf '4\\n'\n",
    )

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "device-wipe-report.json").write_text(
        json.dumps({"status": "completed", "artifacts_removed": 2}),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        "runtime_device_sync_payload endpoint-001 thin-01 wg-beagle 0 ''\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)
    payload = json.loads(result.stdout)
    assert payload["reports"]["wipe"]["status"] == "completed"
    assert payload["reports"]["wipe"]["artifacts_removed"] == 2


def test_runtime_device_sync_payload_includes_runtime_report(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    _write_stub(
        bindir / "nproc",
        "#!/usr/bin/env bash\nprintf '4\\n'\n",
    )

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "device.locked").write_text("locked\n", encoding="utf-8")
    (state_dir / "device-lock-screen.marker").write_text("active\n", encoding="utf-8")
    (state_dir / "device-lock-screen.pid").write_text("1234\n", encoding="utf-8")
    (state_dir / "device-lock-screen.env").write_text(
        "BEAGLE_LOCK_SCREEN_RUNTIME_BACKEND=zenity\n"
        "BEAGLE_LOCK_SCREEN_RUNTIME_SESSION_TYPE=x11\n"
        "BEAGLE_LOCK_SCREEN_RUNTIME_DISPLAYS=:0,:1\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        "runtime_device_sync_payload endpoint-001 thin-01 wg-beagle 0 ''\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)
    payload = json.loads(result.stdout)
    runtime_report = payload["reports"]["runtime"]
    assert runtime_report["lock_active"] is True
    assert runtime_report["lock_marker_present"] is True
    assert runtime_report["lock_watcher_pid_present"] is True
    assert runtime_report["lock_screen_backend"] == "zenity"
    assert runtime_report["session_type"] == "x11"
    assert runtime_report["x11_displays"] == [":0", ":1"]


def test_runtime_device_sync_payload_includes_log_bundle(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    _write_stub(
        bindir / "nproc",
        "#!/usr/bin/env bash\nprintf '4\\n'\n",
    )
    _write_stub(
        bindir / "journalctl",
        "#!/usr/bin/env bash\n"
        "[[ \" $* \" == *' -n 60 '* ]] || exit 1\n"
        "echo '2026-04-28T06:05:00Z thinclient beagle-runtime-heartbeat: bounded test entry'\n",
    )

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "runtime-heartbeat.status").write_text(
        "timestamp='2026-04-28T06:05:00Z'\nstreaming='1'\n",
        encoding="utf-8",
    )
    (state_dir / "runtime-trace.log").write_text(
        "[2026-04-28T06:05:00Z] phase=heartbeat xorg=1\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    cmd = (
        f"source {SCRIPT}\n"
        f"export BEAGLE_STATE_DIR={state_dir}\n"
        "runtime_device_sync_payload endpoint-001 thin-01 wg-beagle 0 ''\n"
    )
    result = subprocess.run(["bash", "-c", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)
    payload = json.loads(result.stdout)
    logs = payload["logs"]
    assert logs["captured_at"]
    assert any(entry["source"] == "runtime-heartbeat.status" for entry in logs["entries"])
    assert any(entry["source"] == "runtime-trace.log" for entry in logs["entries"])
    journal = {entry["source"]: entry["content"] for entry in logs["entries"] if entry["source"].startswith("journal:")}
    assert set(journal) == {"journal:beagle-runtime", "journal:kernel", "journal:warnings"}
    assert all("bounded test entry" in content for content in journal.values())


def test_pending_setup_retries_after_first_preparation_with_backoff(tmp_path: Path) -> None:
    script = r'''
set -euo pipefail
source "$1"
marker="$TEST_STATE/retry"
runtime_boot_id() { printf '%s\n' test-boot; }
systemctl() { printf '%s\n' "$*" >> "$TEST_STATE/jobs"; }
pgrep() { return "${RECEIVING:-1}"; }
beagle_state_dir() { printf '%s\n' "$TEST_STATE"; }
PVE_THIN_CLIENT_BEAGLE_ENROLLMENT_TOKEN=one-time
retry_pending_device_setup "$marker"
[[ ! -e "$marker" ]]
printf 'boot_id=test-boot\nstate=ready\n' > "$TEST_STATE/prepare-runtime-state.env"
RECEIVING=0 retry_pending_device_setup "$marker"
[[ ! -e "$marker" ]]
retry_pending_device_setup "$marker"
retry_pending_device_setup "$marker"
[[ "$(wc -l < "$TEST_STATE/jobs")" -eq 1 ]]
grep -Fxq 'start --no-block beagle-thin-client-prepare.service' "$TEST_STATE/jobs"
printf '0\n' > "$marker"
unset PVE_THIN_CLIENT_BEAGLE_ENROLLMENT_TOKEN
PVE_THIN_CLIENT_BEAGLE_EGRESS_MODE=direct
retry_pending_device_setup "$marker"
[[ "$(wc -l < "$TEST_STATE/jobs")" -eq 1 ]]
PVE_THIN_CLIENT_BEAGLE_EGRESS_MODE=full
PVE_THIN_CLIENT_BEAGLE_EGRESS_TYPE=wireguard
PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN=bound
PVE_THIN_CLIENT_BEAGLE_EGRESS_INTERFACE=wg-acceptance
retry_pending_device_setup "$marker"
[[ "$(wc -l < "$TEST_STATE/jobs")" -eq 2 ]]
'''
    subprocess.run(["bash", "-c", script, "--", str(SCRIPT)], check=True,
                   env={**os.environ, "TEST_STATE": str(tmp_path)})


def test_invalid_sync_keeps_device_state_and_returns_an_error(tmp_path: Path) -> None:
    response = tmp_path / "sync.json"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    original = {
        "device.locked": "locked\n",
        "device.wipe-pending": "wipe_pending\n",
        "device-policy.json": '{"policy_id": "previous"}',
        "stream-profile.env": "previous",
        "device-updates.env": "updates",
    }
    for name, value in original.items():
        (state_dir / name).write_text(value, encoding="utf-8")
    valid = {"commands": {"lock_screen": False}, "policy": {}}
    for data in (
        "garbage",
        "null",
        '{"ok": true}',
        json.dumps({**valid, "ok": False}),
        json.dumps({**valid, "commands": None}),
        json.dumps({**valid, "commands": {"wipe_pending": "false"}}),
        json.dumps({**valid, "updates": {"logging": "true"}}),
        json.dumps({**valid, "policy": {"stream_profile": ["broken"]}}),
    ):
        response.write_text(data, encoding="utf-8")
        check = subprocess.run(
            ["bash", "-c", 'source "$1"; if apply_runtime_sync_response "$2"; then exit 0; else exit 1; fi',
             "test", str(SCRIPT), str(response)],
            env={**os.environ, "BEAGLE_STATE_DIR": str(state_dir)},
            capture_output=True, text=True, timeout=10, check=False,
        )
        assert check.returncode == 1
        assert "Traceback" not in check.stderr
        assert {file.name: file.read_text(encoding="utf-8") for file in state_dir.iterdir()} == original


def test_sync_accepts_explicit_unlock_without_resetting_unrelated_commands(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    for name in ("device.locked", "device.wipe-pending"):
        (state / name).touch()
    response = tmp_path / "sync.json"
    response.write_text('{"commands":{"lock_screen":false},"policy":{}}', encoding="utf-8")
    subprocess.run(
        ["bash", "-c", 'source "$1"; apply_runtime_sync_response "$2"', "test", str(SCRIPT), str(response)],
        env={**os.environ, "BEAGLE_STATE_DIR": str(state)}, timeout=10, check=True,
    )
    assert not (state / "device.locked").exists()
    assert (state / "device.wipe-pending").exists()


def test_boot_post_is_short_and_preserves_policy_until_heartbeat_succeeds(tmp_path: Path) -> None:
    curl = tmp_path / "fake-curl"
    _write_stub(curl, r'''#!/bin/bash
while (($#)); do
    case "$1" in
      --connect-timeout) connect=$2; shift ;;
      --max-time) total=$2; shift ;;
      --output) response=$2; shift ;;
    esac
    shift
done
printf '%s %s\n' "$connect" "$total" >> "$TEST_TIMES"
if [[ "$total" == 6 ]]; then
    printf 000
    exit 28
fi
printf '%s' '{"commands":{"lock_screen":false,"wipe_pending":false},"policy":{}}' > "$response"
printf 200
''')
    state = tmp_path / "state"
    state.mkdir()
    (state / "device.locked").touch()
    commands = r'''
set -eu
source "$1"
PVE_THIN_CLIENT_BEAGLE_MANAGER_URL=https://manager.invalid/beagle-api
PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN=test
runtime_device_id() { echo qa; }
runtime_endpoint_hostname() { echo guest; }
runtime_record_boot_occurrence() { :; }
runtime_wireguard_active() { return 1; }
runtime_device_sync_payload() { echo '{}'; }
runtime_curl_bin() { echo "$TEST_CURL"; }
beagle_curl_tls_args() { :; }
beagle_log_event() { :; }
retry_pending_device_setup() { :; }
if sync_device_runtime_state prepare; then exit 90; fi
test -e "$BEAGLE_STATE_DIR/device.locked"
sync_device_runtime_state
test ! -e "$BEAGLE_STATE_DIR/device.locked"
'''
    env = {**os.environ, "BEAGLE_STATE_DIR": str(state), "TEST_TIMES": str(tmp_path / "times"),
           "TEST_CURL": str(curl)}
    subprocess.run(["bash", "-c", commands, "_", str(SCRIPT)], cwd=tmp_path, env=env, check=True, timeout=15)
    assert (tmp_path / "times").read_text().splitlines() == ["3 6", "8 25"]


def test_preparation_does_not_race_the_heartbeat():
    heartbeat = SCRIPT.parents[1] / "live-build/config/includes.chroot/etc/systemd/system/beagle-runtime-heartbeat.service"
    after = next(line for line in heartbeat.read_text().splitlines() if line.startswith("After="))
    assert "beagle-thin-client-prepare.service" in after.split("=", 1)[1].split()
    assert "sync_device_runtime_state prepare ||" in SCRIPT.with_name("prepare-runtime.sh").read_text()
