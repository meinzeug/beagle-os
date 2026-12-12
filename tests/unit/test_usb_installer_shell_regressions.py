from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "thin-client-assistant" / "usb" / "pve-thin-client-usb-installer.sh"


def test_usb_installer_reuses_bootstrap_tree_across_sudo_rerun() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert 'BOOTSTRAP_DIR="${PVE_DCV_BOOTSTRAP_DIR:-}"' in script
    assert 'if [[ -n "$BOOTSTRAP_DIR" && -d "$BOOTSTRAP_DIR/extracted" ]]; then' in script
    assert 'beagle_installer_log_event "bootstrap_reused" "bootstrap" "ok" "$BOOTSTRAP_DIR"' in script
    assert 'PVE_DCV_BOOTSTRAP_DIR="$BOOTSTRAP_DIR" \\' in script


def test_listing_and_help_do_not_download_the_payload(tmp_path: Path) -> None:
    import os
    import subprocess

    env = dict(os.environ, PVE_THIN_CLIENT_REPO_ROOT=str(tmp_path), RELEASE_BOOTSTRAP_URL="")
    for arguments in (["--help"], ["--list-devices", "--json"]):
        result = subprocess.run(["bash", str(SCRIPT), *arguments], capture_output=True, env=env, timeout=15)
        assert result.returncode == 0, result.stderr
        assert b"Bootstrapping" not in result.stderr
    result = subprocess.run(
        ["bash", str(SCRIPT), "--device", "/no-such-device", "--yes"],
        capture_output=True,
        env={**env, "PVE_THIN_CLIENT_USB_WRITER_VARIANT": "live", "PVE_THIN_CLIENT_PRESET_B64": ""},
        timeout=15,
    )
    assert result.returncode != 0
    assert b"requires a VM profile" in result.stderr
    assert b"Bootstrapping" not in result.stderr


def test_bad_profiles_or_swapped_device_stop_before_usb_wipe(tmp_path: Path) -> None:
    import base64
    import os
    import subprocess

    stage = SCRIPT.with_name("usb_writer_write_stage.sh")
    run = """
source "$1"
DRY_RUN=0
USB_WRITER_VARIANT=live
USB_CONFIRMED_ID=confirmed
TARGET_DEVICE=/dev/test
ensure_target_is_safe() { :; }
lsblk() { echo changed; }
release_target_device() { touch "$TMPDIR/released"; exit 91; }
wipefs() { touch "$TMPDIR/wiped"; exit 92; }
write_usb
"""
    valid = (
        "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_USERNAME=lab\n"
        "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PASSWORD=lab\n"
        "PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD=temporary\n"
    )
    for content, expected in (
        ("PVE_THIN_CLIENT_PRESET_DEFAULT_MODE=BEAGLE_STREAM_CLIENT\n", b"missing Beagle Stream"),
        (valid + "PVE_THIN_CLIENT_PRESET_NETWORK_MODE=static\n", b"AddressValueError"),
        (valid, b"USB device changed"),
    ):
        result = subprocess.run(
            ["bash", "-euc", run, "test", str(stage)],
            env=dict(
                os.environ,
                TMPDIR=str(tmp_path),
                REPO_ROOT=str(ROOT),
                PVE_THIN_CLIENT_PRESET_B64=base64.b64encode(content.encode()).decode(),
            ),
            capture_output=True,
            timeout=15,
        )
        assert result.returncode != 0
        assert expected in result.stderr, result.stderr
        assert list(tmp_path.iterdir()) == []


def test_writer_rejects_an_incomplete_checksum_file(tmp_path: Path) -> None:
    import hashlib
    import subprocess

    helper = SCRIPT.with_name("usb_writer_bootstrap.sh")
    for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
        (tmp_path / name).write_bytes(b"test")
    digest = hashlib.sha256(b"test").hexdigest()
    (tmp_path / "SHA256SUMS").write_text(f"{digest}  vmlinuz\n")
    result = subprocess.run(
        ["bash", "-euc", 'source "$1"; ASSET_DIR=$2; validate_live_assets', "bash", str(helper), str(tmp_path)],
        capture_output=True,
    )
    assert result.returncode != 0
    assert b"Missing or duplicate checksum" in result.stderr
