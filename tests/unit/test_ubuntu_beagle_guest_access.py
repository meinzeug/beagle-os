import base64
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "beagle-host" / "services"))
from ubuntu_beagle_provisioning import UbuntuBeagleProvisioningService


def render_seed(directory, username, password_hash, manager_pin="", **policy):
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
    service._manager_pinned_pubkey = manager_pin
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


def test_seed_installs_canonical_microphone_bridge_for_assigned_port(tmp_path):
    ports = {'usb_tunnel_port': 44001, 'usb_tunnel_audio_input_port': 44101}
    install = render_seed(tmp_path, 'customer', '$6$synthetic', tunnel_ports=ports)
    files = {f['path']: f for f in install['user-data']['write_files']}
    bridge = files['/usr/local/bin/beagle-tc-mic-bridge']
    assert bridge['permissions'] == '0755'
    assert base64.b64decode(bridge['content']) == (ROOT / 'scripts/lib/beagle-tc-mic-bridge').read_bytes()
    firstboot = files['/usr/local/sbin/beagle-ubuntu-firstboot.sh']['content']
    assert 'local mic_bridge_port="44101"' in firstboot
    assert 'Environment=BEAGLE_TC_MIC_BRIDGE_HOST=192.168.123.1' in firstboot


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


MANAGER_PIN = "sha256//" + "A" * 43 + "="
RECONFIGURE = ROOT / "scripts/configure-beagle-stream-server-guest.sh"


@pytest.mark.parametrize("pin", ["", MANAGER_PIN])
def test_stream_broker_uses_the_provisioned_manager_pin(tmp_path, pin):
    install = render_seed(tmp_path, "customer", "$6$synthetic", manager_pin=pin)
    script = install["user-data"]["write_files"][0]["content"]
    assert f'CALLBACK_PINNED_PUBKEY="{pin}"' in script
    assert "EnvironmentFile=-/etc/beagle/stream-server.env" in script
    broker = script.split("write_beagle_stream_server_broker_env() {", 1)[1].split("\n}", 1)[0]
    assert "BEAGLE_MANAGER_PINNED_PUBKEY=${CALLBACK_PINNED_PUBKEY}" in broker
    assert "BEAGLE_TLS_INSECURE" not in broker


def run_reconfigure_env(tmp_path, *args):
    source = RECONFIGURE.read_text()
    functions = source[source.index("write_beagle_stream_server_broker_env() {"):source.index("qm_guest_exec_sync() {")]
    script = """set -eu
DESKTOP_PACKAGES=()
IDENTITY_LOCALE=de_DE.UTF-8
VMID=321
BEAGLE_STREAM_SERVER_TOKEN=test
BEAGLE_MANAGER_URL=https://manager.invalid/beagle-api
BEAGLE_MANAGER_PINNED_PUBKEY=
""" + functions.replace("/etc/beagle", str(tmp_path / "beagle")) + """
parse_args "$@"
bash -eu <<EOF
VMID=$(printf '%q' "$VMID")
BEAGLE_STREAM_SERVER_TOKEN=$(printf '%q' "$BEAGLE_STREAM_SERVER_TOKEN")
BEAGLE_MANAGER_URL=$(printf '%q' "$BEAGLE_MANAGER_URL")
BEAGLE_MANAGER_PINNED_PUBKEY=$(printf '%q' "$BEAGLE_MANAGER_PINNED_PUBKEY")
$(declare -f write_beagle_stream_server_broker_env)
write_beagle_stream_server_broker_env
EOF
"""
    return subprocess.run(["bash", "-s", "--", *args], input=script, capture_output=True, text=True)


def test_reconfigure_guest_keeps_the_pin_for_the_same_manager_only(tmp_path):
    source = RECONFIGURE.read_text()
    assert "$(declare -f write_beagle_stream_server_broker_env)" in source
    assert "BEAGLE_MANAGER_PINNED_PUBKEY=" in source.split("guest_script=\"$(cat <<EOF", 1)[1]
    result = run_reconfigure_env(tmp_path, "--beagle-manager-pinned-pubkey", MANAGER_PIN)
    assert result.returncode == 0, result.stderr
    target = tmp_path / "beagle/stream-server.env"
    assert target.stat().st_mode & 0o777 == 0o600
    assert f"BEAGLE_MANAGER_PINNED_PUBKEY={MANAGER_PIN}" in target.read_text().splitlines()
    assert run_reconfigure_env(tmp_path).returncode == 0
    assert f"BEAGLE_MANAGER_PINNED_PUBKEY={MANAGER_PIN}" in target.read_text().splitlines()
    assert run_reconfigure_env(tmp_path, "--beagle-manager-url", "https://other.invalid").returncode == 0
    assert MANAGER_PIN not in target.read_text()


@pytest.mark.parametrize("invalid", ["sha256//bad", MANAGER_PIN + "\nOTHER=1", "/tmp/file.pem"])
def test_invalid_manager_pin_cannot_replace_broker_configuration(tmp_path, invalid):
    target = tmp_path / "beagle/stream-server.env"
    target.parent.mkdir()
    target.write_text("unchanged\n")
    result = run_reconfigure_env(tmp_path, "--beagle-manager-pinned-pubkey", invalid)
    assert result.returncode != 0
    assert target.read_text() == "unchanged\n"


def test_plasma_startup_budget_and_same_version_server_repair(tmp_path):
    install = render_seed(tmp_path, "customer", "$6$synthetic")
    script = install["user-data"]["write_files"][0]["content"]
    repair = RECONFIGURE.read_text()
    for guest in (script, repair):
        assert "/etc/systemd/user/plasma-krunner.service.d/60-beagle-start.conf" in guest
        assert "[Service]\nTimeoutStartSec=30s\n" in guest
        install_line, = [line for line in guest.splitlines()
                         if "apt-get install" in line and "beagle-stream-server.deb" in line]
        assert "--reinstall" in install_line
        assert guest.index("Checksum mismatch for beagle-stream-server package") < guest.index(install_line)
