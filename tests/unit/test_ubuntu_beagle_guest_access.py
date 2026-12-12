import base64
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "beagle-host" / "services"))
from ubuntu_beagle_provisioning import UbuntuBeagleProvisioningService


def render_seed(directory, username, password_hash, **policy):
    host = ROOT / "beagle-host"
    service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
    service._template_dir = host / "templates/ubuntu-beagle"
    service._resolve_ubuntu_beagle_desktop = lambda name: {"id": name}
    service.resolve_desktop_wallpaper_asset = lambda name: {}
    service._beagle_desktop_profile_refresh_script = host / "bin/beagle-desktop-profile-refresh"
    service._beagle_guest_updater_script = host / "bin/beagle-guest-updater"
    service._beagle_thinclient_admin_script = host / "netbridge/beagle-thinclient-admin"
    service._beagle_thinclient_admin_desktop_file = host / "netbridge/beagle-thinclient-admin.desktop"
    service._beagle_netbridge_tray_script = host / "netbridge/beagle-netbridge-tray"
    service._configure_beagle_stream_server_guest_script = ROOT / "scripts/configure-beagle-stream-server-guest.sh"
    service._default_usb_tunnel_port = lambda vmid: 43000 + vmid
    service._default_usb_audio_input_port = lambda vmid: 43100 + vmid
    service._usb_tunnel_attach_host = "192.168.123.1"
    service._public_manager_url = "https://manager.invalid"
    service._version = "test"
    service._ubuntu_beagle_beagle_stream_server_url = "https://manager.invalid/runtime"
    service._ubuntu_beagle_stream_server_sha256 = ""
    service._manager_pinned_pubkey = ""
    service._ubuntu_beagle_tokens_dir = lambda: directory
    service.local_iso_storage_dir = lambda: directory
    service._run_checked = lambda *args, **kwargs: None
    service.build_ubuntu_beagle_seed_iso(
        vmid=321, hostname="desktop-321", guest_user=username, guest_password_hash=password_hash,
        identity_locale="de_DE.UTF-8", identity_keymap="de", desktop_id="classic",
        desktop_session="plasma", desktop_packages=[], software_packages=[], package_presets=[],
        network_mac="52:54:00:00:01:41", beagle_stream_server_user="stream",
        beagle_stream_server_password="test", beagle_stream_server_token="test",
        beagle_stream_server_port=47989, endpoint_token="test", node="test",
        callback_url="https://manager.invalid/complete", **policy,
    )
    return yaml.safe_load((directory / "seed/321/user-data").read_text())["autoinstall"]


@pytest.mark.parametrize("policy,admin", [({}, False), ({"guest_access": "vm-admin"}, True)])
def test_rental_seed(tmp_path, policy, admin):
    install = render_seed(tmp_path, "yes", "$6$synthetic", **policy)
    assert install["storage"] == {"layout": {"name": "lvm", "sizing-policy": "all"}}
    account, = install["user-data"]["users"]
    assert account["name"] == "yes"
    assert account["passwd"] == "$6$synthetic"
    assert account["lock_passwd"] is False
    assert account["sudo"] is None
    assert set(account["groups"]) == {"audio", "video", "dialout", "plugdev"} | ({"sudo"} if admin else set())
    assert "identity" not in install
    assert install["user-data"]["disable_root"] is True
    program = install["user-data"]["write_files"][0]
    assert program["permissions"] == "0700"
    assert ('GUEST_ACCESS="vm-admin"' if admin else 'GUEST_ACCESS="managed"') in program["content"]
    # Installer refuses existing system users/groups before customer creation.
    guard = install["late-commands"][0]
    for name in ("root", "sudo"):
        assert subprocess.run([*guard[4:-1], name], capture_output=True).returncode == 1


@pytest.mark.parametrize("policy", ["administrator", None, True, ["managed"]])
def test_bad_access_fails_before_allocation(policy):
    service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
    with pytest.raises(ValueError, match="guest_access"):
        service.create_ubuntu_beagle_vm({"guest_access": policy})


def test_reconfiguration_cannot_change_existing_guest_policy():
    service = UbuntuBeagleProvisioningService.__new__(UbuntuBeagleProvisioningService)
    with pytest.raises(ValueError, match="provisioning"):
        service.update_ubuntu_beagle_vm(123, {"guest_access": "vm-admin"})


@pytest.mark.parametrize('ports,expected', [
    (None, 53321),
    ({'usb_tunnel_port': 44001, 'usb_tunnel_audio_input_port': 44101, 'usb_tunnel_camera_port': 39442}, 39442),
])
def test_seed_installs_camera_receiver_for_assigned_port(tmp_path, ports, expected):
    install = render_seed(tmp_path, 'customer', '$6$synthetic', tunnel_ports=ports)
    files = {f['path']: f for f in install['user-data']['write_files']}
    config = files['/etc/beagle/camera-receive.env']['content'].splitlines()
    assert f'BEAGLE_CAMERA_STREAM_PORT={expected}' in config
    assert 'BEAGLE_CAMERA_STREAM_HOST=192.168.123.1' in config
    for target in ('/usr/local/bin/beagle-camera-receive', '/etc/systemd/system/beagle-camera-receive.service'):
        assert base64.b64decode(files[target]['content']) == (ROOT / 'scripts/lib' / Path(target).name).read_bytes()
    firstboot = files['/usr/local/sbin/beagle-ubuntu-firstboot.sh']['content']
    assert 'ffmpeg v4l2loopback-dkms v4l2loopback-utils' in firstboot
    assert 'systemctl enable --now beagle-usb-attach.service beagle-camera-receive.service' in firstboot
