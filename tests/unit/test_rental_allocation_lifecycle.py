from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "beagle-host/services"))
sys.path.insert(0, str(ROOT / "beagle-host/providers"))
from beagle_host_provider import BeagleHostProvider
from runtime_cleanup import revoke_vm_tokens
from vm_secret_store import VmSecretStoreService
from test_vm_secret_bootstrap_audio_tunnel import _service_with_usb_auth_root


def test_endpoint_revocation_matches_vm_and_node(tmp_path):
    entries = [
        {"vmid": 100, "node": "host-a", "role": "thin-client", "endpoint_id": "device-a"},
        {"vmid": 100, "node": "host-b", "role": "thin-client", "endpoint_id": "device-b"},
        {"vmid": 101, "node": "host-a", "role": "thin-client", "endpoint_id": "device-c"},
    ]
    for item in entries:
        (tmp_path / (item["endpoint_id"] + ".json")).write_text(json.dumps(item))
    devices = revoke_vm_tokens(100, "host-a", [tmp_path], lambda p, _: json.loads(p.read_text()))
    assert devices == {"device-a"}
    assert sorted(p.stem for p in tmp_path.glob("*.json")) == ["device-b", "device-c"]


def test_retired_or_owned_peripheral_ports_cannot_be_reallocated(tmp_path):
    service = _service_with_usb_auth_root(tmp_path / "usb", tmp_path / "home")
    directory = service._data_dir() / "vm-secrets"
    directory.mkdir(parents=True)
    (directory / "node-100.json").write_text(json.dumps({"usb_tunnel_audio_input_port": 43200}))
    first = service.allocate_tunnel_ports(200)
    assert 43200 not in first.values()
    assert len(set(first.values())) == 3
    service.retire_tunnel_ports(first)
    second = service.allocate_tunnel_ports(200)
    assert not set(second.values()).intersection(first.values())


def test_tunnel_key_removal_revokes_only_its_forced_command(tmp_path, monkeypatch):
    service = _service_with_usb_auth_root(tmp_path / "usb", tmp_path / "home")
    monkeypatch.setattr("os.chown", lambda *args: None)
    for vmid in (100, 101):
        service.sync_usb_tunnel_authorized_key(SimpleNamespace(node="host", vmid=vmid), {
            "usb_tunnel_public_key": f"ssh-ed25519 key-{vmid}",
            "usb_tunnel_port": 43000 + vmid, "usb_tunnel_audio_input_port": 43100 + vmid,
            "usb_tunnel_camera_port": 53000 + vmid})
    service.remove_usb_tunnel_authorized_key("host", 100)
    primary = service.usb_tunnel_authorized_keys_path().read_text()
    assert "key-100" not in primary and "key-101" in primary
    assert 'beagle-usb-tunnel-session 43101 43201 53101"' in primary
    assert (tmp_path / "home/.ssh/authorized_keys").read_text() == primary


def test_reused_rental_number_gets_a_different_volume():
    provider = object.__new__(BeagleHostProvider)
    old = provider._disk_volume_name(100, {})
    first = provider._disk_volume_name(100, {"beagle-rental-disk-id": "a" * 32})
    second = provider._disk_volume_name(100, {"beagle-rental-disk-id": "b" * 32})
    assert len({old, first, second}) == 3
    with pytest.raises(ValueError):
        provider._disk_volume_name(100, {"beagle-rental-disk-id": "../../other"})

def test_only_peripheral_reassignment_triggers_network_refresh(tmp_path):
    service = VmSecretStoreService(
        data_dir=lambda: tmp_path, safe_slug=lambda text, fallback: text, utcnow=lambda: "test",
        load_json_file=lambda path, default: json.loads(path.read_text()) if path.exists() else default,
        write_json_file=lambda path, data: path.write_text(json.dumps(data)),
    )
    marker = tmp_path / "rental-network.changed"
    for idx in range(10):
        service.save("node", 100, {"usb_tunnel_port": 43100, "note": str(idx)})
        if idx == 0:
            assert marker.is_file()
            marker.unlink()
    assert not marker.exists()
    service.save("node", 100, {"usb_tunnel_port": 43101})
    assert marker.is_file()
