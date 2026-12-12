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


def test_install_payload_assets_reuses_bootstrap_cache_before_redownloading() -> None:
    script = (ROOT_DIR / "thin-client-assistant" / "usb" / "install_payload_assets.sh").read_text(encoding="utf-8")

    assert "PVE_DCV_BOOTSTRAP_CACHE_DIR" in script
    assert "reusing cached payload tarball" in script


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
