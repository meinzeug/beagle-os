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

    args = SimpleNamespace(offline_install=True, firmware="bios", stick=tmp_path / "stick.raw", iso_medium=None,
                           timeout=1, disk_bus="virtio", usb_controller="xhci")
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


@pytest.mark.parametrize("installed", [False, True])
def test_health_probe_allows_unreachable_broker_but_rejects_bad_runtime_and_wrong_slot(tmp_path, installed):
    import json
    import subprocess
    import sys

    def write(name, content):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def verify():
        result = subprocess.run(
            [sys.executable, "-I", "-c", usb.HEALTH_PROBE, str(tmp_path), "disk" if installed else "live"],
            capture_output=True, timeout=5,
        )
        return result.returncode == 0

    status = {
        "state": "current" if installed else "disabled", "health_failure": False,
        "rollback_recommended": False, "current_version": "8.3.20", "current_slot": "a",
        "pending_reboot": False, "pending_confirm": False,
    }
    health = ("autologin_state=active\nbeagle_stream_client_binary=1\nbeagle_stream_binary=1\n"
              "connectivity_issues=broker session unreachable\n")
    manifest = "run/live/medium/pve-thin-client/state/install-manifest.json"
    write("etc/beagle-os/build-info", "PROJECT_VERSION=8.3.20\n")
    write("var/lib/beagle-os/update/status.json", json.dumps(status))
    if installed:
        write(manifest, json.dumps({"installed_slot": "a", "project_version": "8.3.20"}))
    assert not verify()
    write("var/lib/beagle-os/health.status", health)
    if status["state"] == "disabled":
        updater = "usr/local/sbin/beagle-update-client"
        assert not verify()
        fake_config = (
            "def load_config(): return None, {'PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED': '%s'}\n"
            "def bool_from_config(value, default): return value == '1'\n"
        )
        write(updater, fake_config % "1")
        assert not verify()
        write(updater, fake_config % "0")
    assert verify()
    for old, new in (("active", "inactive"), ("client_binary=1", "client_binary=0"), ("stream_binary=1", "stream_binary=0")):
        write("var/lib/beagle-os/health.status", health.replace(old, new))
        assert not verify()
    write("var/lib/beagle-os/health.status", health)
    for change in ({"health_failure": True}, {"rollback_recommended": True}, {"health_error": "broken"},
                   {"state": "health-failed"}, {"pending_confirm": True}, {"pending_reboot": True},
                   {"current_version": "8.3.19"}):
        write("var/lib/beagle-os/update/status.json", json.dumps({**status, **change}))
        assert not verify()
    write("var/lib/beagle-os/update/status.json", json.dumps(status))
    if installed:
        for slot, version in (("b", "8.3.20"), ("a", "8.3.19")):
            write(manifest, json.dumps({"installed_slot": slot, "project_version": version}))
            assert not verify()
    command = usb.desktop_check("bios", installed, verify_health=True)
    assert command.index("sudo -n") < command.index("echo BEAGLE_USB_DESKTOP_OK")
    assert "sudo -n" not in usb.desktop_check("bios", installed)


@pytest.mark.parametrize(("bus", "device", "partition"), [
    ("virtio", "virtio-blk-pci", "/dev/vda2"),
    ("sata", "ide-hd", "/dev/sda2"),
    ("nvme", "nvme", "/dev/nvme0n1p2"),
])
def test_scratch_disk_and_usb_controller_are_bound_to_the_selected_hardware(
    tmp_path, private_network, bus, device, partition
):
    target = tmp_path / "target.raw"
    target.touch()
    stick = tmp_path / "stick.raw"
    boot = usb.qemu_args(tmp_path, "bios", stick, target, None, disk_bus=bus, usb_controller="ehci")
    cold = usb.qemu_args(tmp_path, "bios", None, target, 22222, disk_bus=bus)
    for args in (boot, cold):
        assert "if=none,id=target,format=raw,file=target.raw" in args
        assert any(item.startswith(device + ",") and "drive=target" in item and
                   "serial=BEAGLEINSTALL" in item for item in args)
        assert ("ich9-ahci,id=ahci" in args) == (bus == "sata")
    assert "usb-ehci" in boot and "qemu-xhci" not in boot
    assert "usb-ehci" not in cold and "qemu-xhci" not in cold
    assert partition + " ext4" in usb.desktop_check("bios", True, disk_bus=bus)
    assert "/dev/sda1 vfat" in usb.desktop_check("bios", False, disk_bus=bus)
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", stick, target, None, disk_bus="/dev/sdb")
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", stick, target, None, usb_controller="usb-host")


@pytest.mark.parametrize(("bus", "unexpected"), [
    ("sata", "/dev/sdb"), ("nvme", "/dev/sda"), ("sata", "/dev/vda"),
    ("nvme", "/dev/nvme0n1 will be fully erased.\nThe disk /dev/sda"),
])
def test_wrong_disk_name_never_gets_confirmation(tmp_path, monkeypatch, bus, unexpected):
    from types import SimpleNamespace
    from unittest.mock import MagicMock, call

    args = SimpleNamespace(offline_install=True, firmware="bios", stick=tmp_path / "stick.raw", iso_medium=None,
                           timeout=1, disk_bus=bus, usb_controller="ehci")
    proc = MagicMock()
    proc.poll.return_value = None
    clock = iter([0, 0, 0, 0, 2])
    monkeypatch.setattr(usb.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(usb.time, "sleep", lambda seconds: None)
    menu = "[Beagle OS Installer]\n1) Start preset installation\nChoice:"
    network = menu + "\n[Internet Connection]\n1) offline\nChoice:"
    wrong = network + f"\nThe disk {unexpected} will be fully erased.\nType YES to continue:"
    with patch.object(usb, "guest") as launch, patch.object(usb, "console", side_effect=[menu, network, wrong]):
        launch.return_value.__enter__.return_value = proc
        with pytest.raises(RuntimeError, match="ambiguous installation disk"):
            usb.install(tmp_path, args)
        assert proc.stdin.write.call_args_list == [call(b"1\n"), call(b"1\n")]


@pytest.mark.parametrize("medium", ["usb", "dvd"])
def test_profile_disk_and_iso_are_read_only_and_absent_on_cold_boot(tmp_path, private_network, medium):
    target = tmp_path / "target.raw"
    target.touch()
    profile = tmp_path / "profile.raw"
    profile.touch()
    iso = tmp_path / "a,cache=unsafe.iso"
    iso.touch()
    boot = usb.qemu_args(tmp_path, "bios", iso, target, None, iso_medium=medium, offline_install=True)
    cold = usb.qemu_args(tmp_path, "bios", None, target, 22222)
    assert "none" == boot[boot.index("-nic") + 1]
    assert f"if=none,id=disc,format=raw,readonly=on,file={tmp_path}/a,,cache=unsafe.iso" in boot
    assert "if=none,id=profile,format=raw,readonly=on,file=profile.raw" in boot
    assert any("id=profileusb,drive=profile" in arg and "bootindex" not in arg for arg in boot)
    device = "ide-cd" if medium == "dvd" else "usb-storage"
    assert any(arg.startswith(device + ",drive=disc,") and "bootindex=1" in arg for arg in boot)
    assert "-qmp" in boot and "-qmp" not in cold
    assert not any("profile" in arg or "disc" in arg or "usb-storage" in arg for arg in cold)
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", iso, None, None, iso_medium=medium)
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", None, target, 22222, iso_medium=medium)
    profile.unlink()
    profile.symlink_to("/dev/null")
    with pytest.raises(ValueError):
        usb.qemu_args(tmp_path, "bios", iso, target, None, iso_medium=medium)


@pytest.mark.parametrize("name", ["pve-thin-client-usb-installer-vm-302.sh", "pve-thin-client-live-usb-vm-302.ps1"])
def test_profile_fat_image_is_read_back_without_running_the_writer(tmp_path, name):
    import shutil
    import subprocess
    if not all(shutil.which(tool) for tool in ("sfdisk", "mkfs.vfat", "mcopy", "mtype")):
        pytest.skip("Optional USB preparation tools")
    writer = tmp_path / name
    writer.write_bytes(b"#!/bin/sh\nexit 93\n# private test bytes\r\n")
    writer.chmod(0o600)
    assert usb.make_profile_stick(tmp_path, writer) == "302"
    image = tmp_path / "profile.raw"
    assert image.stat().st_size == 128 * 1024**2
    assert subprocess.check_output(["mtype", "-i", f"{image}@@1048576", "::/" + name]) == writer.read_bytes()
    with pytest.raises(FileExistsError):
        usb.make_profile_stick(tmp_path, writer)


def test_wrong_profile_never_confirms_installation_or_detach(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import MagicMock, call

    args = SimpleNamespace(offline_install=True, firmware="bios", stick=tmp_path / "test.iso",
                           timeout=10, disk_bus="nvme", usb_controller="xhci", iso_medium="usb",
                           profile_writer=tmp_path / "writer.sh")
    proc = MagicMock()
    proc.poll.return_value = None
    menu = "[Beagle OS Installer]\n1) Load VM profile from USB\nChoice:"
    event = menu + "\n[VM profile loaded]\nVM 303 is ready. Remove only the profile stick.\nPress ENTER to continue."
    with patch.object(usb, "guest") as launch, patch.object(usb, "console", side_effect=[menu, event]), \
            patch.object(usb, "make_profile_stick", return_value="302"), patch.object(usb, "unplug_profile") as unplug:
        launch.return_value.__enter__.return_value = proc
        with pytest.raises(RuntimeError, match="Unexpected or ambiguous VM profile"):
            usb.install(tmp_path, args)
        unplug.assert_not_called()
        assert proc.stdin.write.call_args_list == [call(b"1\n")]


@pytest.mark.parametrize("event_first", [False, True])
def test_unplug_awaits_profile_event_and_ack_in_either_order(tmp_path, event_first):
    import io
    import json
    from unittest.mock import MagicMock

    ack = b'{"return":{}}\n'
    removed = b'{"event":"DEVICE_DELETED","data":{"device":"profileusb"}}\n'
    unrelated = b'{"event":"DEVICE_DELETED","data":{"device":"unrelated"}}\n'
    stream = io.BytesIO(b'{"QMP":{}}\n' + ack + unrelated + (removed + ack if event_first else ack + removed))
    stream.close = lambda: None
    sock = MagicMock()
    sock.makefile.return_value = stream
    with patch.object(usb.socket, "socket") as create:
        create.return_value.__enter__.return_value = sock
        usb.unplug_profile(tmp_path)
    assert not stream.read()
    assert [json.loads(c.args[0]) for c in sock.sendall.call_args_list] == [
        {"execute": "qmp_capabilities", "arguments": {}},
        {"execute": "device_del", "arguments": {"id": "profileusb"}},
    ]


def test_rejected_unplug_fails_without_exposing_monitor_data(tmp_path):
    import io

    with patch.object(usb.socket, "socket") as create:
        sock = create.return_value.__enter__.return_value
        sock.makefile.return_value = io.BytesIO(
            b'{"QMP":{}}\n{"return":{}}\n{"error":{"desc":"private test data"}}\n'
        )
        with pytest.raises(RuntimeError, match="remove the VM profile stick") as error:
            usb.unplug_profile(tmp_path)
        assert "private" not in str(error.value)


@pytest.mark.parametrize("invalid", ["short", "wrong-vm", "device", "link", "oversize", "ambiguous"])
def test_profile_writer_input_rejected_before_preparing_volume(tmp_path, invalid):
    writer = tmp_path / "pve-thin-client-usb-installer-vm-302.sh"
    if invalid == "device":
        writer = Path("/dev/null")
    elif invalid == "link":
        writer.symlink_to("/dev/null")
    else:
        if invalid == "wrong-vm":
            writer = writer.with_name("pve-thin-client-usb-installer-vm-000.sh")
        elif invalid == "ambiguous":
            writer = writer.with_name("pve-thin-client-usb-installer-vm-302 (2).sh")
        with writer.open("xb") as f:
            f.truncate({"short": 0, "oversize": 2 * 1024**2 + 1}.get(invalid, 512))
    with pytest.raises(ValueError), patch.object(usb.subprocess, "run") as invoke:
        usb.make_profile_stick(tmp_path, writer)
    invoke.assert_not_called()
    assert not (tmp_path / "profile.raw").exists()
