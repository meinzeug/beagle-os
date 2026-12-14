import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "beagle-host/services"), str(ROOT / "beagle-host/providers")]
from ubuntu_beagle_provisioning import UbuntuBeagleProvisioningService
from beagle_host_provider import BeagleHostProvider


class InstallerHandoffTests(unittest.TestCase):
    def setUp(self):
        self.service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
        self.service._utcnow = lambda: "now"
        self.service._provider = Mock()
        self.service._provider.installer_shutdown_confirmed.return_value = False
        self.service._provider.installer_disk_boot_running.return_value = False
        self.service._find_vm = Mock(return_value=SimpleNamespace(node="testnode", vmid=100))
        self.service.finalize_ubuntu_beagle_install = Mock(return_value={"cleanup": "ok"})
        self.service._invalidate_vm_cache = Mock()
        self.state = {"vmid": 100, "node": "testnode", "status": "installing", "phase": "autoinstall"}
        self.persisted = []

    def advance(self):
        return self.service.continue_ubuntu_beagle_firstboot(
            self.state, persist=lambda state: self.persisted.append(dict(state))
        )

    def test_late_command_returns_before_touching_installer_and_running_worker_waits(self):
        ack = self.service.prepare_ubuntu_beagle_firstboot(self.state)
        assert ack["cleanup"] == "pending"
        assert self.state["phase"] == "awaiting-installer-shutdown"
        self.service.finalize_ubuntu_beagle_install.assert_not_called()
        assert self.service._provider.mock_calls == []
        assert not self.advance()
        self.service.finalize_ubuntu_beagle_install.assert_not_called()
        self.service._provider.start_vm.assert_not_called()
        assert self.persisted == []

    def test_clean_guest_poweroff_detaches_then_starts_once(self):
        self.service.prepare_ubuntu_beagle_firstboot(self.state)
        self.service._provider.installer_shutdown_confirmed.return_value = True
        assert self.advance()
        self.service.finalize_ubuntu_beagle_install.assert_called_once_with(
            self.state, restart=False, require_cleanup=True
        )
        self.service._provider.start_vm.assert_called_once_with(100, timeout=None)
        self.service._provider.stop_vm.assert_not_called()
        assert self.state["phase"] == "firstboot"
        assert self.persisted[0]["cleanup"]["cleanup"] == "disk-boot-ready"
        assert not self.advance()

    def test_worker_recovery_does_not_restart_the_disk_boot(self):
        self.service.prepare_ubuntu_beagle_firstboot(self.state)
        self.state["cleanup"] = {"cleanup": "disk-boot-ready"}
        self.service._provider.installer_disk_boot_running.return_value = True
        assert self.advance()
        self.service._provider.start_vm.assert_not_called()
        self.service.finalize_ubuntu_beagle_install.assert_not_called()

    def test_a_guest_restarted_concurrently_is_not_stopped(self):
        self.service.prepare_ubuntu_beagle_firstboot(self.state)
        self.service._provider.installer_shutdown_confirmed.side_effect = [True, False]
        assert not self.advance()
        self.service._provider.start_vm.assert_not_called()
        self.service._provider.stop_vm.assert_not_called()
        assert self.state["phase"] == "awaiting-installer-shutdown"

    def test_provider_accepts_only_guest_poweroff_not_crash_or_admin_force_stop(self):
        provider = BeagleHostProvider.__new__(BeagleHostProvider)
        provider._find_local_vm = Mock(return_value={"vmid": 100})
        provider._libvirt_enabled = Mock(return_value=True)
        provider._run_virsh = Mock(side_effect=[
            "running (booted)", "paused (user)", "shut off (destroyed)",
            "shut off (crashed)", "shut off (shutdown)", RuntimeError("unavailable"),
        ])
        check = BeagleHostProvider.installer_shutdown_confirmed.__wrapped__
        assert [check(provider, 100) for _ in range(6)] == [False, False, False, False, True, False]
        assert provider._run_virsh.call_args == call("domstate", "--reason", "beagle-100")

    def test_strict_cleanup_cannot_guess_the_boot_disk_or_detach_on_missing_target(self):
        self.service._get_vm_config = Mock(return_value={"ide2": "installer", "ide3": "seed"})
        with self.assertRaises(RuntimeError):
            UbuntuBeagleProvisioningService.finalize_ubuntu_beagle_install(
                self.service, self.state, restart=False, require_cleanup=True
            )
        assert self.service._provider.mock_calls == []
