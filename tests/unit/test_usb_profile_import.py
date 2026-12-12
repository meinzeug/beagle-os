"""Import generated VM profiles without executing a dashboard script or data."""

import base64
import importlib.util
import json
import os
import shlex
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
USB = ROOT / "thin-client-assistant" / "usb"
SPEC = importlib.util.spec_from_file_location("usb_preset", USB / "usb_preset.py")
usb = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(usb)


def profile_bytes() -> bytes:
    return (
        b"# Auto-generated Beagle OS VM preset\n"
        b"PVE_THIN_CLIENT_PRESET_BEAGLE_VMID=296\n"
        b"PVE_THIN_CLIENT_PRESET_PROFILE_NAME='Sam'\"'\"'s desk'\n"
        b"PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PASSWORD='quoted=two $test'\n"
    )


@pytest.mark.parametrize("extension", ("sh", "ps1"))
@pytest.mark.parametrize("variant", ("live-usb", "usb-installer"))
def test_read_dashboard_writer_as_data_and_cache_privately(tmp_path, extension, variant):
    b64 = base64.b64encode(profile_bytes()).decode()
    line = (
        'PVE_THIN_CLIENT_PRESET_B64="${PVE_THIN_CLIENT_PRESET_B64:-' + b64 + '}"'
        if extension == "sh" else '$DefaultPresetBase64 = "' + b64 + '"'
    )
    writer = tmp_path / f"pve-thin-client-{variant}-vm-296.{extension}"
    writer.write_bytes((line + "\r\nexit 1\r\n").encode())
    profile = usb.profile_from_writer(writer)
    assert profile["PVE_THIN_CLIENT_PRESET_PROFILE_NAME"] == "Sam's desk"
    state = tmp_path / "run"
    usb.cache_profile(profile, state)
    cached = state / "bundled-preset.env"
    assert stat.S_IMODE(cached.stat().st_mode) == 0o600
    assert usb.parse_profile(cached.read_bytes()) == profile
    assert (state / "bundled-preset.source").read_text().strip() == "usb-profile"
    with pytest.raises(ValueError):
        usb.cache_profile(profile, state)
    writer.write_text(line + "\n" + line + "\n")
    with pytest.raises(ValueError):
        usb.profile_from_writer(writer)
    writer.write_text(line + "\n")
    with pytest.raises(ValueError):
        usb.profile_from_writer(writer.rename(tmp_path / writer.name.replace("296", "100")))


@pytest.mark.parametrize("payload", [
    b"PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE='invalid host'",
    b"PVE_THIN_CLIENT_PRESET_NETWORK_MODE=static",
    b"export OTHER=1", b"PVE_THIN_CLIENT_PRESET_A=1\nPVE_THIN_CLIENT_PRESET_A=2",
    b"PVE_THIN_CLIENT_PRESET_A='unterminated", b"PVE_THIN_CLIENT_PRESET_A=one two",
    b"PVE_THIN_CLIENT_PRESET_A=1\0", b"", b"X" * (256 * 1024 + 1),
])
def test_malformed_profiles_are_rejected(payload):
    with pytest.raises(ValueError):
        usb.parse_profile(payload)


def test_only_unmounted_removable_fat_usb_devices_are_read():
    stick = {"type": "disk", "tran": "usb", "rm": True, "children": [
        {"path": "/dev/sdb1", "type": "part", "fstype": "vfat", "mountpoints": [None]},
        {"path": "/dev/sdb2", "type": "part", "fstype": "ext4", "mountpoints": [None]},
        {"path": "/dev/sdb3", "type": "part", "fstype": "vfat", "mountpoints": ["/run/live/medium"]},
    ]}
    disks = [stick, dict(stick, tran="nvme"), dict(stick, rm=False)]
    assert list(usb.removable_volumes(disks)) == ["/dev/sdb1"]


def test_import_excludes_profile_stick_even_without_an_internal_disk(tmp_path):
    installer = (USB / "pve-thin-client-local-installer.sh").read_text()
    function = installer[installer.index("print_target_disks_json()"):installer.index("choose_target_disk()")]
    lsblk = tmp_path / "lsblk"
    lsblk.write_text("#!/bin/sh\n" + """echo 'NAME="sda" SIZE="8G" TYPE="disk" RM="1" RO="0" TRAN="usb"'\n""")
    lsblk.chmod(0o700)
    assert subprocess.check_output(
        ["bash", "-ec", function + "\ncurrent_live_disk() { echo /dev/sr0; }\nPRESET_SOURCE=usb-profile print_target_disks_json"],
        text=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
    ).strip() == "[]"


def test_shell_metacharacters_survive_profile_import_and_installed_config(tmp_path):
    special = """Sam's "office" \\ $HOME `printf test` = $5"""
    profile = tmp_path / "vm.env"
    profile.write_text("PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD=" + shlex.quote(special) + "\n")
    installer = (USB / "pve-thin-client-local-installer.sh").read_text()
    load = installer[installer.index("load_embedded_preset()"):installer.index("cache_bundled_preset()")]
    result = subprocess.check_output(
        ["bash", "-euc", load + r"""
log_msg() { :; }
persist_logs_to_medium() { :; }
PRESET_LOAD_RETRIES=1 PRESET_LOAD_RETRY_DELAY=0
PRESET_FILE="$1" SCRIPT_DIR="$2"
load_embedded_preset
test "$PRESET_ACTIVE" = 1
MODE=BEAGLE_STREAM_CLIENT RUNTIME_PASSWORD="$PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD" \
  BEAGLE_STREAM_SERVER_PASSWORD="$PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD" \
  "$SCRIPT_DIR/../installer/write-config.sh" "$3"
source "$3/local-auth.env"
source "$3/credentials.env"
printf '%s\n%s' "$PVE_THIN_CLIENT_RUNTIME_PASSWORD" "$PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_PASSWORD"
""", "test", profile, USB, tmp_path / "config"],
        text=True,
    )
    assert result == f"{special}\n{special}"


def test_import_requests_partition_tree_and_reads_fat_partition_read_only(tmp_path, monkeypatch):
    partition = {"path": "/dev/sdb1", "type": "part", "fstype": "vfat", "mountpoints": [None]}
    disk = {"path": "/dev/sdb", "type": "disk", "tran": "usb", "rm": True}
    directory = tmp_path / "mount"
    directory.mkdir()
    writer = directory / "pve-thin-client-usb-installer-vm-296.ps1"
    actions = []

    def devices(args, **kwargs):
        assert args[0] == "lsblk"
        # Without NAME, lsblk only nests partitions when asked explicitly.
        if "--tree" in args or "NAME" in args[-1].split(","):
            return json.dumps({"blockdevices": [{**disk, "children": [partition]}]})
        return json.dumps({"blockdevices": [disk, partition]})

    def mount(args, **kwargs):
        actions.append(args[0])
        assert args[-1] == str(directory)
        if args[0] == "mount":
            assert args[-2] == partition["path"]
            assert {"ro", "noexec", "nosuid", "nodev"} <= set(args[args.index("-o") + 1].split(","))
            writer.write_text('$DefaultPresetBase64 = "' + base64.b64encode(profile_bytes()).decode() + '"\n')
        else:
            assert args[0] == "umount"
            writer.unlink()
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(usb.tempfile, "mkdtemp", lambda **kwargs: str(directory))
    monkeypatch.setattr(usb.subprocess, "check_output", devices)
    monkeypatch.setattr(usb.subprocess, "run", mount)
    assert usb.find_usb_profile()["PVE_THIN_CLIENT_PRESET_BEAGLE_VMID"] == "296"
    assert actions == ["mount", "umount"]
    assert not directory.exists()
