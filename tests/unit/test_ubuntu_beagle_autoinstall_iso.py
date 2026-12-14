from __future__ import annotations

import sys
import tempfile
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest import mock
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(ROOT_DIR / "beagle-host" / "services") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "beagle-host" / "services"))

from ubuntu_beagle_provisioning import UbuntuBeagleProvisioningService


class UbuntuBeagleAutoinstallIsoTests(unittest.TestCase):
    def test_media_progress_reports_bytes_then_copy_without_blocking_on_the_download(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        service._ubuntu_beagle_iso_url = "https://example.invalid/ubuntu.iso"
        service._safe_slug = lambda name, default: name
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            service.local_iso_storage_dir = lambda: directory
            self.assertIsNone(service.installation_media_progress())
            source = directory / "ubuntu.iso.part"
            with source.open("wb") as stream:
                stream.truncate(2048 * 1024 ** 2)
            self.assertIn("2048 MiB", service.installation_media_progress()[1])
            source.replace(directory / "ubuntu.iso")
            self.assertEqual(service.installation_media_progress()[0], 55)
            with (directory / "ubuntu-beagle-autoinstall-v2.iso.part").open("wb") as stream:
                stream.truncate(1024 * 1024 ** 2)
                self.assertIn("50 %", service.installation_media_progress()[1])
                stream.truncate(2049 * 1024 ** 2)
                self.assertEqual(service.installation_media_progress()[0], 95)

    def test_concurrent_requests_share_download_and_retry_incomplete_boot_files(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service.local_iso_storage_dir = lambda: root
            service._safe_slug = lambda value, _: value
            service.ubuntu_beagle_extract_dir = lambda _: root
            service.ensure_ubuntu_beagle_autoinstall_boot_iso = lambda *_: {}
            entered = threading.Event()
            downloads = []
            extracts = []

            def run(args, timeout=None):
                dest = Path(args[-1])
                if args[0] == "curl":
                    downloads.append(args)
                    entered.set()
                    time.sleep(0.1)
                    Path(args[-2]).write_bytes(b"ubuntu")
                else:
                    extracts.append(args[-2])
                    dest.write_bytes(b"partial")
                    if args[-2] == "/casper/vmlinuz" and len(extracts) == 1:
                        raise subprocess.CalledProcessError(1, args)
                    dest.write_bytes(b"complete")

            service._run_checked = run
            with ThreadPoolExecutor(2) as executor:
                first = executor.submit(service.ensure_ubuntu_beagle_iso_cached, "https://example.invalid/ubuntu.iso")
                self.assertTrue(entered.wait(2))
                second = executor.submit(service.ensure_ubuntu_beagle_iso_cached, "https://example.invalid/ubuntu.iso")
                with self.assertRaises(subprocess.CalledProcessError):
                    first.result(timeout=3)
                second.result(timeout=3)
            self.assertEqual(len(downloads), 1)
            self.assertEqual(extracts.count("/casper/vmlinuz"), 2)
            self.assertEqual((root / "vmlinuz").read_bytes(), b"complete")
            self.assertEqual((root / "initrd").read_bytes(), b"complete")

    def test_selected_pool_replaces_same_size_seed_only_after_successful_copy(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        service._provider = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool = root / "pool"
            pool.mkdir()
            source = root / "beagle-ubuntu-autoinstall-vm100.iso"
            target = pool / source.name
            target.write_bytes(b"old")
            source.write_bytes(b"new")
            service._provider.list_storage_inventory.return_value = [{"storage": "iso", "path": str(pool)}]
            with mock.patch("ubuntu_beagle_provisioning.shutil.copyfile", side_effect=OSError("quota")):
                with self.assertRaises(OSError):
                    service.ensure_iso_in_storage_pool("iso", source, per_vm_seed=True)
            self.assertEqual(list(pool.iterdir()), [target])
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(service.ensure_iso_in_storage_pool("iso", source, per_vm_seed=True), target)
            self.assertEqual(target.read_bytes(), b"new")

    def test_autoinstall_boot_iso_filename_is_versioned_from_base_iso(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)

        filename = service.ubuntu_beagle_autoinstall_boot_iso_filename("ubuntu-24.04.4-live-server-amd64.iso")

        self.assertEqual(filename, "ubuntu-24.04.4-live-server-amd64-beagle-autoinstall-v2.iso")

    def test_patch_autoinstall_grub_cfg_adds_kernel_flag_to_default_entries(self) -> None:
        original = (
            'menuentry "Try or Install Ubuntu Server" {\n'
            '\tlinux\t/casper/vmlinuz  ---\n'
            '\tinitrd\t/casper/initrd\n'
            '}\n'
            'menuentry "Ubuntu Server with the HWE kernel" {\n'
            '\tlinux\t/casper/hwe-vmlinuz  ---\n'
            '\tinitrd\t/casper/hwe-initrd\n'
            '}\n'
        )

        patched = UbuntuBeagleProvisioningService.patch_autoinstall_grub_cfg(original)

        self.assertIn("\tlinux\t/casper/vmlinuz autoinstall noprompt ---", patched)
        self.assertIn("\tlinux\t/casper/hwe-vmlinuz autoinstall noprompt ---", patched)
        self.assertNotIn("\tlinux\t/casper/vmlinuz  ---", patched)

    def test_create_ubuntu_beagle_boot_iso_replays_boot_image_and_maps_grub_cfg(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local_iso_dir = root / "iso"
            local_iso_dir.mkdir()
            base_iso = local_iso_dir / "ubuntu.iso"
            base_iso.write_bytes(b"iso")
            copied_grub = root / "copied-grub.cfg"
            copied_grub.write_text(
                'menuentry "Try or Install Ubuntu Server" {\n'
                '\tlinux\t/casper/vmlinuz  ---\n'
                '}\n',
                encoding="utf-8",
            )
            commands: list[list[str]] = []

            def fake_run_checked(command, timeout=None):
                del timeout
                commands.append(list(command))
                if command[:6] == ["xorriso", "-osirrox", "on", "-indev", str(base_iso), "-extract"]:
                    Path(command[-1]).write_text(copied_grub.read_text(encoding="utf-8"), encoding="utf-8")
                return ""

            service._run_checked = fake_run_checked
            service.local_iso_storage_dir = lambda: local_iso_dir

            result = service.ensure_ubuntu_beagle_autoinstall_boot_iso(base_iso, "ubuntu.iso")

            self.assertEqual(result["boot_iso_filename"], "ubuntu-beagle-autoinstall-v2.iso")
            self.assertEqual(Path(result["boot_iso_path"]).name, "ubuntu-beagle-autoinstall-v2.iso")
            self.assertTrue(any(cmd[:5] == ["xorriso", "-dev", str(local_iso_dir / "ubuntu-beagle-autoinstall-v2.iso.part"), "-boot_image", "any"] for cmd in commands))
            remaster_cmd = next(cmd for cmd in commands if cmd[:2] == ["xorriso", "-dev"])
            self.assertIn("replay", remaster_cmd)
            self.assertIn("/boot/grub/grub.cfg", remaster_cmd)
            self.assertTrue((local_iso_dir / "ubuntu-beagle-autoinstall-v2.iso").exists())

    def test_create_ubuntu_beagle_boot_iso_handles_read_only_extracted_grub_cfg(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local_iso_dir = root / "iso"
            local_iso_dir.mkdir()
            base_iso = local_iso_dir / "ubuntu.iso"
            base_iso.write_bytes(b"iso")

            def fake_run_checked(command, timeout=None):
                del timeout
                if command[:6] == ["xorriso", "-osirrox", "on", "-indev", str(base_iso), "-extract"]:
                    grub_cfg = Path(command[-1])
                    grub_cfg.write_text(
                        'menuentry "Try or Install Ubuntu Server" {\n'
                        '\tlinux\t/casper/vmlinuz  ---\n'
                        '}\n',
                        encoding="utf-8",
                    )
                    grub_cfg.chmod(0o444)
                return ""

            service._run_checked = fake_run_checked
            service.local_iso_storage_dir = lambda: local_iso_dir

            result = service.ensure_ubuntu_beagle_autoinstall_boot_iso(base_iso, "ubuntu.iso")

            self.assertEqual(Path(result["boot_iso_path"]).stat().st_mode & 0o777, 0o644)

    def test_local_iso_storage_dir_falls_back_to_libvirt_images_dir_when_legacy_path_is_unwritable(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        with tempfile.TemporaryDirectory() as temp_dir:
            fallback = Path(temp_dir) / "libvirt-images"
            legacy = Path("/var/lib/vz/template/iso")
            service._local_iso_dir = legacy
            original_mkdir = Path.mkdir

            def fake_mkdir(path_obj, parents=False, exist_ok=False):
                if path_obj == legacy:
                    raise PermissionError("legacy proxmox iso path is not writable")
                return original_mkdir(path_obj, parents=parents, exist_ok=exist_ok)

            with mock.patch.dict("os.environ", {"BEAGLE_LIBVIRT_IMAGES_DIR": str(fallback)}):
                with mock.patch.object(Path, "mkdir", autospec=True, side_effect=fake_mkdir):
                    resolved = service.local_iso_storage_dir()

            self.assertEqual(resolved, fallback)
            self.assertEqual(service._local_iso_dir, fallback)
            self.assertTrue(fallback.is_dir())

    def test_cached_ubuntu_iso_permissions_are_repaired_for_libvirt(self) -> None:
        service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local_iso_dir = root / "iso"
            local_iso_dir.mkdir()
            cached_iso = local_iso_dir / "ubuntu.iso"
            cached_iso.write_bytes(b"iso")
            cached_iso.chmod(0o600)

            def fake_run_checked(command, timeout=None):
                del timeout
                if command[:6] == ["xorriso", "-osirrox", "on", "-indev", str(cached_iso), "-extract"]:
                    Path(command[-1]).write_text("asset", encoding="utf-8")
                elif command[:2] == ["xorriso", "-dev"]:
                    pass
                return ""

            service._run_checked = fake_run_checked
            service.local_iso_storage_dir = lambda: local_iso_dir
            service.ubuntu_beagle_extract_dir = lambda _iso_filename: root / "extract"
            service._safe_slug = lambda value, _fallback: value
            service.ubuntu_beagle_extract_dir("ubuntu.iso").mkdir()

            service.ensure_ubuntu_beagle_iso_cached("https://example.invalid/ubuntu.iso")

            self.assertEqual(cached_iso.stat().st_mode & 0o777, 0o644)


if __name__ == "__main__":
    unittest.main()
