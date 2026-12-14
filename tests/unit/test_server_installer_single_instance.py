import os
import select
import shutil
import subprocess
import unittest
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / (
    "server-installer/live-build/config/includes.chroot/usr/local/bin/beagle-server-installer"
)
SESSION = r'''
source "$1"
STATE_DIR="$2"
DONE_FILE="$2/done"
cleanup() { printf '%s\n' "$OWNER" >> "$STATE_DIR/cleanup"; }
prepare_install_session
printf 'READY\n'
if [[ "$OWNER" == "primary" ]]; then read -r _; fi
'''


@unittest.skipUnless(shutil.which("flock"), "requires util-linux flock")
class SingleInstanceInstaller(unittest.TestCase):
    def test_two_launchers_cannot_share_install_or_cleanup(self):
        with TemporaryDirectory() as directory:
            command = ["bash", "-c", SESSION, "_", str(INSTALLER), directory]
            with subprocess.Popen(
                command, env={**os.environ, "OWNER": "primary"}, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) as primary:
                try:
                    assert select.select([primary.stdout], [], [], 5)[0]
                    assert primary.stdout.readline().strip() == "READY"
                    contender = subprocess.run(
                        command, env={**os.environ, "OWNER": "second"}, capture_output=True,
                        text=True, timeout=5,
                    )
                    assert contender.returncode == 75
                    assert "already running" in contender.stderr
                    assert not (Path(directory) / "cleanup").exists()
                finally:
                    primary.communicate("\n", timeout=5)
                assert primary.returncode == 0
            cleanup = Path(directory) / "cleanup"
            assert cleanup.read_text().splitlines() == ["primary"]
            # The lock is recoverable after exit; a completed install isn't run again.
            (Path(directory) / "done").touch()
            again = subprocess.run(command, env={**os.environ, "OWNER": "second"},
                                   capture_output=True, text=True, timeout=5)
            assert again.returncode == 0
            assert "already complete" in again.stderr
            assert "READY" not in again.stdout
            assert cleanup.read_text().splitlines() == ["primary"]

    def test_serial_harness_disables_tty1_before_making_seed_visible(self):
        command = run_path(str(ROOT / "scripts/test-server-iso-install.py"))["SERIAL_INSTALL_COMMAND"].decode()
        wrappers = r'''
systemctl() { printf 'systemctl %s\n' "$*"; [[ "$MASK_WORKS" == yes ]]; }
mount() { printf 'mount %s\n' "$*"; }
test() { printf 'test %s\n' "$*"; }
systemd-run() { printf 'systemd-run %s\n' "$*"; }
'''
        for accepted in ("yes", "no"):
            with self.subTest(accepted=accepted):
                result = subprocess.run(
                    ["bash", "-c", wrappers + command], env={**os.environ, "MASK_WORKS": accepted},
                    capture_output=True, text=True, check=True, timeout=5,
                )
                lines = result.stdout.splitlines()
                assert lines[0] == "systemctl mask --runtime --now getty@tty1.service"
                if accepted == "yes":
                    assert lines[1].startswith("mount ")
                    assert lines[2] == "test -r /media/beagle-seed.yaml"
                    assert lines[3].startswith("systemd-run --unit=beagle-iso-acceptance ")
                else:
                    assert lines[1:] == ["INSTALL_FAIL_17"]
