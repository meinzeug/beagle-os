import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "server-installer/live-build/config/includes.chroot/usr/local/bin/beagle-server-installer").read_text()
FUNCTIONS = SOURCE[SOURCE.index("has_unassigned_gtx1080() {"):SOURCE.index("configure_target_raid() {")]
BLOBS = ("acr/ucode_load.bin", "gr/fecs_bl.bin", "sec2/sig-1.bin", "sec2/sig.bin", "nvdec/scrubber.bin")
FIXTURE = r'''
step() { printf '%s\n' "$*"; }
chroot_run() {
  printf '%s\n' "$1" >> "$CALLS"
  case "$1" in
    *" update "*) test "$CASE" != offline ;;
    *"--download-only"*) test "$CASE" != missing ;;
    *"--no-download"*)
      if [[ "$CASE" != incomplete ]]; then
        for blob in acr/ucode_load.bin gr/fecs_bl.bin sec2/sig-1.bin sec2/sig.bin nvdec/scrubber.bin; do
          p="$TARGET_MOUNT/usr/lib/firmware/nvidia/gp104/$blob";
          mkdir -p "${p%/*}"; printf installed > "$p"
        done
      fi ;;
  esac
}
install_detected_pascal_firmware "$TEST_SYS"
'''


class InstallerPascalFirmware(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name)
        self.target = self.temp / "target"
        (self.target / "tmp").mkdir(parents=True)
        key = self.target / "usr/share/keyrings/debian-archive-keyring.gpg"
        key.parent.mkdir(parents=True)
        key.write_bytes(b"key fixture")
        self.pci = self.temp / "sys/bus/pci/devices/0000:01:00.0"
        self.pci.mkdir(parents=True)
        for name, value in {"vendor": "0x10de", "device": "0x1b80", "class": "0x030000"}.items():
            (self.pci / name).write_text(value + "\n")
        self.calls = self.temp / "calls"
        self.firmware = self.target / "usr/lib/firmware/nvidia/gp104"

    def run_case(self, name):
        self.calls.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", "-ec", FUNCTIONS + "\n" + FIXTURE],
            env={**os.environ, "CASE": name, "CALLS": str(self.calls), "LOG_FILE": str(self.temp / "log"),
                 "TARGET_MOUNT": str(self.target), "TEST_SYS": str(self.temp / "sys"), "DEBIAN_RELEASE": "trixie"},
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(list((self.target / "tmp").iterdir()), [])
        self.assertFalse((self.target / "etc/apt").exists())
        return result

    def test_supported_device_gets_verified_firmware_once(self):
        result = self.run_case("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        for blob in BLOBS:
            self.assertGreater((self.firmware / blob).stat().st_size, 0)
        commands = self.calls.read_text()
        self.assertIn("Dir::Etc::sourceparts=-", commands)
        self.assertIn("--download-only firmware-nvidia-graphics", commands)
        self.assertIn("--no-download firmware-nvidia-graphics", commands)
        self.assertIn("update-initramfs -u", commands)
        self.assertEqual(self.run_case("offline").returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_optional_network_or_apt_failure_keeps_base_path(self):
        for case in ("offline", "missing"):
            with self.subTest(case=case):
                result = self.run_case(case)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Continuing base installation", result.stdout)
                self.assertNotIn("--no-download", self.calls.read_text())
                self.assertFalse(self.firmware.exists())

    def test_incomplete_install_is_not_reported_as_success(self):
        result = self.run_case("incomplete")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not provide", result.stderr)
        self.assertNotIn("update-initramfs", self.calls.read_text())

    def test_other_devices_and_vfio_never_trigger_apt(self):
        (self.pci / "device").write_text("0x1b81\n")
        self.assertEqual(self.run_case("ok").returncode, 0)
        self.assertFalse(self.calls.exists())
        (self.pci / "device").write_text("0x1b80\n")
        (self.pci / "driver").symlink_to("/sys/bus/pci/drivers/vfio-pci")
        self.assertEqual(self.run_case("ok").returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_firmware_is_not_in_live_package_list_or_required_for_base(self):
        lists = ROOT / "server-installer/live-build/config/package-lists"
        for source in lists.iterdir():
            self.assertNotIn("firmware-nvidia-graphics", source.read_text())
        self.assertLess(SOURCE.index("  install_target_packages\n"), SOURCE.index("  install_detected_pascal_firmware /sys\n"))
