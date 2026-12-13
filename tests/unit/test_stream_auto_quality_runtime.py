from __future__ import annotations

import os
import subprocess
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
PROFILE_SCRIPT = ROOT_DIR / "thin-client-assistant" / "runtime" / "beagle_stream_client_stream_profile.sh"


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def test_auto_quality_detects_good_link_and_writes_state(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    state_file = tmp_path / "stream-auto-profile.env"

    _write_executable(
        bindir / "ping",
        "#!/usr/bin/env bash\n"
        "cat <<'OUT'\n"
        "PING 192.168.123.114 (192.168.123.114) 56(84) bytes of data.\n"
        "64 bytes from 192.168.123.114: icmp_seq=1 ttl=64 time=2.4 ms\n"
        "64 bytes from 192.168.123.114: icmp_seq=2 ttl=64 time=4.0 ms\n"
        "64 bytes from 192.168.123.114: icmp_seq=3 ttl=64 time=5.1 ms\n"
        "64 bytes from 192.168.123.114: icmp_seq=4 ttl=64 time=3.7 ms\n"
        "64 bytes from 192.168.123.114: icmp_seq=5 ttl=64 time=6.2 ms\n"
        "\n"
        "--- 192.168.123.114 ping statistics ---\n"
        "5 packets transmitted, 5 received, 0% packet loss, time 4005ms\n"
        "rtt min/avg/max/mdev = 2.400/4.280/6.200/1.270 ms\n"
        "OUT\n",
    )
    _write_executable(
        bindir / "ip",
        "#!/usr/bin/env bash\n"
        "if [[ \"$*\" == \"route get 192.168.123.114\" ]]; then\n"
        "  printf '192.168.123.114 dev wg-beagle src 10.88.1.1 uid 0\\n'\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
    )

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["BEAGLE_STREAM_AUTO_PROFILE_ENV"] = str(state_file)

    cmd = (
        f"source {PROFILE_SCRIPT}\n"
        "beagle_stream_client_connect_host() { printf '%s\\n' 192.168.123.114; }\n"
        "beagle_stream_client_host() { printf '%s\\n' 192.168.123.114; }\n"
        "beagle_log_event() { return 0; }\n"
        "local_display_resolution() { printf '%s\\n' 1920x1080; }\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION=auto\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=auto\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=auto\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE=auto\n"
        "beagle_stream_apply_auto_profile\n"
        "printf '%s %s %s %s %s\\n' \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE\"\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), env=env, text=True, capture_output=True, check=True)

    assert result.stdout.strip() == "ultra 1920x1080 60 45000 1392"
    state = state_file.read_text(encoding="utf-8")
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET=ultra" in state
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_PACKET_LOSS=0" in state
    assert "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_RTT_AVG_MS=4" in state


def test_auto_quality_bucket_degrades_on_loss_and_latency() -> None:
    cmd = (
        f"source {PROFILE_SCRIPT}\n"
        "beagle_stream_auto_quality_bucket 8 85 150 100\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), text=True, capture_output=True, check=True)

    assert result.stdout.strip() == "low"


def test_clean_fast_ethernet_keeps_full_hd() -> None:
    cmd = (
        f"source {PROFILE_SCRIPT}\n"
        "beagle_stream_auto_quality_bucket 0 10 20 100\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), text=True, capture_output=True, check=True)

    assert result.stdout.strip() == "fast-ethernet"


def test_link_safety_clamps_unsafe_explicit_100mbit_profile() -> None:
    cmd = (
        f"source {PROFILE_SCRIPT}\n"
        "beagle_stream_client_connect_host() { printf '%s\\n' 192.168.123.114; }\n"
        "beagle_stream_client_host() { printf '%s\\n' 192.168.123.114; }\n"
        "beagle_log_event() { return 0; }\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY=0\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS=100\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=60\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=32000\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE=auto\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING=auto\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC=auto\n"
        "beagle_stream_ensure_auto_profile\n"
        "printf '%s %s %s %s %s\\n' \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC\"\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), text=True, capture_output=True, check=True)

    assert result.stdout.strip() == "30 16000 1152 1 0"


def test_link_safety_leaves_safe_explicit_profile_unchanged() -> None:
    cmd = (
        f"source {PROFILE_SCRIPT}\n"
        "beagle_stream_client_connect_host() { printf '%s\\n' 192.168.123.114; }\n"
        "beagle_stream_client_host() { printf '%s\\n' 192.168.123.114; }\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY=0\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS=100\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=24\n"
        "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=3000\n"
        "beagle_stream_ensure_auto_profile\n"
        "printf '%s %s\\n' \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS\" \"$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE\"\n"
    )
    result = subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT_DIR), text=True, capture_output=True, check=True)

    assert result.stdout.strip() == "24 3000"

def test_constrained_links_and_packet_loss_still_reduce_quality() -> None:
    result = subprocess.run(
        ["bash", "-ec", f"source {PROFILE_SCRIPT}; beagle_stream_auto_quality_bucket 0 15 20 10; "
         "beagle_stream_auto_quality_bucket 20 30 40 100; "
         "beagle_stream_auto_quality_bucket 7 30 40 100"],
        text=True, capture_output=True, check=True,
    )
    assert result.stdout.splitlines() == ["survival", "survival", "low"]


def test_reconnect_remeasures_once_and_keeps_requested_limits(tmp_path: Path) -> None:
    script = r"""
set -eu
source "$RUNTIME_SCRIPT_DIR/beagle_stream_client_runtime_exec.sh"
beagle_stream_client_host() { echo 127.0.0.1; }
beagle_stream_client_connect_host() { echo 127.0.0.1; }
beagle_stream_client_port() { echo 50000; }
beagle_stream_client_app() { echo Desktop; }
beagle_stream_hostless_enabled() { return 1; }
format_beagle_stream_client_target() { echo "$1:$2"; }
beagle_stream_ping_stats() { echo probe >> "$PROBES"; echo "$STATS"; }
PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=32000
PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=60
PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE=1000
PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS=100
PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_REUSE_SECONDS=0
STATS='3 3 0 25 28'
build_stream_args args
echo "${args[*]}"
STATS='3 2 33 25 38'
build_stream_args args
echo "${args[*]}"
echo "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE"
"""
    env = dict(os.environ, RUNTIME_SCRIPT_DIR=str(PROFILE_SCRIPT.parent),
               PROBES=str(tmp_path / "probes"), BEAGLE_STREAM_PROFILE_OVERRIDE_ENV="/dev/null",
               BEAGLE_STREAM_AUTO_PROFILE_ENV=str(tmp_path / "state"))
    result = subprocess.run(["bash", "-ec", script], text=True, capture_output=True, check=True, env=env)
    good, loss, config = result.stdout.splitlines()
    assert "--fps 30 --bitrate 16000 --packet-size 1000" in good
    assert "--frame-pacing" in good
    assert "--fps 24 --bitrate 3000 --packet-size 1000" in loss
    assert config == "32000"
    assert (tmp_path / "probes").read_text().splitlines() == ["probe", "probe"]


def test_reachable_control_port_with_filtered_ping_starts_conservatively(tmp_path: Path) -> None:
    import socket

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        cmd = f"""
            source "{PROFILE_SCRIPT}"
            beagle_stream_client_port() {{ echo {listener.getsockname()[1]}; }}
            beagle_stream_ping_stats() {{ echo '3 0 100 999 999'; }}
            beagle_stream_detect_auto_profile 127.0.0.1
        """
        state = tmp_path / "state"
        result = subprocess.run(
            ["bash", "-ec", cmd], text=True, capture_output=True, check=True,
            env=dict(os.environ, BEAGLE_STREAM_PROFILE_OVERRIDE_ENV="/dev/null",
                     BEAGLE_STREAM_AUTO_PROFILE_ENV=str(state), PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS="100"),
        )
    assert "bitrate=8000" in result.stdout
    assert "AUTO_QUALITY_BUCKET=unmeasured" in state.read_text()
    assert "AUTO_QUALITY_PACKET_LOSS=100" in state.read_text()


def test_receiver_loss_transitions_and_explicit_profiles(tmp_path: Path) -> None:
    script = r"""
set -eu
source "$RUNTIME_SCRIPT_DIR/beagle_stream_client_runtime_exec.sh"
log="$TEST_DIR/stream.log"
echo 'Connection terminated' > "$log"
exec {fd}<"$log"
python3 -c 'import os; os.lseek(0, 0, os.SEEK_END)' <&"$fd"
poor_since=-1
restart_reason=""
echo '00:01 - SDL Info (0): Connection status update: 1' >> "$log"
beagle_stream_read_status "$fd" 12
beagle_stream_read_status "$fd" 20
[[ $poor_since == 12 && -z $restart_reason ]]
echo '00:02 - SDL Info (0): Connection status update: 0' >> "$log"
beagle_stream_read_status "$fd" 22
[[ $poor_since == -1 ]]
echo 'Qt Critical: Connection terminated' >> "$log"
beagle_stream_read_status "$fd" 25
[[ $restart_reason == connection-terminated ]]
restart_reason=""
echo 'Qt Warning: "serverinfo" request failed with error: QNetworkReply::OperationCanceledError' >> "$log"
beagle_stream_read_status "$fd" 30
[[ -z $restart_reason ]]
echo '00:00:30 - Qt Critical: Failed to connect to 192.0.2.1:50000' >> "$log"
beagle_stream_read_status "$fd" 55
[[ $restart_reason == stream-host-unreachable ]]
[[ $(beagle_stream_congestion_bitrate 16000) == 6000 ]]
[[ $(beagle_stream_congestion_bitrate 6000) == 2500 ]]
[[ $(beagle_stream_congestion_bitrate 2500) == 2000 ]]
! beagle_stream_congestion_bitrate 2000
PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=16000
! beagle_stream_congestion_bitrate 16000
"""
    env = dict(os.environ, RUNTIME_SCRIPT_DIR=str(PROFILE_SCRIPT.parent), TEST_DIR=str(tmp_path),
               BEAGLE_STREAM_PROFILE_OVERRIDE_ENV="/dev/null")
    subprocess.run(["bash", "-ec", script], env=env, check=True)


def test_stream_readiness_deadline_includes_connection_attempts() -> None:
    script = r"""
source "$RUNTIME_SCRIPT_DIR/beagle_stream_client_runtime_exec.sh"
SECONDS=0
attempts=0
curl() {
  ((attempts+=1))
  if (( attempts == success_at )); then return 0; fi
  # curl spends up to --max-time seconds in the connection attempt.
  while [[ $1 != --max-time ]]; do shift; done
  SECONDS=$((SECONDS + $2))
  return 1
}
sleep() { SECONDS=$((SECONDS + $1)); }
beagle_log_event() { echo "$*"; }
success_at=0
! wait_for_stream_server_ready 192.0.2.1 50000 7
[[ $SECONDS == 7 && $attempts == 2 ]]
success_at=4
wait_for_stream_server_ready 192.0.2.1 50000 90
[[ $SECONDS == 12 && $attempts == 4 ]]
"""
    env = dict(os.environ, RUNTIME_SCRIPT_DIR=str(PROFILE_SCRIPT.parent),
               BEAGLE_STREAM_PROFILE_OVERRIDE_ENV="/dev/null")
    subprocess.run(["bash", "-ec", script], env=env, check=True)


def test_retry_budget_requires_a_minute_of_healthy_video_after_each_failure(tmp_path: Path) -> None:
    script = r"""
set -eu
source "$RUNTIME_SCRIPT_DIR/beagle_stream_client_runtime_exec.sh"
log="$TEST_DIR/stream.log"
: >"$log"
exec {fd}<"$log"
poor_since=-1
video_since=-1
restart_reason=""
echo '00:00:03 - SDL Info (0): Video stream is 1280x720x30 (format 0x1)' >> "$log"
beagle_stream_read_status "$fd" 3
[[ $video_since == -1 ]]
if beagle_stream_retry_window_recovered 120; then exit 10; fi
echo '00:02:00 - SDL Info (0): Received first video packet after 14 ms' >> "$log"
beagle_stream_read_status "$fd" 120
[[ $video_since == 120 ]]
if beagle_stream_retry_window_recovered 179; then exit 11; fi
beagle_stream_retry_window_recovered 180

echo 'Connection status update: 1' >> "$log"
beagle_stream_read_status "$fd" 190
if beagle_stream_retry_window_recovered 270; then exit 12; fi
echo 'Connection status update: 0' >> "$log"
beagle_stream_read_status "$fd" 270
echo 'Connection status update: 0' >> "$log"
beagle_stream_read_status "$fd" 280
if beagle_stream_retry_window_recovered 329; then exit 13; fi
beagle_stream_retry_window_recovered 330
echo 'Connection terminated' >> "$log"
beagle_stream_read_status "$fd" 331
if beagle_stream_retry_window_recovered 332; then exit 14; fi

# A new attempt can't inherit the previous stream's success, including
# when the first two network status messages arrive before any video.
video_since=-1
restart_reason=""
printf 'Connection status update: 1\nConnection status update: 0\n' >> "$log"
beagle_stream_read_status "$fd" 335
if beagle_stream_retry_window_recovered 495; then exit 15; fi
"""
    subprocess.run(
        ["bash", "-ec", script], check=True, timeout=5,
        env={**os.environ, "RUNTIME_SCRIPT_DIR": str(PROFILE_SCRIPT.parent), "TEST_DIR": str(tmp_path)},
    )
