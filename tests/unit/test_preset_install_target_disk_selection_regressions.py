from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LIVE_MENU_SCRIPT = ROOT / "thin-client-assistant" / "usb" / "pve-thin-client-live-menu.sh"
LOCAL_INSTALLER_SCRIPT = ROOT / "thin-client-assistant" / "usb" / "pve-thin-client-local-installer.sh"


def test_bundled_preset_install_requires_explicit_target_disk_selection() -> None:
    script = LIVE_MENU_SCRIPT.read_text(encoding="utf-8")

    assert "starting preset-based install with explicit target-disk selection" in script
    assert 'target_disk="$(resolve_auto_target_disk || true)"' in script
    assert 'run_installer_as_root --target-disk "$target_disk" --auto-install' in script
    assert '--target-disk "$target_disk" --yes --auto-install' not in script


def test_list_targets_json_excludes_read_only_and_mmc_boot_pseudo_devices() -> None:
    script = LOCAL_INSTALLER_SCRIPT.read_text(encoding="utf-8")

    assert '"NAME,SIZE,MODEL,TYPE,RM,RO,TRAN"' in script
    assert 're.match(r"^/dev/mmcblk\\d+(boot\\d+|rpmb)$", device)' in script
    assert 'if str(entry.get("RO", "0")) == "1":' in script
    assert '"read_only": entry.get("RO", "0")' in script


def test_local_install_bootloader_supports_bios_and_uefi_from_mbr_disk() -> None:
    script = LOCAL_INSTALLER_SCRIPT.read_text(encoding="utf-8")

    assert 'insmod biosdisk' in script
    assert 'insmod part_msdos' in script
    assert 'local bios_modules="biosdisk part_gpt part_msdos ext2 normal linux search search_fs_uuid configfile"' in script
    assert 'local efi_modules="part_gpt part_msdos fat ext2 normal linux search search_fs_uuid configfile"' in script
    assert 'grub-install --target=i386-pc' in script
    assert 'grub-install \\\n    --target=x86_64-efi' in script


def test_ambiguous_targets_require_an_explicit_choice() -> None:
    import subprocess

    menu = LIVE_MENU_SCRIPT.read_text()
    picker = menu[menu.index("resolve_auto_target_disk()"):menu.index("install_from_bundled_preset()")]
    command = picker + """
run_installer_as_root() { test "$1" = --list-targets-json; printf '%s' "$disks"; }
dialog_menu() { test "$3" = /dev/sda && test "$5" = /dev/sdb && echo "$3"; }
disks='[{"device":"/dev/sda","size":"50G"},{"device":"/dev/sdb","size":"40G"}]'
test "$(resolve_auto_target_disk)" = /dev/sda
disks='[{"device":"/dev/sda","size":"50G","read_only":"1"},{"device":"/dev/sdb","size":"40G"}]'
test "$(resolve_auto_target_disk)" = /dev/sdb
disks='[{"device":"/dev/sda","size":"0B"}]'
if resolve_auto_target_disk; then exit 1; fi
"""
    subprocess.run(["bash", "-euc", command], check=True, capture_output=True)


def test_status_query_cannot_unmount_another_installation() -> None:
    import subprocess

    script = LOCAL_INSTALLER_SCRIPT.read_text()
    cleanup = script[script.index("cleanup() {"):script.index("trap cleanup EXIT")]
    command = cleanup + """
REMOTE_PAYLOAD_TMP_DIR= TEMP_LOG_PERSIST_MOUNT= TEMP_LIVE_MEDIUM_MOUNT=
TARGET_MOUNT=/mnt/test EFI_MOUNT=/mnt/test/boot/efi
TARGET_IS_MOUNTED=0 EFI_IS_MOUNTED=0
persist_logs_to_medium() { :; }
umount() { calls+=("$1"); }
calls=()
cleanup
test "${#calls[@]}" = 0
TARGET_IS_MOUNTED=1 EFI_IS_MOUNTED=1
cleanup
test "${calls[*]}" = "$EFI_MOUNT $TARGET_MOUNT"
"""
    subprocess.run(["bash", "-euc", command], check=True, capture_output=True)


def test_manual_setup_profile_reaches_the_local_installer() -> None:
    import subprocess

    script = LOCAL_INSTALLER_SCRIPT.read_text()
    parser = script[script.index("apply_shell_assignments()"):script.index("require_root()")]
    command = parser + """
PROFILE_NAME=''
CONNECTION_METHOD=''
apply_shell_assignments "$1"
test "$PROFILE_NAME" = "Lab Client"
test "$CONNECTION_METHOD" = broker
test -z "${UNDECLARED:-}"
"""
    subprocess.run(
        ["bash", "-euc", command, "bash", "PROFILE_NAME='Lab Client'\nCONNECTION_METHOD=broker\nUNDECLARED=value"],
        check=True,
        capture_output=True,
    )
