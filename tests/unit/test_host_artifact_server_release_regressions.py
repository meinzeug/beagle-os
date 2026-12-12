from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREPARE_SCRIPT = ROOT / "scripts" / "prepare-host-downloads.sh"
CHECK_SCRIPT = ROOT / "scripts" / "check-beagle-host.sh"
WATCHDOG_SCRIPT = ROOT / "scripts" / "artifact-watchdog.sh"
INSTALL_SCRIPT = ROOT / "scripts" / "install-beagle-host.sh"
SERVER_SETTINGS = ROOT / "beagle-host" / "services" / "server_settings.py"


def test_prepare_host_downloads_defaults_to_thin_client_only_host_artifacts() -> None:
    script = PREPARE_SCRIPT.read_text(encoding="utf-8")

    assert 'BEAGLE_HOST_BUILD_SERVER_RELEASE_ARTIFACTS="${BEAGLE_HOST_BUILD_SERVER_RELEASE_ARTIFACTS:-0}"' in script
    assert 'BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS="$BEAGLE_HOST_BUILD_SERVER_RELEASE_ARTIFACTS" \\' in script
    assert 'beagle-os-server-installer-amd64.iso' not in script.split('checksum_entries=(', 1)[1].split(')', 1)[0]
    assert 'Server ISO SHA256' not in script


def test_check_beagle_host_no_longer_requires_local_server_release_artifacts() -> None:
    script = CHECK_SCRIPT.read_text(encoding="utf-8")

    assert 'check_file "$INSTALL_DIR/dist/beagle-os-server-installer-amd64.iso"' not in script
    assert 'check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "beagle-os-server-installer-amd64.iso")"' not in script
    assert 'server_installer_iso_url mismatch' not in script


def test_artifact_watchdog_only_requires_host_local_endpoint_artifacts() -> None:
    script = WATCHDOG_SCRIPT.read_text(encoding="utf-8")

    assert '"beagle-os-server-installer-amd64.iso"' not in script
    assert '"Debian-1201-bookworm-amd64-beagle-server.tar.gz"' not in script


def test_install_beagle_host_no_longer_fetches_server_release_artifacts() -> None:
    script = INSTALL_SCRIPT.read_text(encoding="utf-8")

    assert 'curl -fsSLo "$dist_dir/beagle-os-server-installer-amd64.iso"' not in script
    assert 'BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS=0 \\' in script
    assert 'BEAGLE_PACKAGE_INCLUDE_ENDPOINT_INSTALLER_ISO=0 \\' in script


def test_install_beagle_host_no_longer_fetches_host_local_endpoint_iso_or_bootstrap() -> None:
    script = INSTALL_SCRIPT.read_text(encoding="utf-8")

    assert 'pve-thin-client-usb-bootstrap-v${VERSION}.tar.gz' not in script
    assert 'curl -fsSLo "$dist_dir/beagle-os-installer-amd64.iso"' not in script


def test_server_settings_required_artifacts_drop_server_release_files() -> None:
    script = SERVER_SETTINGS.read_text(encoding="utf-8")

    assert '"beagle-os-server-installer-amd64.iso"' not in script.split("_REQUIRED_ARTIFACTS = [", 1)[1].split("]", 1)[0]
    assert '"Debian-1201-bookworm-amd64-beagle-server.tar.gz"' not in script.split("_REQUIRED_ARTIFACTS = [", 1)[1].split("]", 1)[0]


def test_watchdog_can_check_first_boot_before_downloads_exist() -> None:
    unit = (ROOT / "beagle-host/systemd/beagle-artifacts-watchdog.service").read_text()
    assert "ReadOnlyPaths=-__INSTALL_DIR__/dist" in unit
    assert "ReadWritePaths=__INSTALL_DIR__/dist" not in unit


def test_watchdog_checks_advertised_media_and_respects_external_iso(tmp_path: Path) -> None:
    import json
    import subprocess
    import sys

    code = WATCHDOG_SCRIPT.read_text().split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    dist = tmp_path / "dist"
    settings = tmp_path / "settings.json"
    status = tmp_path / "status.json"
    settings.write_text(json.dumps({"artifact_watchdog_auto_repair": False}))

    def check():
        subprocess.run(
            [sys.executable, "-c", code, settings, status, tmp_path / "refresh", tmp_path / "repo",
             dist, "never-start.service"],
            check=True, timeout=10,
        )
        return json.loads(status.read_text())

    first_boot = check()
    assert first_boot["state"] == "drift"
    assert first_boot["reaction"] == "notify_only"
    dist.mkdir()
    for item in first_boot["findings"]:
        if item.startswith("missing_required:"):
            for name in item.split(":", 1)[1].split(","):
                (dist / name).write_bytes(b"test")
    advertised = {
        "installer_filename": "pve-thin-client-usb-installer-host-latest.sh",
        "live_usb_windows_filename": "pve-thin-client-live-usb-host-latest.ps1",
        "installer_iso_url": "https://mirror.invalid/releases/beagle-os-installer-amd64.iso",
        "status_url": "https://lab.invalid/beagle-downloads/beagle-downloads-status.json",
    }
    manifest = dist / "beagle-downloads-status.json"
    assert "invalid_downloads_status" in check()["findings"]
    manifest.write_text(json.dumps(advertised))
    missing = " ".join(check()["findings"])
    for name in ("SHA256SUMS", advertised["installer_filename"], advertised["live_usb_windows_filename"]):
        assert name in missing
        (dist / name).write_bytes(b"file")
    assert check()["state"] == "healthy"
    iso = dist / "beagle-os-installer-amd64.iso"
    advertised["installer_iso_url"] = "https://lab.invalid/beagle-downloads/" + iso.name
    manifest.write_text(json.dumps(advertised))
    iso.touch()
    assert iso.name in " ".join(check()["findings"])
    iso.write_bytes(b"image")
    assert check()["state"] == "healthy"
