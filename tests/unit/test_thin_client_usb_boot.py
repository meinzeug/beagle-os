"""Contract of the disposable USB acceptance test, without starting QEMU in pytest."""
import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/test-thin-client-usb-boot.py"
spec = importlib.util.spec_from_file_location("test_usb_boot", SCRIPT)
usb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usb)


@pytest.fixture()
def private_network(monkeypatch):
    monkeypatch.setattr(usb.socket, "if_nameindex", lambda: [(1, "lo")])


def test_refuse_an_external_network_even_for_a_live_boot(tmp_path, monkeypatch):
    monkeypatch.setattr(usb.socket, "if_nameindex", lambda: [(1, "lo"), (2, "eth0")])
    with pytest.raises(RuntimeError, match="PrivateNetwork"):
        usb.qemu_args(tmp_path, "bios", tmp_path / "stick.raw", None, 22222)


def test_installer_boot_cannot_expose_another_disk_or_unrestricted_network(tmp_path, private_network):
    stick = tmp_path / "stick,cache=unsafe.raw"
    target = tmp_path / "target.raw"
    target.touch()
    args = usb.qemu_args(tmp_path, "bios", stick, target, None)
    drives = [args[i + 1] for i, val in enumerate(args) if val == "-drive"]
    assert drives == [
        f"if=none,id=stick,format=raw,snapshot=on,file={tmp_path}/stick,,cache=unsafe.raw",
        "if=none,id=target,format=raw,file=target.raw",
    ]
    assert args[args.index("-nic") + 1] == "user,model=virtio-net-pci"
    assert "-nodefaults" in args
    assert "-no-reboot" in args
    assert any("removable=on" in option for option in args)
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", stick, tmp_path / "unexpected.raw", None)
    target.unlink()
    target.symlink_to("/dev/null")
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", stick, target, None)


def test_cold_boot_has_no_stick_and_only_loopback_forwarding(tmp_path, private_network):
    disk = tmp_path / "target.raw"
    disk.touch()
    args = usb.qemu_args(tmp_path, "bios", None, disk, 22222)
    assert args.count("-drive") == 1
    assert not any("usb-storage" in option or "stick" in option for option in args)
    assert "hostfwd=tcp:127.0.0.1:22222-:22" in args[args.index("-nic") + 1]
    disk_check = usb.desktop_check("bios", True)
    live_check = usb.desktop_check("uefi", False)
    assert "/dev/vda2 ext4" in disk_check and "test ! -d /sys/firmware/efi" in disk_check
    assert "/dev/sda1 vfat" in live_check and "test -d /sys/firmware/efi" in live_check
    for check in (live_check, disk_check):
        assert "ip -4 route show default" in check
        assert "systemctl is-active --quiet beagle-netbridge-agent.service" in check


@pytest.mark.parametrize("configured", [True, False])
def test_scratch_disk_and_usb_snapshot_share_a_private_directory(tmp_path, monkeypatch, private_network, configured):
    stick = tmp_path / "stick.raw"
    with stick.open("wb") as stream:
        stream.truncate(8 * 1024**3)
    password = tmp_path / "password"
    password.write_text("test-only")
    password.chmod(0o600)
    monkeypatch.setattr(usb.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(usb.os, "umask", lambda _: None)
    monkeypatch.setattr("sys.argv", [str(SCRIPT), "installer", str(stick), "--password-file", str(password)])
    if configured:
        monkeypatch.setenv("TMPDIR", str(tmp_path))
    else:
        monkeypatch.delenv("TMPDIR", raising=False)

    def install(work, args):
        assert work.parent == (tmp_path if configured else Path("/var/tmp"))
        assert work.stat().st_mode & 0o077 == 0
        target = work / "target.raw"
        target.touch()
        with patch.object(usb.subprocess, "Popen") as start, usb.guest(work, "bios", args.stick, target):
            assert start.call_args.kwargs["env"]["TMPDIR"] == str(work.resolve())
        return target

    monkeypatch.setattr(usb, "install", install)
    with patch.object(usb, "desktop") as desktop:
        usb.main()
    desktop.assert_called_once()
    assert not desktop.call_args.args[0].exists()


@pytest.mark.parametrize("fatal", usb.FATAL)
def test_console_propagates_only_known_markers(tmp_path, fatal):
    (tmp_path / "serial.log").write_text(f"private-profile-data\n{fatal}\n")
    with pytest.raises(RuntimeError) as error:
        usb.console(tmp_path)
    assert str(error.value) == f"Boot failed at {fatal}"


def test_rejects_host_devices_and_public_passwords_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(usb.os, "geteuid", lambda: 1000)
    password = tmp_path / "secret"
    password.write_text("test-only")
    password.chmod(0o644)
    raw = tmp_path / "test.raw"
    with raw.open("wb") as stream:
        stream.truncate(8 * 1024**3)
    with patch.object(usb.subprocess, "Popen") as start:
        for path in ("/dev/null", str(raw)):
            monkeypatch.setattr("sys.argv", [str(SCRIPT), "live", path, "--password-file", str(password)])
            with pytest.raises(SystemExit) as error:
                usb.main()
            assert error.value.code == 2
        start.assert_not_called()


def test_ssh_is_not_a_signal_that_the_profile_is_installed(tmp_path):
    text = "Started ssh.service\nStarting beagle-thin-client-prepare.service\n"
    assert not usb.runtime_prepared(text)
    (tmp_path / "serial.log").write_bytes(
        text.encode() + b"[ OK ] Finished \x1b[0;1;39mbeagle-thin-client-prepar...\x1b[0m\r\n"
    )
    assert usb.runtime_prepared(usb.console(tmp_path))
    assert usb.runtime_prepared("[ OK ] Finished pve-thin-client-runtime.service")


def test_offline_install_does_not_inherit_the_cold_boot_network(tmp_path, private_network):
    target = tmp_path / "target.raw"
    target.touch()
    stick = tmp_path / "stick.raw"
    offline = usb.qemu_args(tmp_path, "bios", stick, target, None, offline_install=True)
    assert offline[offline.index("-nic") + 1] == "none"
    assert not any("hostfwd" in item or "user,model=" in item for item in offline)
    cold = usb.qemu_args(tmp_path, "bios", None, target, 22222)
    assert "virtio-net-pci" in cold[cold.index("-nic") + 1]
    assert not any("usb-storage" in item for item in cold)
    for source, disk, port in [(stick, None, None), (None, target, 22222), (stick, target, 22222)]:
        with pytest.raises(ValueError, match="network adapter"):
            usb.qemu_args(tmp_path, "bios", source, disk, port, offline_install=True)


def test_wrong_menu_cannot_trigger_offline_disk_confirmation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    args = SimpleNamespace(offline_install=True, firmware="bios", stick=tmp_path / "stick.raw", timeout=1)
    proc = MagicMock()
    proc.poll.return_value = None
    clock = iter([0, 0, 0, 2])
    monkeypatch.setattr(usb.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(usb.time, "sleep", lambda seconds: None)
    menu = "[Beagle OS Installer]\n1) Start preset installation\nChoice:"
    wrong = menu + "\n[Internet Connection]\n1) ethernet\nChoice:\nThe disk /dev/vda will be fully erased.\nType YES to continue:"
    with patch.object(usb, "guest") as launch, patch.object(usb, "console", side_effect=[menu, wrong]):
        launch.return_value.__enter__.return_value = proc
        with pytest.raises(RuntimeError, match="Internet Connection"):
            usb.install(tmp_path, args)
        assert launch.call_args.kwargs["offline_install"] is True
        proc.stdin.write.assert_called_once_with(b"1\n")
