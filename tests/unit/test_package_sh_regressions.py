from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "package.sh"
ARCHIVES = ROOT / "scripts/lib/artifact_archive.sh"
LIVE_DIR = "dist/pve-thin-client-installer/live"


def _package_usb(tmp_path: Path) -> subprocess.CompletedProcess:
    # Call inside a conditional like the host's fallback path. Bash disables
    # errexit in this context, so every validation error must be propagated.
    return subprocess.run(
        ["bash", "-ec", 'source "$1"; if beagle_write_usb_payload "$2" "$3" "$4"; then exit 0; else exit 1; fi',
         "bash", str(ARCHIVES), str(tmp_path / "payload.tar.gz"), str(tmp_path / "repo"), str(tmp_path / "stage")],
        capture_output=True, text=True, check=False,
    )


def _usb_inputs(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for path in ("scripts/helper", "third_party/driver", "thin-client-assistant/usb/writer.sh",
                 "README.md", "LICENSE", "CHANGELOG.md", "VERSION"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(path)
    (root / "thin-client-assistant/usb/writer.sh").chmod(0o755)
    live = tmp_path / "stage" / LIVE_DIR
    live.mkdir(parents=True)
    with (live / "SHA256SUMS").open("w") as manifest:
        for name in ("initrd.img", "vmlinuz", "filesystem.squashfs"):
            (live / name).write_bytes(name.encode())
            print(hashlib.sha256(name.encode()).hexdigest(), name, sep="  ", file=manifest)
    return live


def test_usb_archive_ignores_build_times_and_python_caches_but_tracks_real_updates(tmp_path: Path) -> None:
    live = _usb_inputs(tmp_path)
    _package_usb(tmp_path).check_returncode()
    payload = tmp_path / "payload.tar.gz"
    original = payload.read_bytes()
    cache = tmp_path / "repo/scripts/__pycache__"
    cache.mkdir()
    (cache / "helper.cpython-313.pyc").write_bytes(b"cache")
    (tmp_path / "repo/scripts/.env").write_text("private")
    (tmp_path / "repo/scripts/.env.test").write_text("local")
    (live / "leftover.tmp").write_bytes(b"unused")
    for path in (live / "vmlinuz", tmp_path / "repo/scripts/helper"):
        os.utime(path, (1650000000, 1650000000))
    _package_usb(tmp_path).check_returncode()
    assert payload.read_bytes() == original
    with tarfile.open(payload) as archive:
        assert archive.extractfile(f"{LIVE_DIR}/initrd.img").read() == b"initrd.img"
        assert archive.getmember("thin-client-assistant/usb/writer.sh").mode == 0o755
        assert archive.getmember("third_party/driver").isfile()
        assert all("__pycache__" not in name and "leftover.tmp" not in name for name in archive.getnames())
    (tmp_path / "repo/scripts/helper").write_text("different")
    _package_usb(tmp_path).check_returncode()
    assert payload.read_bytes() != original


@pytest.mark.parametrize("failure", ["missing", "corrupt", "duplicate", "extra", "symlink", "tar"])
def test_invalid_usb_inputs_never_replace_a_working_download(tmp_path: Path, failure: str) -> None:
    live = _usb_inputs(tmp_path)
    _package_usb(tmp_path).check_returncode()
    payload = tmp_path / "payload.tar.gz"
    previous = payload.read_bytes()
    inode = payload.stat().st_ino
    manifest = live / "SHA256SUMS"
    if failure == "missing":
        (live / "initrd.img").unlink()
    elif failure == "corrupt":
        (live / "filesystem.squashfs").write_bytes(b"broken")
    elif failure == "duplicate":
        lines = manifest.read_text().splitlines(keepends=True)
        manifest.write_text(lines[0] + lines[1] + lines[0])
    elif failure == "extra":
        manifest.write_text(manifest.read_text() + "untrusted")
    elif failure == "symlink":
        (live / "vmlinuz").rename(tmp_path / "outside")
        (live / "vmlinuz").symlink_to(tmp_path / "outside")
    else:
        (tmp_path / "repo/VERSION").unlink()
    result = _package_usb(tmp_path)
    assert result.returncode != 0
    assert payload.stat().st_ino == inode
    assert payload.read_bytes() == previous
    assert not list(tmp_path.glob(".beagle-archive.*"))


def _host_recovery(tmp_path: Path, action: str) -> subprocess.CompletedProcess:
    prepare = (ROOT / "scripts/prepare-host-downloads.sh").read_text()
    helpers = prepare[prepare.index("local_live_assets_complete()"):prepare.index("recover_packaged_artifacts_from_existing_builds()")]
    shell = """
        set -eu
        source "$1"
        ROOT_DIR=$2/repo
        DIST_DIR=$2/stage/dist
        export TMPDIR=$2/work
        VERSION=8.3.20
    """ + helpers + "\n" + action
    (tmp_path / "work").mkdir(exist_ok=True)
    (tmp_path / "repo/scripts/lib").mkdir(exist_ok=True)
    shutil.copyfile(ARCHIVES.with_name("thinclient_live_cache.py"), tmp_path / "repo/scripts/lib/thinclient_live_cache.py")
    result = subprocess.run(
        ["bash", "-c", shell, "bash", str(ARCHIVES), str(tmp_path)],
        capture_output=True, text=True, check=False,
    )
    assert not list((tmp_path / "work").iterdir()), result.stderr
    return result


def test_host_repairs_invalid_archive_only_from_verified_original_files(tmp_path: Path) -> None:
    live = _usb_inputs(tmp_path)
    dist = tmp_path / "stage/dist"
    payload = dist / "pve-thin-client-usb-payload-latest.tar.gz"
    versioned = dist / "pve-thin-client-usb-payload-v8.3.20.tar.gz"
    bootstrap = dist / "pve-thin-client-usb-bootstrap-latest.tar.gz"
    live.chmod(0o555)
    try:
        _host_recovery(tmp_path, "ensure_bootstrap_from_deployed_iso").check_returncode()
        original = payload.read_bytes()
        assert payload.samefile(bootstrap) and payload.samefile(versioned)
        payload.write_bytes(original[:-4])
        _host_recovery(tmp_path, "ensure_bootstrap_from_deployed_iso").check_returncode()
        assert payload.read_bytes() == original
        assert payload.samefile(bootstrap) and payload.samefile(versioned)
        (live / "initrd.img").write_bytes(b"bad")
        result = _host_recovery(tmp_path, "rebuild_packaged_payload_from_live_assets")
        assert result.returncode != 0
        assert payload.read_bytes() == original
        assert payload.samefile(bootstrap) and payload.samefile(versioned)
    finally:
        live.chmod(0o755)


@pytest.mark.skipif(not shutil.which("xorriso"), reason="xorriso is needed for the ISO recovery path")
@pytest.mark.parametrize("failure", ["corrupt", "repack", "none"])
def test_iso_recovery_checks_original_hashes_before_updating_the_rootfs(tmp_path: Path, failure: str) -> None:
    live = _usb_inputs(tmp_path)
    dist = tmp_path / "stage/dist"
    original = tmp_path / "original/live"
    original.parent.mkdir()
    live.rename(original)
    if failure == "corrupt":
        (original / "vmlinuz").write_bytes(b"corrupt")
    iso = dist / "beagle-os-installer-amd64.iso"
    subprocess.run(
        ["xorriso", "-as", "mkisofs", "-R", "-o", str(iso), str(original.parent)],
        check=True, capture_output=True,
    )
    payload = dist / "pve-thin-client-usb-payload-latest.tar.gz"
    payload.write_bytes(b"damaged archive with a recent timestamp")
    before = payload.read_bytes()
    result = _host_recovery(tmp_path, """
        refresh_live_rootfs_from_repo() {
            echo attempted > "$ROOT_DIR/repack-called"
            chmod u+w "$1"
            printf changed > "$1"
            return """ + ("1" if failure == "repack" else "0") + """
        }
        ensure_bootstrap_from_deployed_iso
    """)
    assert (tmp_path / "repo/repack-called").exists() == (failure != "corrupt")
    if failure != "none":
        assert result.returncode != 0
        assert payload.read_bytes() == before
    else:
        result.check_returncode()
        with tarfile.open(payload) as archive:
            assert archive.extractfile(f"{LIVE_DIR}/filesystem.squashfs").read() == b"changed"
            assert hashlib.sha256(b"changed").hexdigest().encode() in archive.extractfile(f"{LIVE_DIR}/SHA256SUMS").read()


def test_source_archive_stays_consistent_while_checkout_changes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "beagle-kiosk").mkdir(parents=True)
    (source / "docs" / "refactor").mkdir(parents=True)
    (source / "beagle-kiosk" / "version").write_text("first")
    local_files = (
        "beagle-kiosk/dist/run.AppImage", "beagle-kiosk/node_modules/dependency/file",
        "beagle-kiosk/kiosk.conf", "beagle-kiosk/games.json", "beagle-kiosk/local.AppImage",
        "beagle-kiosk/.env", "docs/refactor/excluded", "docs/lasthope/plan",
    )
    for path in local_files:
        (source / path).parent.mkdir(exist_ok=True, parents=True)
        (source / path).touch()
    (source / "beagle-kiosk/package-lock.json").write_text("locked")
    archive = tmp_path / "release.tar.gz"
    script = """
        source "$1"
        tree=$2
        tar() { echo second > "$tree/beagle-kiosk/version"; command tar "$@"; }
        beagle_write_source_tar_gz "$3" "$tree" "$4" beagle-kiosk docs
        ! beagle_write_source_tar_gz "$3" "$tree" "$4" missing-entry
    """
    subprocess.run(
        ["bash", "-ec", script, "bash", str(ROOT / "scripts/lib/artifact_archive.sh"),
         str(source), str(archive), str(tmp_path)],
        check=True,
    )
    with tarfile.open(archive) as result:
        assert result.extractfile("beagle-kiosk/version").read() == b"first"
        assert set(result.getnames()).isdisjoint(local_files)
        assert result.extractfile("beagle-kiosk/package-lock.json").read() == b"locked"


def test_package_sh_keeps_published_downloads_visible_during_rebuild() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert "Keep the currently published download set in place until replacements are" in script
    assert "temporary 404s on" in script
    assert '"$DIST_DIR/beagle-downloads-status.json"' not in script.split("if [[ \"$SKIP_THIN_CLIENT_BUILD\" != \"1\" ]]; then", 1)[0]
    assert '"$DIST_DIR/pve-thin-client-usb-installer-host-latest.sh"' not in script.split("if [[ \"$SKIP_THIN_CLIENT_BUILD\" != \"1\" ]]; then", 1)[0]


def test_package_sh_can_skip_server_release_artifacts_for_host_local_refreshes() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert 'BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS="${BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS:-1}"' in script
    assert 'if [[ "$BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS" == "1" ]]; then' in script
    assert 'BEAGLE_VERIFY_SERVER_INSTALLER_DIR="$DIST_DIR" \\' in script
    assert 'checksum_targets+=(' in script


def test_package_sh_seeds_sha256sums_before_server_installer_verifier() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    server_block_marker = 'if [[ "$BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS" == "1" ]]; then'
    assert server_block_marker in script
    server_block = script.split(server_block_marker, 1)[1]

    checksum_pos = server_block.find('sha256sum \\\n      "$SERVER_INSTALLER_ISO_NAME"')
    verifier_pos = server_block.find('"$ROOT_DIR/scripts/verify-server-installer-artifacts.sh"')

    assert checksum_pos != -1, "SHA256SUMS seed creation not found in server release block"
    assert verifier_pos != -1, "server installer verifier call not found in server release block"
    assert checksum_pos < verifier_pos, "SHA256SUMS must exist before the verifier is called"
