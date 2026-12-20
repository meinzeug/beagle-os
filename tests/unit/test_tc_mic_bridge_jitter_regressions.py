from __future__ import annotations

import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "scripts/lib/beagle-tc-mic-bridge"


def test_tc_mic_bridge_has_jitter_buffer_controls() -> None:
    script = (ROOT / "scripts" / "lib" / "beagle-tc-mic-bridge").read_text(encoding="utf-8")

    assert 'BEAGLE_TC_MIC_FRAME_MSEC:-20' in script
    assert 'BEAGLE_TC_MIC_PREBUFFER_MSEC:-60' in script
    assert 'BEAGLE_TC_MIC_MAX_BUFFER_MSEC:-200' in script
    assert 'BEAGLE_TC_MIC_STATS_INTERVAL_SEC:-5' in script
    assert 'frame_buffer: deque[bytes] = deque()' in script
    assert 'if len(frame_buffer) >= max_buffer_frames:' in script
    assert 'stats["frames_dropped"] += 1' in script
    assert 'stats["underruns"] += 1' in script
    assert 'stats["silence_inserted"] += 1' in script
    assert 'emit_stats("stats", len(frame_buffer))' in script


def test_tc_mic_bridge_writes_silence_on_underrun() -> None:
    script = (ROOT / "scripts" / "lib" / "beagle-tc-mic-bridge").read_text(encoding="utf-8")

    assert 'silence = b"\\0" * frame_bytes' in script
    assert 'if started and frame_buffer:' in script
    assert 'frame = silence' in script
    assert 'time.sleep(0.002)' in script


def test_tc_mic_bridge_reloads_pipe_source_module() -> None:
    script = (ROOT / "scripts" / "lib" / "beagle-tc-mic-bridge").read_text(encoding="utf-8")

    assert 'unload_pipe_source()' in script
    assert 'pactl list short modules' in script
    assert 'pactl unload-module "$module_id"' in script
    assert 'unload_pipe_source' in script


def test_tc_mic_bridge_service_has_cpu_safety_limit() -> None:
    service = (ROOT / "scripts" / "lib" / "beagle-tc-mic-bridge.service").read_text(encoding="utf-8")

    assert "Nice=5" in service
    assert "CPUQuota=25%" in service


def test_tc_mic_bridge_rate_limits_unavailable_stream_logs() -> None:
    script = (ROOT / "scripts" / "lib" / "beagle-tc-mic-bridge").read_text(encoding="utf-8")

    assert 'BEAGLE_TC_MIC_RETRY_LOG_EVERY:-30' in script
    assert 'raise SystemExit(75) from None' in script
    assert 'failures=$((failures + 1))' in script
    assert '$((failures % RETRY_LOG_EVERY))' in script


def test_tc_mic_bridge_connects_only_while_source_is_consumed() -> None:
    script = (ROOT / "scripts" / "lib" / "beagle-tc-mic-bridge").read_text(encoding="utf-8")

    fifo_open = 'os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)'
    assert fifo_open in script
    assert script.index(fifo_open) < script.index("socket.create_connection")
    assert "except (BlockingIOError, BrokenPipeError):" in script
    assert "frame_buffer.clear()" in script
    assert 'if [[ "$state" != "RUNNING" ]]; then' in script


def test_bridge_recovers_after_pipewire_restart_and_reader_loss(tmp_path):
    # Each source query advances one polling cycle. RUNNING simulates a reader
    # that disappeared just before open(), leaving the real test FIFO orphaned.
    pactl = tmp_path / "pactl"
    pactl.write_text(r"""#!/bin/sh
step=$(cat step)
if [ "$*" = "list short sources" ]; then
    step=$((step + 1))
    echo "$step" > step
    case "$step" in
        1|5|6) echo '12 unrelated.monitor PipeWire IDLE' ;;
        2|7) echo '40 test_input PipeWire SUSPENDED' ;;
        3) echo '40 test_input PipeWire RUNNING' ;;
        4) exit 1 ;;
        8) echo '40 test_input PipeWire IDLE' ;;
    esac
    exit 0
fi
echo "$step $*" >> calls
case "$*" in
    'list short modules')
        echo '21 module-pipe-source source_name=test_input_backup'
        echo '22 module-pipe-source source_name=test_input file=stale' ;;
    'load-module '*)
        test -p /proc/self/fd/3 || exit 2
        if [ "$step" = 5 ]; then exit 1; fi ;;
esac
""")
    sleep = tmp_path / "sleep"
    sleep.write_text('#!/bin/sh\nif [ "$(cat step)" -ge 8 ]; then exit 42; fi\n')
    for binary in (pactl, sleep):
        binary.chmod(0o755)
    (tmp_path / "step").write_text("0")
    env = dict(os.environ, PATH=f"{tmp_path}:/usr/bin:/bin",
               BEAGLE_TC_MIC_SOURCE_NAME="test_input", BEAGLE_TC_MIC_FIFO=str(tmp_path / "mic.fifo"))
    result = subprocess.run(["bash", str(BRIDGE)], cwd=tmp_path, env=env,
                            timeout=5, capture_output=True, text=True)
    assert result.returncode == 42, result.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    assert [row.split()[0] for row in calls if " load-module " in row] == ["1", "5", "6"]
    assert [row for row in calls if " unload-module " in row] == [
        "1 unload-module 22", "5 unload-module 22", "6 unload-module 22",
    ]
    assert [row for row in calls if " set-default-source " in row] == [
        "1 set-default-source test_input", "6 set-default-source test_input",
    ]
    assert "stream unavailable" in result.stderr


def test_ensure_source_leaves_live_input_and_server_outage_alone(tmp_path):
    pactl = tmp_path / "pactl"
    pactl.write_text("""#!/bin/sh
if [ "$*" != "list short sources" ]; then echo "$*" >> unexpected; exit 1; fi
echo '40 beagle_tc_microphone PipeWire RUNNING'
exit "$STATUS"
""")
    pactl.chmod(0o755)
    for status, expected in [(0, 0), (1, 75)]:
        env = dict(os.environ, PATH=f"{tmp_path}:/usr/bin:/bin", STATUS=str(status),
                   BEAGLE_TC_MIC_FIFO=str(tmp_path / "mic.fifo"))
        result = subprocess.run(["bash", str(BRIDGE), "--ensure-source"], cwd=tmp_path, env=env, timeout=5)
        assert result.returncode == expected
    assert not (tmp_path / "unexpected").exists()
