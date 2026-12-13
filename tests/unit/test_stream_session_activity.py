"""Only a real GeForce NOW session may suspend thin-client management."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


RUNTIME = Path(__file__).resolve().parents[2] / "thin-client-assistant" / "runtime"


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("pgrep"), reason="requires Linux procps")
@pytest.mark.parametrize("process, active, expected", [
    ("none", False, False),
    ("none", True, True),
    ("argument", False, False),
    ("similar", False, False),
    ("flatpak", False, True),
    ("native", False, True),
])
def test_gfn_detection_during_management_polls(tmp_path, process, active, expected):
    flag = tmp_path / "session.env"
    flag.write_text(f"active={int(active)}\n", encoding="utf-8")
    alias = tmp_path / "GeForceNOW"
    alias.symlink_to(shutil.which("sleep"))
    executable = None
    if process == "argument":
        # A diagnostic or an inventory command can mention the executable.
        argv = [sys.executable, "-c", "import time; time.sleep(60)", "/app/bin/GeForceNOW"]
    elif process == "native":
        argv = [str(alias), "60"]
    else:
        executable = shutil.which("sleep")
        argv = [{"none": "sleep", "flatpak": "/app/bin/GeForceNOW",
                 "similar": "/app/bin/GeForceNOW-helper"}[process], "60"]

    child = subprocess.Popen(argv, executable=executable)
    try:
        # Keep the real pgrep implementation but restrict it to this process
        # family so a running desktop session cannot affect the result.
        result = subprocess.run(
            ["bash", "-eu", "-c", """
                RUNTIME_SCRIPT_DIR="$1"
                source "$1/stream_state.sh"
                beagle_stream_session_file() { printf '%s\\n' "$flag"; }
                pgrep() { command pgrep -P "$family" "$@"; }
                beagle_streaming_session_active
            """, "session-test", str(RUNTIME)],
            env={**os.environ, "family": str(os.getpid()), "flag": str(flag)},
            capture_output=True, text=True, timeout=5,
        )
        assert child.poll() is None
        assert result.returncode == (0 if expected else 1), result.stderr
    finally:
        child.terminate()
        child.wait(timeout=5)
