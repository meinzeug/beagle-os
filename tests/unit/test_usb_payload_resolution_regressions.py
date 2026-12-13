from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess


ROOT_DIR = Path(__file__).resolve().parents[2]
LIVE_MEDIUM_HELPERS = ROOT_DIR / "thin-client-assistant" / "usb" / "live_medium_helpers.sh"
WRITE_STAGE = ROOT_DIR / "thin-client-assistant" / "usb" / "usb_writer_write_stage.sh"
LIVE_MENU = ROOT_DIR / "thin-client-assistant" / "usb" / "pve-thin-client-live-menu.sh"


def test_usb_readback_detects_corruption_after_cache_flush(tmp_path: Path) -> None:
    source = tmp_path / "source"
    medium = tmp_path / "mounted"
    source.mkdir()
    medium.mkdir()
    sums = f"{hashlib.sha256(b'kernel').hexdigest()}  vmlinuz\n"
    (source / "SHA256SUMS").write_text(sums)
    (medium / "SHA256SUMS").write_text(sums)
    check = """
        set -eu
        source "$1"
        ASSET_DIR=$2
        target=$3
        sync() { test "$*" = "-f $target"; }
        umount() { test "$1" = "$target"; }
        blockdev() { test "$*" = '--flushbufs test-partition'; }
        mount() {
            test "$*" = "-o ro,nosuid,nodev test-partition $target"
            printf '%s' "$contents" > "$target/vmlinuz"
        }
        contents=$4
        verify_written_usb test-partition "$target" "$target"
    """
    command = ["bash", "-c", check, "bash", str(WRITE_STAGE), str(source), str(medium)]
    subprocess.run([*command, "kernel"], check=True, capture_output=True)
    failed = subprocess.run([*command, "damaged"], capture_output=True, text=True)
    assert failed.returncode != 0
    assert "USB read-back failed" in failed.stderr


def test_live_medium_helpers_consult_manifest_bundled_payload_relpath_first() -> None:
    script = LIVE_MEDIUM_HELPERS.read_text(encoding="utf-8")

    assert 'python3 "$USB_MANIFEST_HELPER" read-bundled-payload-relpath --path "$manifest_path"' in script
    assert 'live_dir="$target/$bundled_relpath"' in script


def test_usb_writer_manifest_records_bundled_payload_relpath() -> None:
    script = WRITE_STAGE.read_text(encoding="utf-8")

    assert 'bundled_payload_relpath="pve-thin-client/live"' in script
    assert 'bundled_payload_relpath="live"' in script
    assert '--bundled-payload-relpath "$bundled_payload_relpath"' in script
    assert '--payload-source-kind bundled-usb' in script


def test_plain_iso_resolves_complete_boot_assets_without_writer_manifest(tmp_path: Path) -> None:
    live = tmp_path / "live"
    live.mkdir()
    (live / "filesystem.squashfs").touch()
    command = ["bash", "-c", 'source "$1"; candidate_live_asset_dir "$2" 1', "bash",
               str(LIVE_MEDIUM_HELPERS), str(tmp_path)]
    assert subprocess.run(command, capture_output=True).returncode != 0
    for name in ("vmlinuz", "initrd.img"):
        (live / name).touch()
    assert subprocess.check_output(command, text=True).strip() == str(live)


def test_install_payload_assets_reuses_verified_cache_and_refreshes_stale_bundle(tmp_path: Path) -> None:
    import tarfile

    remote = tmp_path / "remote"
    remote.mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    live = tmp_path / "tree/dist/pve-thin-client-installer/live"
    live.mkdir(parents=True)
    names = ("vmlinuz", "initrd.img", "filesystem.squashfs")
    for name in names:
        (live / name).write_bytes(name.encode())
    (live / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(n.encode()).hexdigest()}  {n}\n" for n in names))
    bundle = remote / "pve-thin-client-usb-payload-latest.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        archive.add(live, arcname=str(live.relative_to(tmp_path / "tree")))
    data = bundle.read_bytes()
    (cache / bundle.name).write_bytes(b"x" * len(data))
    (remote / "SHA256SUMS").write_text(f"{hashlib.sha256(data).hexdigest()}  {bundle.name}\n")
    script = WRITE_STAGE.with_name("install_payload_assets.sh")
    run = r"""
        source "$1"
        PVE_DCV_BOOTSTRAP_CACHE_DIR=$2
        PVE_THIN_CLIENT_INSTALL_PAYLOAD_URL=$3
        LOG_FILE=$4
        ROOT_DIR=$5
        log_msg() { echo "$*"; }
        download_install_payload_from_server
        test -n "$REMOTE_PAYLOAD_TMP_DIR"
        [[ "$REMOTE_PAYLOAD_TMP_DIR" == /tmp/pve-thin-client-install-payload.* ]]
        trap 'rm -rf -- "$REMOTE_PAYLOAD_TMP_DIR"' EXIT
        verify_install_assets "$INSTALL_LIVE_ASSET_DIR" "$INSTALL_LIVE_ASSET_DIR/SHA256SUMS"
    """
    command = ["bash", "-eu", "-c", run, "bash", str(script), str(cache), bundle.as_uri(),
               str(tmp_path / "log"), str(ROOT_DIR)]
    subprocess.run(command, capture_output=True, check=True, timeout=15)
    assert (cache / bundle.name).read_bytes() == data
    bundle.unlink()
    subprocess.run(command, capture_output=True, check=True, timeout=15)
    assert "Using verified cached" in (tmp_path / "log").read_text()


def test_iso_cache_rejects_bad_or_missing_manifest_and_preserves_good_output(tmp_path: Path) -> None:
    remote = tmp_path / "remote"
    cached = tmp_path / "cache/iso"
    work = tmp_path / "work"
    for folder in (remote, cached, work):
        folder.mkdir(parents=True)
    name = "beagle-os-installer-amd64.iso"
    (cached / name).write_bytes(b"old")
    (remote / name).write_bytes(b"new")
    manifest = remote / "SHA256SUMS"
    digest = hashlib.sha256(b"new").hexdigest()
    entry = f"{digest}  {name}\n"
    command = ["bash", "-eu", "-c", r"""
        source "$1"
        require_tool() { :; }
        BOOTSTRAP_CACHE_DIR=$2
        BOOTSTRAP_DIR=$3
        RELEASE_ISO_URL=$4
        REQUIRE_CHECKSUMS=1
        download_installer_iso
    """, "bash", str(WRITE_STAGE.with_name("usb_writer_bootstrap.sh")), str(cached.parent), str(work),
               (remote / name).as_uri()]
    manifest.write_text(entry + f"{'0' * 64}  {name}.sig\n")
    result = subprocess.run(command, capture_output=True, check=True, text=True, timeout=15)
    assert Path(result.stdout.strip()) == work / name
    assert (work / name).read_bytes() == (cached / name).read_bytes() == b"new"
    for invalid in ("", entry + entry, entry.replace(digest, "bad"),
                    entry.replace(name, name + ".sig"), entry.replace(digest, "0" * 64)):
        manifest.write_text(invalid)
        failed = subprocess.run(command, capture_output=True, timeout=15)
        assert failed.returncode != 0, (invalid, failed)
        assert not failed.stdout
        assert (work / name).read_bytes() == (cached / name).read_bytes() == b"new"
        assert not list(work.glob(".beagle-download.*"))
        assert not list(cached.glob(".beagle-cache.*"))


def test_standalone_usb_writer_retries_after_partial_transfer_without_mixing_revisions(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import os
    import threading

    name = "payload-latest.tar.gz"
    data = bytes(range(256)) * 512
    offset = len(data) // 2
    expected = hashlib.sha256(data).hexdigest()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/SHA256SUMS":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(f"{expected}  {name}\n".encode())
                return
            assert self.path == f"/{name}"
            requests.append(self.headers.get("Range"))
            start = offset if requests[-1] == f"bytes={offset}-" else 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.end_headers()
            self.wfile.write(data[start:offset] if len(requests) == 1 else data[start:])

        def log_message(self, *_args):
            pass

    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / name).write_bytes(b"x" * offset)
    writer = WRITE_STAGE.with_name("pve-thin-client-usb-installer.sh")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/{name}"
            command = ["bash", "-eu", "-c", r"""
                source "$1" --beagle-download-library
                sleep() { :; }
                REQUIRE_CHECKSUMS=1 beagle_usb_fetch "$2" "$3" "$4"
            """, "bash", str(writer), url, str(tmp_path / name), str(cache)]
            subprocess.run(command, capture_output=True, check=True, timeout=12, env=dict(os.environ, NO_PROXY="*", no_proxy="*"))
        finally:
            server.shutdown()
            thread.join(5)
    assert requests == [None, f"bytes={offset}-"]
    assert (tmp_path / name).read_bytes() == (cache / name).read_bytes() == data


def test_live_menu_prefers_payload_source_url_for_api_defaults() -> None:
    script = LIVE_MENU.read_text(encoding="utf-8")

    assert 'manifest.get("payload_source_url", "") or manifest.get("payload_source", "")' in script


def test_installation_rejects_a_corrupted_or_incomplete_medium_before_wiping(tmp_path: Path) -> None:
    helpers = WRITE_STAGE.parent / "install_payload_assets.sh"
    installer = (WRITE_STAGE.parent / "pve-thin-client-local-installer.sh").read_text()
    verify = ["bash", "-ec", 'source "$1"; verify_install_assets "$2" "$3"', "bash", str(helpers)]
    files = ("vmlinuz", "initrd.img", "filesystem.squashfs")
    manifest = tmp_path / "SHA256SUMS"
    for filename in files:
        (tmp_path / filename).write_text(filename)
    lines = [f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n" for name in files]

    def check(sums: list[str]) -> int:
        manifest.write_text("".join(sums))
        return subprocess.run([*verify, str(tmp_path), str(manifest)], capture_output=True).returncode

    assert check(lines) == 0
    assert check(lines[:2]) != 0
    assert check([lines[0], lines[1], lines[0]]) != 0
    assert check([*lines[:2], lines[2].replace("filesystem.squashfs", "../filesystem.squashfs")]) != 0
    (tmp_path / files[-1]).write_text("bad block")
    assert check(lines) != 0
    assert installer.index("if ! verify_install_assets") < installer.index("wipefs -a")
    assert installer.index("blockdev --flushbufs") < installer.index("checking the installed boot files")


def test_offline_mode_only_for_complete_bundled_profiles(tmp_path: Path) -> None:
    medium = tmp_path / "pve-thin-client" / "live"
    medium.mkdir(parents=True)
    for name in ("SHA256SUMS", "vmlinuz", "initrd.img", "filesystem.squashfs"):
        (medium / name).write_text("data")
    script = LIVE_MENU.read_text()
    offline = script[script.index("bundled_install_available()"):script.index("configure_network_access()")]
    command = [
        "bash", "-euc", offline + """
source "$1"
LIVE_MEDIUM_DEFAULT=$2
BUNDLED_PRESET_MODE=0
! bundled_install_available || exit 1
BUNDLED_PRESET_MODE=1
bundled_install_available
PVE_THIN_CLIENT_FORCE_REMOTE_PAYLOAD=1
! bundled_install_available || exit 1
unset PVE_THIN_CLIENT_FORCE_REMOTE_PAYLOAD
rm "$2/pve-thin-client/live/initrd.img"
! bundled_install_available || exit 1
""", "bash", str(LIVE_MEDIUM_HELPERS), str(tmp_path)]
    subprocess.run(command, check=True, capture_output=True)


def test_failed_network_setup_releases_lock_for_retry(tmp_path: Path) -> None:
    script = LIVE_MENU.read_text()
    functions = (
        script[script.index("release_auto_install_lock()"):script.index("log_network_snapshot()")]
        + script[script.index("install_from_bundled_preset()"):script.index("reboot_after_successful_install()")]
    )
    command = functions + """
WPA_RUNTIME_DIR=$1
AUTO_INSTALL_LOCK_FILE="$1/lock"
AUTO_INSTALL_LOCK_FD=""
has_bundled_preset() { return 0; }
have_passwordless_sudo() { return 0; }
log_msg() { :; }
sync_logs_to_medium() { :; }
configure_network_access() { return 1; }
if install_from_bundled_preset; then exit 1; fi
test "$AUTO_INSTALL_LOCK_SKIPPED" -eq 0
test -z "$AUTO_INSTALL_LOCK_FD"
acquire_auto_install_lock
if flock -n "$AUTO_INSTALL_LOCK_FILE" true; then exit 1; fi
release_auto_install_lock
flock -n "$AUTO_INSTALL_LOCK_FILE" true
"""
    subprocess.run(["bash", "-euc", command, "bash", str(tmp_path)], check=True, capture_output=True)


def test_iso_extraction_checks_new_files_before_replacing_existing_live_assets(tmp_path: Path) -> None:
    import shutil
    import pytest

    if not shutil.which("xorriso"):
        pytest.skip("install xorriso to run the ISO extraction check")
    source = tmp_path / "source/live"
    dist = tmp_path / "beagle-downloads"
    work = tmp_path / "writer"
    assets = work / "live"
    for folder in (source, dist, assets):
        folder.mkdir(parents=True)
    names = ("vmlinuz", "initrd.img", "filesystem.squashfs")
    for name in names:
        (source / name).write_bytes(name.encode())
        (assets / name).write_bytes(b"previous")
    manifest = "".join(f"{hashlib.sha256(n.encode()).hexdigest()}  {n}\n" for n in names)
    image = dist / "beagle-os-installer-amd64.iso"
    helper = WRITE_STAGE.with_name("usb_writer_bootstrap.sh")
    run = r"""
        source "$1"
        require_tool() { command -v "$1" >/dev/null; }
        BOOTSTRAP_CACHE_DIR=""
        BOOTSTRAP_DIR=$2
        ASSET_DIR=$2/live
        RELEASE_ISO_URL=$3
        REQUIRE_CHECKSUMS=0
        populate_live_assets_from_iso
    """
    cmd = ["bash", "-eu", "-c", run, "bash", str(helper), str(work), image.as_uri()]
    for case in ("missing-outer", "invalid-inner", "valid"):
        (source / "SHA256SUMS").write_text(manifest if case != "invalid-inner" else manifest.splitlines(True)[0])
        image.unlink(missing_ok=True)
        subprocess.run(["xorriso", "-as", "mkisofs", "-R", "-o", str(image), str(source.parent)],
                       check=True, capture_output=True, timeout=15)
        entry = f"{hashlib.sha256(image.read_bytes()).hexdigest()}  {image.name}\n"
        (dist / "SHA256SUMS").write_text(entry if case != "missing-outer" else "")
        result = subprocess.run(cmd, capture_output=True, timeout=15)
        assert (result.returncode == 0) == (case == "valid"), result.stderr
        for name in names:
            assert (assets / name).read_bytes() == (name.encode() if case == "valid" else b"previous")
        assert not list(assets.glob(".beagle-live.*"))
    assert (assets / "SHA256SUMS").read_text() == manifest


def test_installed_version_on_plain_iso_and_windows_usb_uses_booted_build(tmp_path: Path):
    build = tmp_path / "build-info"
    build.write_text("PROJECT=beagle-os\nPROJECT_VERSION=8.3.20\nBUILD_FLAVOR=thin-client-live\n")
    remote = tmp_path / "download"
    remote.mkdir()
    (remote / "VERSION").write_text("8.3.21\n")
    script = WRITE_STAGE.with_name("install_payload_assets.sh")
    commands = r"""
        set -euo pipefail
        source "$1"
        REMOTE_PAYLOAD_TMP_DIR=
        LIVE_MEDIUM=
        CACHED_MANIFEST_FILE=/nonexistent
        resolve_install_project_version "$2"
        resolve_install_manifest_file() { echo mock.json; }
        read_manifest_project_version() { echo 8.3.19; }
        resolve_install_project_version "$2"
        resolve_install_project_version /nonexistent
        REMOTE_PAYLOAD_TMP_DIR="$3"
        resolve_install_project_version "$2"
    """
    result = subprocess.run(["bash", "-c", commands, "bash", str(script), str(build), str(remote)],
                            check=True, capture_output=True, text=True)
    assert result.stdout.splitlines() == ["8.3.20", "8.3.20", "8.3.19", "8.3.21"]
