import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class InstallimageBuildRuntimeTests(unittest.TestCase):
    def run_builder_functions(self, command, mask="077"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            (scripts / "lib").mkdir(parents=True)
            shutil.copyfile(ROOT / "scripts/lib/disk_guardrails.sh", scripts / "lib/disk_guardrails.sh")
            source = (ROOT / "scripts/build-server-installimage.sh").read_text()
            # Load actual builder functions without apt, mounts or root privileges.
            prefix, marker, _ = source.partition('\nensure_root "$@"\n')
            self.assertTrue(marker)
            (scripts / "builder-functions.sh").write_text(prefix)
            result = subprocess.run(
                ["bash", "-c", 'umask "$2"; source "$1"; ' + command,
                 "test", str(scripts / "builder-functions.sh"), mask],
                env={k: v for k, v in os.environ.items() if not k.startswith("BEAGLE_")},
                capture_output=True, text=True, timeout=15,
            )
            return result

    def test_restrictive_caller_umask_keeps_boot_files_accessible(self):
        for mask in ("077", "027"):
            with self.subTest(mask=mask):
                result = self.run_builder_functions('''
                    mkdir -p "$ROOTFS_DIR"
                    configure_base_system
                    run_in_chroot() { :; }
                    sanitize_rootfs
                    stat -c '%a' "$ROOTFS_DIR" "$ROOTFS_DIR/etc/hostname" \
                        "$ROOTFS_DIR/etc/machine-id" "$ROOTFS_DIR/root" \
                        "$ROOTFS_DIR/etc/resolv.conf"
                ''', mask)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ["755", "644", "644", "700", "644"])

    def test_exhausted_apt_retries_preserve_failure_status(self):
        for function in ("apt_retry", "apt_retry_chroot"):
            with self.subTest(function=function):
                result = self.run_builder_functions('''
                    APT_RETRY_ATTEMPTS=2
                    APT_RETRY_SLEEP_SECONDS=0
                    fail_command() { echo attempted >&2; return 42; }
                    run_in_chroot() { "$@"; }
                ''' + function + ' fail_command')
                self.assertEqual(result.returncode, 42, result.stderr)
                self.assertEqual(result.stderr.count("attempted"), 2)

    def test_apt_retry_stops_after_recovery(self):
        for function in ("apt_retry", "apt_retry_chroot"):
            with self.subTest(function=function):
                result = self.run_builder_functions('''
                    APT_RETRY_ATTEMPTS=3
                    APT_RETRY_SLEEP_SECONDS=0
                    attempts=0
                    transient_command() {
                        attempts=$((attempts + 1))
                        echo attempted >&2
                        test "$attempts" -ge 2
                    }
                    run_in_chroot() { "$@"; }
                ''' + function + ' transient_command')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr.count("attempted"), 2)


if __name__ == "__main__":
    unittest.main()
