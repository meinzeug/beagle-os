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
