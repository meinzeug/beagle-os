from __future__ import annotations

from pathlib import Path
import sys


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SERVICES_DIR = ROOT_DIR / "beagle-host" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from download_metadata import DownloadMetadataService


def make_service(*, port: int, dist: Path = ROOT_DIR / "dist") -> DownloadMetadataService:
    return DownloadMetadataService(
        cache_get=None,
        cache_put=None,
        dist_sha256sums_file=dist / "SHA256SUMS",
        downloads_status_file=ROOT_DIR / "dist" / "beagle-downloads-status.json",
        load_json_file=lambda _path, default: default,
        manager_pinned_pubkey="",
        public_downloads_path="/beagle-downloads",
        public_downloads_port=port,
        public_manager_url="https://srv1.beagle-os.com/beagle-api",
        public_server_name="srv1.beagle-os.com",
        public_update_base_url="https://srv1.beagle-os.com/beagle-updates",
        version="test",
    )


def test_download_metadata_omits_default_https_port_from_hosted_urls() -> None:
    service = make_service(port=443)

    assert service.public_installer_iso_url() == "https://srv1.beagle-os.com/beagle-updates/beagle-os-installer-amd64.iso"
    assert service.public_payload_latest_download_url() == "https://srv1.beagle-os.com/beagle-downloads/pve-thin-client-usb-payload-latest.tar.gz"


def test_download_metadata_keeps_non_default_https_port_in_hosted_urls() -> None:
    service = make_service(port=9443)

    assert service.public_installer_iso_url() == "https://srv1.beagle-os.com/beagle-updates/beagle-os-installer-amd64.iso"


def test_update_payload_metadata_prefers_published_latest_payload_url() -> None:
    service = DownloadMetadataService(
        cache_get=None,
        cache_put=None,
        dist_sha256sums_file=ROOT_DIR / "dist" / "missing-SHA256SUMS",
        downloads_status_file=ROOT_DIR / "dist" / "beagle-downloads-status.json",
        load_json_file=lambda _path, default: {
            "version": "8.3.3",
            "payload_url": "https://srv1.beagle-os.com/beagle-downloads/pve-thin-client-usb-payload-v8.3.3.tar.gz",
            "payload_filename": "pve-thin-client-usb-payload-v8.3.3.tar.gz",
            "payload_sha256": "abc123",
        },
        manager_pinned_pubkey="",
        public_downloads_path="/beagle-downloads",
        public_downloads_port=443,
        public_manager_url="https://srv1.beagle-os.com/beagle-api",
        public_server_name="srv1.beagle-os.com",
        public_update_base_url="https://beagle-os.com/beagle-updates",
        version="test",
    )

    payload = service.update_payload_metadata("8.3.3")

    assert payload["filename"] == "pve-thin-client-usb-payload-v8.3.3.tar.gz"
    assert payload["payload_url"] == "https://srv1.beagle-os.com/beagle-downloads/pve-thin-client-usb-payload-v8.3.3.tar.gz"
    assert payload["payload_sha256"] == "abc123"


def test_update_payload_metadata_ignores_external_url_and_serves_connected_host(tmp_path) -> None:
    service = DownloadMetadataService(
        cache_get=None, cache_put=None,
        dist_sha256sums_file=tmp_path / 'SHA256SUMS',
        downloads_status_file=tmp_path / 'status.json',
        load_json_file=lambda _p, _d: {
            'version': '8.3.20',
            'payload_url': 'https://beagle-os.com/beagle-updates/stale.tar.gz',
            'payload_filename': 'pve-thin-client-usb-payload-latest.tar.gz',
            'payload_sha256': 'a' * 64,
            'payload_size': 1432246878,
        },
        manager_pinned_pubkey='host-pin', public_downloads_path='/beagle-downloads',
        public_downloads_port=443, public_manager_url='https://srv1.beagle-os.com/beagle-api',
        public_server_name='srv1.beagle-os.com', public_update_base_url='https://beagle-os.com/beagle-updates', version='8.3.20',
    )
    payload = service.update_payload_metadata('8.3.20')
    assert payload['payload_url'] == 'https://srv1.beagle-os.com/beagle-downloads/pve-thin-client-usb-payload-latest.tar.gz'
    assert payload['sha256sums_url'] == 'https://srv1.beagle-os.com/beagle-downloads/SHA256SUMS'
    assert payload['payload_pinned_pubkey'] == 'host-pin'
    assert payload['payload_sha256'] == 'a' * 64
    assert payload['payload_size'] == 1432246878
    assert not service.update_payload_metadata('../untrusted')['payload_url']

def test_installer_follows_current_verified_local_live_assets(tmp_path: Path) -> None:
    service = make_service(port=443, dist=tmp_path)
    live = tmp_path / "pve-thin-client-installer/live"
    live.mkdir(parents=True)
    (live / "SHA256SUMS").write_bytes(b"first manifest")
    iso = tmp_path / "beagle-os-installer-amd64.iso"
    iso.write_bytes(b"published image")
    (tmp_path / (iso.name + ".live.sha256")).write_bytes(b"first manifest")
    assert "/beagle-downloads/" in service.public_installer_iso_url()
    (live / "SHA256SUMS").write_bytes(b"new manifest")
    assert "/beagle-updates/" in service.public_installer_iso_url()
