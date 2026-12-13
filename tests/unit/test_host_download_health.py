"""Exercise the host checker against the exact media offered to the dashboard."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOST = "https://desk.test/beagle-downloads"
MIRROR = "https://mirror.test/stable"
ISO = "beagle-os-installer-amd64.iso"
PAYLOAD = "pve-thin-client-usb-payload-latest.tar.gz"
WRITERS = {
    "installer": "pve-thin-client-usb-installer-host-latest.sh",
    "live_usb": "pve-thin-client-live-usb-host-latest.sh",
    "installer_windows": "pve-thin-client-usb-installer-host-latest.ps1",
    "live_usb_windows": "pve-thin-client-live-usb-host-latest.ps1",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def host(tmp_path):
    scripts = tmp_path / "scripts"
    (scripts / "lib").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/lib/hosted_download_layout.sh", scripts / "lib")
    # Keep the actual environment-independent functions. Mock only the HTTP transport.
    definitions = (ROOT / "scripts/check-beagle-host.sh").read_text().split("\nload_host_env\n", 1)[0]
    entry = scripts / "probe.sh"
    entry.write_text(definitions + r'''
SERVER_NAME=desk.test
LISTEN_PORT=443
DOWNLOADS_PATH=/beagle-downloads
PUBLIC_ARTIFACT_BASE_URL=https://mirror.test/stable
DOWNLOADS_BASE_URL=https://desk.test/beagle-downloads
curl() {
  local url="${!#}"
  printf '%s\n' "$url" >> "$INSTALL_DIR/requests"
  [[ "$url" != "$PUBLIC_ARTIFACT_BASE_URL/"* && "$url" != "$BROKEN" ]]
}
check_endpoint_media
if ! check_status_json; then record_failure; fi
exit "$FAILURES"
''')
    dist = tmp_path / "dist"
    live = dist / "pve-thin-client-installer" / "live"
    live.mkdir(parents=True)
    manifest = ""
    for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
        (live / name).write_bytes(name.encode())
        manifest += f"{digest(name.encode())}  {name}\n"
    (live / "SHA256SUMS").write_text(manifest)
    (dist / (ISO + ".live.sha256")).write_text(manifest)
    (tmp_path / "VERSION").write_text("1.2.3\n")
    state = {
        "server_name": "desk.test", "version": "1.2.3", "listen_port": 443,
        "downloads_path": "/beagle-downloads", "installer_iso_url": HOST + "/" + ISO,
    }
    for field in ("bootstrap", "payload"):
        state[field + "_url"] = HOST + f"/pve-thin-client-usb-{field}-v1.2.3.tar.gz"
        state[field + "_size"] = len(PAYLOAD)
        state[field + "_sha256"] = digest(PAYLOAD.encode())
    for field, name in WRITERS.items():
        state[field + "_filename"] = name
        state[field + "_url"] = HOST + "/" + name
        state[field + "_size"] = len(name)
    state["installer_sha256"] = digest(WRITERS["installer"].encode())
    lines = []
    for name in [ISO, PAYLOAD, *WRITERS.values()]:
        (dist / name).write_bytes(name.encode())
        lines.append(f"{digest(name.encode())}  {name}\n")
    (dist / "SHA256SUMS").write_text("".join(lines))
    (dist / "beagle-downloads-status.json").write_text(json.dumps(state))

    def probe(*args, broken=""):
        env = dict(os.environ, INSTALL_DIR=str(tmp_path), BROKEN=broken, BEAGLE_HOST_TLS_CERT_FILE=str(tmp_path / "missing"))
        return subprocess.run(
            ["bash", str(entry), *args], env=env, text=True, capture_output=True, check=False, timeout=8,
        )

    return dist, probe


def test_local_media_checks_every_writer_and_reports_unavailable_standby(host):
    dist, probe = host
    result = probe()
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("WARN standby mirror") == 2
    urls = (dist.parent / "requests").read_text().splitlines()
    for name in [ISO, PAYLOAD, *WRITERS.values(), "SHA256SUMS", "beagle-downloads-status.json"]:
        assert HOST + "/" + name in urls
    assert MIRROR + "/" + ISO in urls
    assert probe("--require-public-mirror").returncode == 2


def test_mirror_outage_is_fatal_without_a_matching_local_iso(host):
    dist, probe = host
    (dist / (ISO + ".live.sha256")).unlink()
    (dist / "pve-thin-client-installer/live/SHA256SUMS").unlink()
    path = dist / "beagle-downloads-status.json"
    state = json.loads(path.read_text())
    state["installer_iso_url"] = MIRROR + "/" + ISO
    path.write_text(json.dumps(state))
    result = probe()
    assert result.returncode == 2
    assert "WARN standby" not in result.stdout
    assert MIRROR + "/" + ISO in result.stdout


@pytest.mark.parametrize("filename", [*WRITERS.values(), PAYLOAD, ISO])
def test_unavailable_or_damaged_host_media_fails_validation(host, filename):
    dist, probe = host
    assert probe(broken=HOST + "/" + filename).returncode == 1
    # Keep file size unchanged to ensure a digest mismatch alone is sufficient.
    (dist / filename).write_bytes(b"!" * len(filename))
    result = probe()
    assert result.returncode == 1
    assert "mismatch" in result.stderr


def test_inconsistent_iso_identity_fails_even_when_the_file_is_present(host):
    dist, probe = host
    (dist / (ISO + ".live.sha256")).write_bytes(b"other")
    result = probe()
    assert result.returncode > 0
    assert "ISO and live manifest disagree" in result.stdout
    assert "WARN standby" not in result.stdout



@pytest.mark.parametrize("filename", ["vmlinuz", "initrd.img", "filesystem.squashfs"])
def test_corrupt_live_file_fails_even_with_unchanged_manifest_and_iso(host, filename):
    dist, probe = host
    (dist / "pve-thin-client-installer/live" / filename).write_bytes(b"!" * len(filename))
    result = probe()
    assert result.returncode == 1
    assert f"live {filename} missing or checksum mismatch" in result.stderr


@pytest.mark.parametrize("defect", ["duplicate", "omitted", "path", "invalid-bytes"])
def test_live_manifest_rejects_unexpected_or_ambiguous_names(host, defect):
    dist, probe = host
    live = dist / "pve-thin-client-installer/live/SHA256SUMS"
    lines = live.read_bytes().splitlines(keepends=True)
    if defect == "duplicate":
        lines[-1] = lines[0]
    elif defect == "omitted":
        lines.pop()
    elif defect == "path":
        lines[0] = lines[0].replace(b"vmlinuz", b"../vmlinuz")
    else:
        lines[0] = b"\xff\n"
    for path in (live, dist / (ISO + ".live.sha256")):
        path.write_bytes(b"".join(lines))
    result = probe()
    assert result.returncode == 1
    assert "invalid or unreadable live SHA256SUMS" in result.stderr


def test_optional_server_installer_must_boot_match_and_be_reachable(host):
    dist, probe = host
    name = "beagle-os-server-installer-amd64.iso"
    installer = dist / name
    # Stub the offline boot-record inspection, keeping HTTP, file selection
    # and hashing independently observable in the host probe.
    helper = dist.parent / "scripts/check-server-iso-boot.sh"
    helper.write_text('#!/bin/bash\n[[ "$(cat "$1")" == bootable* ]]\n')
    helper.chmod(0o755)
    installer.write_bytes(b"bootable image")
    assert probe().returncode == 1  # unlisted
    with (dist / "SHA256SUMS").open("a") as sums:
        sums.write(f"{digest(installer.read_bytes())}  {name}\n")
    assert probe().returncode == 0
    assert HOST + "/" + name in (dist.parent / "requests").read_text().splitlines()
    assert probe(broken=HOST + "/" + name).returncode == 1
    installer.write_bytes(b"bootable but different image")
    assert probe().returncode == 1
    installer.write_bytes(b"data only")
    manifest = dist / "SHA256SUMS"
    lines = [line for line in manifest.read_text().splitlines() if not line.endswith(name)]
    lines.append(f"{digest(installer.read_bytes())}  {name}")
    manifest.write_text("\n".join(lines) + "\n")
    assert probe().returncode == 1
    installer.unlink()
    assert probe().returncode == 1  # still listed
