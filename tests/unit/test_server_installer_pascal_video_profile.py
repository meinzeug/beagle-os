import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server-installer"))
from seed_config_parser import SeedConfigParser

INSTALLER = ROOT / "server-installer/live-build/config/includes.chroot/usr/local/bin/beagle-server-installer"
SOURCE = INSTALLER.read_text()
FUNCTIONS = SOURCE[SOURCE.index("gtx1080_host_supported() {"):SOURCE.index("configure_target_raid() {")]
SEED = "hostname: beagle-test\ndisk: /dev/vda\nraid: 0\nadmin_password: Example-Test-122\n"


class PascalVideoProfileTests(unittest.TestCase):
    def temporary(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        return Path(fixture.name)

    def run_shell(self, command, **environment):
        return subprocess.run(
            ["bash", "-ec", FUNCTIONS + "\n" + command],
            env={**os.environ, **environment}, capture_output=True, text=True, timeout=5,
        )

    def test_seed_explicitly_opts_in_and_default_stays_off(self):
        parser = SeedConfigParser()
        for value, expected in (("", "off"), ("off", "off"), ("nvidia-pascal", "nvidia-pascal")):
            config = parser.parse(SEED + (f"gpu_acceleration: {value}\n" if value else ""))
            self.assertEqual(config.gpu_acceleration, expected)
            self.assertFalse(any("gpu_acceleration" in error for error in parser.validate(config)))
        invalid = parser.parse(SEED + "gpu_acceleration: install-every-driver\n")
        self.assertTrue(any("gpu_acceleration" in error for error in parser.validate(invalid)))

    def test_only_supported_graphics_and_no_passthrough_rebind(self):
        root = self.temporary()
        device = root / "bus/pci/devices/0000:01:00.0"
        device.mkdir(parents=True)
        for filename, value in {"vendor": "0x8086", "device": "0x1b80", "class": "0x030000"}.items():
            (device / filename).write_text(value + "\n")
        def detect():
            return self.run_shell('gtx1080_host_supported "$TEST_SYS"', TEST_SYS=str(root)).returncode
        self.assertEqual(detect(), 1)
        (device / "vendor").write_text("0x10de\n")
        self.assertEqual(detect(), 0)
        (device / "driver").symlink_to("/sys/bus/pci/drivers/vfio-pci")
        self.assertEqual(detect(), 1)
        (device / "driver").unlink()
        (device / "device").write_text("0x1234\n")
        self.assertEqual(detect(), 1)

    def test_active_or_unknown_secure_boot_blocks_proprietary_driver(self):
        root = self.temporary()
        def check():
            return self.run_shell('secure_boot_known_off "$TEST_SYS"', TEST_SYS=str(root)).returncode
        self.assertEqual(check(), 0)  # Legacy BIOS
        efi = root / "firmware/efi/efivars"
        efi.mkdir(parents=True)
        self.assertEqual(check(), 1)
        variable = efi / "SecureBoot-example"
        variable.write_bytes(bytes([7, 0, 0, 0, 1]))
        self.assertEqual(check(), 1)
        variable.write_bytes(bytes([7, 0, 0, 0, 0]))
        self.assertEqual(check(), 0)

    def test_packages_only_installed_when_detected_opted_in_and_downloadable(self):
        root = self.temporary()
        key = root / "usr/share/keyrings/debian-archive-keyring.gpg"
        key.parent.mkdir(parents=True)
        key.touch()
        fixture = r'''
step() { printf '%s\n' "$*"; }
gtx1080_host_supported() { [[ "$KNOWN" == yes ]]; }
secure_boot_known_off() { [[ "$SECURE_ALLOWED" == yes ]]; }
chroot_run() {
  printf '%s\n' "$1" >>"$CALLS"
  case "$1" in
    *apt-cache*) printf '%s\n' "$CANDIDATE" ;;
    *--download-only*) [[ "$ONLINE" == yes ]] ;;
  esac
}
install_opt_in_gpu_acceleration
'''
        options = {
            "INSTALL_GPU_ACCELERATION": "nvidia-pascal", "KNOWN": "yes", "SECURE_ALLOWED": "yes",
            "DEBIAN_RELEASE": "trixie", "CANDIDATE": "550.163.01-2", "ONLINE": "yes",
            "TARGET_MOUNT": str(root), "CALLS": str(root / "calls"), "LOG_FILE": str(root / "log"),
        }
        source = root / "etc/apt/sources.list.d/beagle-nvidia-pascal.list"
        for changes in ({"INSTALL_GPU_ACCELERATION": "off"}, {"KNOWN": "no"}, {"SECURE_ALLOWED": "no"},
                        {"CANDIDATE": "590.1-1"}, {"ONLINE": "no"}, {}):
            with self.subTest(changes=changes):
                (root / "calls").unlink(missing_ok=True)
                source.unlink(missing_ok=True)
                result = self.run_shell(fixture, **{**options, **changes})
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = (root / "calls").read_text() if (root / "calls").exists() else ""
                if changes:
                    self.assertNotIn("--no-download", calls)
                    self.assertFalse(source.exists())
                else:
                    self.assertIn("signed-by=/usr/share/keyrings/debian-archive-keyring.gpg", source.read_text())
                    self.assertIn("--download-only", calls)
                    self.assertIn("--no-download", calls)
                    self.assertIn("linux-headers-amd64 dkms nvidia-driver=550.163.01-2", calls)
                    self.assertIn("libnvcuvid1=550.163.01-2 libnvidia-encode1=550.163.01-2", calls)
                    self.assertIn("update-initramfs", calls)
