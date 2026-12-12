import importlib.util
import os
import subprocess
from pathlib import Path
from unittest.mock import patch


def test_endpoint_reports_only_a_stream_and_measured_peer_latency(tmp_path):
    path = Path(__file__).resolve().parents[2] / "thin-client-assistant/runtime/stream_process_report.py"
    spec = importlib.util.spec_from_file_location("stream_process_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    proc = tmp_path / "proc"
    process = proc / "123"
    process.mkdir(parents=True)
    (process / "exe").symlink_to("/usr/bin/beagle-stream-client")
    (proc / "stat").write_text("btime 1704067200\n")
    ticks = 7 * os.sysconf("SC_CLK_TCK")
    (process / "stat").write_text("123 (test client) " + " ".join(["S"] + ["0"] * 18 + [str(ticks)]))
    (process / "cmdline").write_bytes(b"beagle-stream-client\0list\0desktop\0")
    assert not module.active_client(proc)["active"]

    (process / "cmdline").write_bytes(b"beagle-stream-client\0stream\0[fd00::2]:50000\0Desktop\0")
    ping = subprocess.CompletedProcess([], 0, stdout="64 bytes from fd00::2: time=17.42 ms")
    with patch.object(module.subprocess, "run", return_value=ping) as run:
        result = module.active_client(proc)
    assert run.call_args.args[0][-1] == "fd00::2"
    assert result == {"active": True, "pid": 123, "runtime": "beagle-stream-client",
                      "started_at": "2024-01-01T00:00:07+00:00",
                      "health": {"rtt_ms": 17.42, "rtt_source": "icmp"}}

    (process / "cmdline").write_bytes(b"beagle-stream-client\0stream\0Desktop\0--720\0")
    with patch.object(module.subprocess, "run") as run:
        assert module.active_client(proc)["health"] == {}
        run.assert_not_called()
