import json
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest import mock

import sys
from pathlib import Path

PROVIDERS_DIR = Path(__file__).resolve().parents[2] / "beagle-host" / "providers"
if str(PROVIDERS_DIR) not in sys.path:
    sys.path.insert(0, str(PROVIDERS_DIR))

from beagle_host_provider import BeagleHostProvider


class BeagleHostProviderContractExtensionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.provider = BeagleHostProvider(state_dir=self._tmp.name)
        self.provider.create_vm(
            101,
            {
                "node": "beagle-0",
                "name": "vm-101",
                "status": "running",
                "scsi0": "local:20",
            },
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_inventory_read_during_stop_and_delete_cannot_restore_an_old_list(self):
        reader = BeagleHostProvider(state_dir=self._tmp.name)
        reader_started = threading.Event()
        resume_reader = threading.Event()

        def observed_poweroff(vmid):
            self.assertEqual(vmid, 101)
            reader_started.set()
            self.assertTrue(resume_reader.wait(10))
            return False

        with mock.patch.object(reader, "_libvirt_domain_running", side_effect=observed_poweroff), \
             mock.patch.object(self.provider, "_libvirt_enabled", return_value=False), \
             mock.patch.object(self.provider, "_libvirt_domain_running", return_value=True), \
             ThreadPoolExecutor(max_workers=1) as pool:
            self.provider.create_vm(100, {"status": "stopped"})
            future = pool.submit(reader.list_vms, refresh=True)
            try:
                self.assertTrue(reader_started.wait(10))
                self.provider.stop_vm(101)
                self.provider.delete_vm(101)
                self.provider.create_vm(102, {})
            finally:
                resume_reader.set()
            observed = {vm["vmid"]: vm["status"] for vm in future.result()}
            self.assertEqual(observed, {100: "stopped", 101: "stopped"})
        self.assertEqual([vm["vmid"] for vm in reader.list_vms(refresh=True)], [100, 102])

    def test_inventory_updates_from_separate_providers_preserve_other_vms(self):
        gate = threading.Barrier(8)

        def create(vmid):
            provider = BeagleHostProvider(state_dir=self._tmp.name)
            gate.wait(timeout=10)
            provider.create_vm(vmid, {})

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(create, range(102, 110)))
        rows = json.loads((Path(self._tmp.name) / "vms.json").read_text())
        self.assertEqual([row["vmid"] for row in rows], list(range(101, 110)))

    def test_corrupt_inventory_cannot_be_listed_as_empty_or_overwritten(self):
        index = Path(self._tmp.name) / "vms.json"
        damaged = index.read_bytes() + b': "old record"}]'
        index.write_bytes(damaged)
        with self.assertRaisesRegex(RuntimeError, "VM inventory"):
            self.provider.list_vms(refresh=True)
        with self.assertRaisesRegex(RuntimeError, "VM inventory"):
            self.provider.create_vm(102, {})
        self.assertEqual(index.read_bytes(), damaged)

    def test_deleting_a_sqlite_backed_vm_removes_it_from_both_stores(self):
        from core.persistence.sqlite_db import BeagleDb
        from core.repository.vm_repository import VmRepository

        db = BeagleDb(Path(self._tmp.name) / "state.db")
        db.migrate(PROVIDERS_DIR.parents[1] / "core/persistence/migrations")
        repo = VmRepository(db)
        repo.save({"vmid": 102, "node": "beagle-0", "status": "stopped"})
        provider = BeagleHostProvider(state_dir=self._tmp.name, vm_repository=repo)
        with mock.patch.object(provider, "_libvirt_enabled", return_value=False):
            provider.delete_vm(102)
        self.assertIsNone(repo.get(102))
        self.assertEqual([vm["vmid"] for vm in provider.list_vms()], [101])

    def test_rental_network_must_be_applied_before_defining_the_domain(self):
        self.provider.set_vm_options(101, {"tags": "beagle-rental"})
        with mock.patch.object(self.provider, "_run_virsh", return_value=""), \
             mock.patch.object(self.provider, "_reserve_rental_ip", return_value="192.168.123.12"), \
             mock.patch("beagle_host_provider.subprocess.run", side_effect=PermissionError) as run, \
             mock.patch.object(self.provider, "_ensure_libvirt_disk") as disk:
            with self.assertRaises(PermissionError):
                self.provider._provision_libvirt_vm(101)
        run.assert_called_once_with(
            ["/usr/bin/systemctl", "--no-ask-password", "start", "beagle-rental-network.service"],
            check=True, timeout=30,
        )
        disk.assert_not_called()

    def test_snapshot_vm_records_snapshot_metadata(self):
        msg = self.provider.snapshot_vm(101, "pre-update", description="before package update")
        self.assertIn("created snapshot pre-update", msg)
        cfg = self.provider.get_vm_config("beagle-0", 101)
        snapshots = cfg.get("_snapshots", [])
        self.assertTrue(isinstance(snapshots, list) and len(snapshots) >= 1)
        self.assertEqual(snapshots[-1]["name"], "pre-update")

    def _use_mock_libvirt(self, *, exists=True):
        for method, result in (
            ("_libvirt_enabled", True),
            ("_libvirt_domain_running", True),
            ("_libvirt_domain_exists", exists),
        ):
            patch = mock.patch.object(self.provider, method, return_value=result)
            patch.start()
            self.addCleanup(patch.stop)

    def test_failed_libvirt_snapshot_never_records_a_restore_point(self):
        self._use_mock_libvirt()
        for errors in ([RuntimeError("busy")], [RuntimeError("pflash"), RuntimeError("no space")]):
            with self.subTest(failure=str(errors[-1])), mock.patch.object(self.provider, "_run_virsh", side_effect=errors):
                with self.assertRaisesRegex(RuntimeError, str(errors[-1])):
                    self.provider.snapshot_vm(101, "failed")
                self.assertFalse(self.provider.get_vm_config("beagle-0", 101).get("_snapshots"))

    def test_snapshot_rejects_missing_libvirt_domain(self):
        self._use_mock_libvirt(exists=False)
        with self.assertRaisesRegex(RuntimeError, "domain"):
            self.provider.snapshot_vm(101, "missing")
        self.assertFalse(self.provider.get_vm_config("beagle-0", 101).get("_snapshots"))

    def test_disk_snapshot_recorded_only_after_a_successful_fallback(self):
        self._use_mock_libvirt()

        def create(*args):
            self.assertFalse(self.provider._read_vm_config("beagle-0", 101).get("_snapshots"))
            if "--disk-only" not in args:
                raise RuntimeError("pflash")
            self.assertIn("offline", args)

        with mock.patch.object(self.provider, "_run_virsh", side_effect=create) as run:
            self.provider.snapshot_vm(101, "offline")
        self.assertEqual(run.call_count, 2)
        snapshots = self.provider.get_vm_config("beagle-0", 101)["_snapshots"]
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["name"], "offline")
        self.assertEqual(snapshots[0]["snapshot_type"], "disk-only")

    def test_snapshot_delete_removes_disk_snapshot_and_keeps_metadata_on_failure(self):
        self._use_mock_libvirt()
        with mock.patch.object(self.provider, "_run_virsh", return_value=""):
            self.provider.snapshot_vm(101, "daily")
        with mock.patch.object(self.provider, "_run_virsh", side_effect=RuntimeError("busy")):
            with self.assertRaisesRegex(RuntimeError, "busy"):
                self.provider.delete_vm_snapshot(101, "daily")
        self.assertEqual(self.provider._read_vm_config("beagle-0", 101)["_snapshots"][0]["name"], "daily")
        with mock.patch.object(self.provider, "_run_virsh", return_value="") as run:
            self.provider.delete_vm_snapshot(101, "daily")
        run.assert_called_once_with("snapshot-delete", "beagle-101", "daily")
        self.assertEqual(self.provider._read_vm_config("beagle-0", 101)["_snapshots"], [])

    def test_rental_with_unavailable_libvirt_keeps_inventory_and_restore_points(self):
        self.provider.set_vm_options(101, {"beagle-rental-disk-id": "d" * 32, "_snapshots": [{"name": "daily"}]})
        with mock.patch.object(self.provider, "_libvirt_enabled", return_value=False):
            for method, args in (
                (self.provider.snapshot_vm, (101, "unwritten")),
                (self.provider.delete_vm_snapshot, (101, "daily")),
                (self.provider.reset_vm_to_snapshot, (101, "daily")),
                (self.provider.delete_vm, (101,)),
            ):
                with self.subTest(method=method.__name__), self.assertRaisesRegex(RuntimeError, "libvirt"):
                    method(*args)
        self.assertIsNotNone(self.provider._find_vm(101))
        self.assertEqual(self.provider._read_vm_config("beagle-0", 101)["_snapshots"], [{"name": "daily"}])

    def test_reset_vm_to_snapshot_uses_recorded_metadata_without_libvirt(self):
        self.provider.snapshot_vm(101, "sealed")
        msg = self.provider.reset_vm_to_snapshot(101, "sealed")
        self.assertIn("reset beagle vm 101 to snapshot sealed", msg)
        vms = self.provider.list_vms(refresh=True)
        vm = next(item for item in vms if int(item["vmid"]) == 101)
        self.assertEqual(vm.get("status"), "stopped")

    def test_reset_vm_to_snapshot_rejects_unknown_snapshot_without_libvirt(self):
        with self.assertRaises(RuntimeError):
            self.provider.reset_vm_to_snapshot(101, "sealed")

    def test_clone_vm_creates_target_vm_record(self):
        msg = self.provider.clone_vm(101, 202, name="vm-202-clone")
        self.assertIn("cloned beagle vm 101 to 202", msg)
        vms = self.provider.list_vms(refresh=True)
        ids = sorted(int(item["vmid"]) for item in vms)
        self.assertIn(202, ids)
        cfg = self.provider.get_vm_config("beagle-0", 202)
        self.assertEqual(cfg.get("name"), "vm-202-clone")

    def test_set_vm_options_preserves_beagle_metadata_keys(self):
        self.provider.set_vm_options(
            101,
            {
                "beagle-update-channel-override": "rolling",
                "beagle-update-enabled-override": "1",
                "allow-ksm": "1",
            },
        )

        cfg = self.provider.get_vm_config("beagle-0", 101)
        self.assertEqual(cfg.get("beagle-update-channel-override"), "rolling")
        self.assertEqual(cfg.get("beagle-update-enabled-override"), "1")
        self.assertNotIn("beagle_update_channel_override", cfg)
        self.assertEqual(cfg.get("allow_ksm"), "1")

    def test_get_console_proxy_returns_unavailable_without_libvirt(self):
        payload = self.provider.get_console_proxy(101)
        self.assertEqual(payload.get("provider"), "beagle")
        self.assertFalse(payload.get("available"))
        self.assertEqual(payload.get("scheme"), "vnc")

    def test_delete_vm_removes_skeleton_state_when_libvirt_domain_is_absent(self):
        with mock.patch.object(
            BeagleHostProvider,
            "_libvirt_enabled",
            return_value=True,
        ), mock.patch.object(
            self.provider,
            "_run_virsh",
            side_effect=RuntimeError("Domain not found"),
        ):
            msg = self.provider.delete_vm(101)

        self.assertIn("deleted beagle vm 101", msg)
        self.assertIsNone(self.provider._find_vm(101))
        self.assertFalse((Path(self._tmp.name) / "vm-configs" / "beagle-0" / "101.json").exists())

    def test_failed_undefine_keeps_vm_and_disk_registered_for_retry(self):
        self.provider.set_vm_options(101, {"beagle-rental-disk-id": "d" * 32})
        self._use_mock_libvirt()

        def virsh(*args):
            if args[0] == "undefine":
                raise RuntimeError("domain still has a checkpoint")
            return ""

        with mock.patch.object(self.provider, "_run_virsh", side_effect=virsh) as commands:
            with self.assertRaisesRegex(RuntimeError, "checkpoint"):
                self.provider.delete_vm(101)
        self.assertIsNotNone(self.provider._find_vm(101))
        self.assertEqual(
            [c for c in commands.mock_calls if c.args[0] in {"undefine", "vol-delete"}],
            [mock.call("undefine", "beagle-101", "--nvram", "--snapshots-metadata")],
        )

    def test_rental_volume_delete_can_be_retried_without_touching_shared_media(self):
        allocation = "a" * 32
        self.provider.set_vm_options(101, {"beagle-rental-disk-id": allocation})
        volume = f"beagle-101-{allocation}-disk.qcow2"
        volumes = ["ubuntu.iso", "beagle-101-disk.qcow2", volume]
        attempts = []

        def virsh(*args):
            if args[0] == "vol-list":
                self.assertEqual(args, ("vol-list", "--pool", "local"))
                return " Name  Path\n------\n" + "\n".join(f" {name}  /pool/{name}" for name in volumes)
            if args[0] == "vol-delete":
                self.assertEqual(args, ("vol-delete", "--pool", "local", volume))
                attempts.append(args)
                if len(attempts) == 1:
                    raise RuntimeError("volume temporarily in use")
                volumes.remove(volume)
            return ""

        with mock.patch.object(self.provider, "_libvirt_enabled", return_value=True), mock.patch.object(
            self.provider, "_libvirt_domain_exists", side_effect=[True, False]
        ), mock.patch.object(self.provider, "_resolve_disk_pool_name", return_value="local"), mock.patch.object(
            self.provider, "_run_virsh", side_effect=virsh
        ) as commands:
            with self.assertRaisesRegex(RuntimeError, "temporarily in use"):
                self.provider.delete_vm(101)
            self.assertIsNotNone(self.provider._find_vm(101))
            self.provider.delete_vm(101)
        self.assertIn(mock.call("undefine", "beagle-101", "--nvram", "--snapshots-metadata"), commands.mock_calls)
        self.assertFalse(any("--remove-all-storage" in call.args for call in commands.mock_calls))
        self.assertEqual(volumes, ["ubuntu.iso", "beagle-101-disk.qcow2"])
        self.assertIsNone(self.provider._find_vm(101))

    def test_guest_exec_bash_uses_libvirt_qemu_agent_when_available(self):
        with mock.patch.object(BeagleHostProvider, "_find_vm", return_value={"vmid": 101, "node": "beagle-0"}), mock.patch.object(
            BeagleHostProvider,
            "_libvirt_enabled",
            return_value=True,
        ), mock.patch.object(
            self.provider,
            "_run_virsh",
            return_value='{"return": {"pid": 42}}',
        ) as run_virsh:
            payload = self.provider.guest_exec_bash(101, "echo hello")

        self.assertEqual(payload.get("pid"), 42)
        self.assertEqual(run_virsh.call_args[0][0], "qemu-agent-command")
        self.assertEqual(run_virsh.call_args[0][1], "beagle-101")

    def test_guest_exec_status_uses_libvirt_qemu_agent_when_available(self):
        with mock.patch.object(BeagleHostProvider, "_find_vm", return_value={"vmid": 101, "node": "beagle-0"}), mock.patch.object(
            BeagleHostProvider,
            "_libvirt_enabled",
            return_value=True,
        ), mock.patch.object(
            self.provider,
            "_run_virsh",
            return_value='{"return": {"exited": true, "exitcode": 0, "out-data": "b2s=", "err-data": ""}}',
        ) as run_virsh:
            payload = self.provider.guest_exec_status(101, 42)

        self.assertTrue(payload.get("exited"))
        self.assertEqual(payload.get("exitcode"), 0)
        self.assertEqual(run_virsh.call_args[0][0], "qemu-agent-command")
        self.assertEqual(run_virsh.call_args[0][1], "beagle-101")

    def test_guest_exec_script_text_decodes_captured_output(self):
        with mock.patch.object(self.provider, "guest_exec_bash", return_value={"pid": 42}), mock.patch.object(
            self.provider,
            "guest_exec_status",
            return_value={"exited": True, "exitcode": 0, "out-data": "b2sK", "err-data": "ZXJyCg=="},
        ):
            exitcode, stdout, stderr = self.provider.guest_exec_script_text(101, "echo ok")

        self.assertEqual(exitcode, 0)
        self.assertEqual(stdout, "ok\n")
        self.assertEqual(stderr, "err\n")

    def test_ensure_beagle_dhcp_reservation_pins_current_lease(self):
        self.provider.create_vm(
            100,
            {
                "node": "beagle-0",
                "name": "vm-100",
                "status": "running",
                "scsi0": "local:20",
                "net0": "virtio,bridge=beagle,macaddr=52:54:00:00:00:64",
            },
        )
        calls = []

        def fake_virsh(*args, input_data=None):
            calls.append(args)
            if args[:1] == ("net-list",):
                return "beagle\n"
            if args[:1] == ("net-dumpxml",):
                return "<network><name>beagle</name></network>"
            if args[:2] == ("domifaddr", "beagle-100"):
                return " vnet0  52:54:00:00:00:64  ipv4  192.168.123.114/24\n"
            return ""

        with mock.patch.object(BeagleHostProvider, "_libvirt_enabled", return_value=True), mock.patch.object(
            self.provider, "_run_virsh", side_effect=fake_virsh
        ):
            ip = self.provider._ensure_beagle_dhcp_reservation(100)

        self.assertEqual(ip, "192.168.123.114")
        update = next(a for a in calls if a[:1] == ("net-update",))
        self.assertEqual(update[1], "beagle")
        self.assertIn("ip-dhcp-host", update)
        joined = " ".join(str(part) for part in update)
        self.assertIn("52:54:00:00:00:64", joined)
        self.assertIn("192.168.123.114", joined)

    def test_ensure_beagle_dhcp_reservation_is_idempotent(self):
        self.provider.create_vm(
            100,
            {
                "node": "beagle-0",
                "name": "vm-100",
                "status": "running",
                "scsi0": "local:20",
                "net0": "virtio,bridge=beagle,macaddr=52:54:00:00:00:64",
            },
        )

        def fake_virsh(*args, input_data=None):
            if args[:1] == ("net-list",):
                return "beagle\n"
            if args[:1] == ("net-dumpxml",):
                return (
                    "<network><name>beagle</name><ip><dhcp>"
                    "<host mac=\x27\x35\x32:54:00:00:00:64\x27 name=\x27ubuntu-beagle-100\x27 ip=\x27192.168.123.115\x27/>"
                    "</dhcp></ip></network>"
                )
            if args[:1] == ("net-update",):
                raise AssertionError("net-update must not run when reservation exists")
            return ""

        with mock.patch.object(BeagleHostProvider, "_libvirt_enabled", return_value=True), mock.patch.object(
            self.provider, "_run_virsh", side_effect=fake_virsh
        ):
            ip = self.provider._ensure_beagle_dhcp_reservation(100)

        self.assertEqual(ip, "192.168.123.115")

    def test_ensure_beagle_dhcp_reservation_uses_deterministic_fallback(self):
        self.provider.create_vm(
            105,
            {
                "node": "beagle-0",
                "name": "vm-105",
                "status": "stopped",
                "scsi0": "local:20",
                "net0": "virtio,bridge=beagle,macaddr=52:54:00:00:00:69",
            },
        )
        captured = {}

        def fake_virsh(*args, input_data=None):
            if args[:1] == ("net-list",):
                return "beagle\n"
            if args[:1] == ("net-dumpxml",):
                return "<network><name>beagle</name></network>"
            if args[:2] == ("domifaddr", "beagle-105"):
                raise RuntimeError("no lease")
            if args[:1] == ("net-update",):
                captured["update"] = args
                return ""
            return ""

        with mock.patch.object(BeagleHostProvider, "_libvirt_enabled", return_value=True), mock.patch.object(
            self.provider, "_run_virsh", side_effect=fake_virsh
        ):
            ip = self.provider._ensure_beagle_dhcp_reservation(105)

        self.assertEqual(ip, "192.168.123.9")
        self.assertIn("192.168.123.9", " ".join(str(part) for part in captured["update"]))


if __name__ == "__main__":
    unittest.main()
