"""Verify the synthetic firmware probe before the QEMU USB boot."""
import runpy
import struct
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/test-thin-client-iso-boot.py"


@pytest.mark.parametrize("damage", ["none", "mbr", "hidden", "backup", "length", "loader", "menu"])
def test_check_both_boot_sectors_and_efi_readback(tmp_path, monkeypatch, damage):
    verify = runpy.run_path(str(SCRIPT))["verify_windows_boot_disk"]
    image = tmp_path / "windows.raw"
    mbr = bytearray(512)
    mbr[446] = 0x80
    mbr[450] = 0x0C
    mbr[-2:] = b"\x55\xaa"
    struct.pack_into("<II", mbr, 454, 2047 if damage == "mbr" else 2048, 194560)
    vbr = bytearray(512)
    vbr[-2:] = mbr[-2:]
    vbr[82:90] = b"FAT32   "
    struct.pack_into("<H", vbr, 11, 512)
    struct.pack_into("<H", vbr, 14, 32)
    struct.pack_into("<H", vbr, 50, 6)
    struct.pack_into("<II", vbr, 28, 0 if damage == "hidden" else 2048, 194561 if damage == "length" else 194560)
    with image.open("xb") as file:
        file.truncate(96 * 1024**2)
        file.write(mbr)
        file.seek(1048576)
        file.write(vbr)
        file.seek(1048576 + 6 * 512)
        file.write(bytes(512) if damage == "backup" else vbr)
    menu = tmp_path / "grub.cfg"
    menu.write_bytes(b"menu")
    (tmp_path / "bootx64.efi").write_bytes(b"loader")
    reads = []

    def read_content(argv, **kwargs):
        assert argv[:3] == ["mtype", "-i", f"{image}@@1048576"]
        kind = {"::/EFI/BOOT/BOOTX64.EFI": "loader", "::/boot/grub/grub.cfg": "menu"}[argv[3]]
        reads.append(kind)
        return b"damaged" if damage == kind else kind.encode()

    monkeypatch.setattr(subprocess, "check_output", read_content)
    if damage == "none":
        verify(image, tmp_path, menu)
        assert reads == ["loader", "menu"]
    else:
        with pytest.raises(ValueError, match="readback" if damage in {"loader", "menu"} else "MBR|FAT32"):
            verify(image, tmp_path, menu)
        if damage not in {"loader", "menu"}:
            assert not reads


@pytest.mark.parametrize("firmware,medium,force,have_kvm,expected", [
    ("uefi", "winusb", True, True, "tcg"),
    ("uefi", "usb", True, True, "tcg"),
    ("uefi", "dvd", True, True, "kvm"),
    ("bios", "usb", True, True, "kvm"),
    ("bios", "winusb", True, True, "kvm"),
    ("uefi", "winusb", False, True, "kvm"),
    ("uefi", "usb", False, False, "tcg"),
])
def test_efi_replay_acceleration_has_no_effect_on_bios_or_dvd(monkeypatch, firmware, medium, force, have_kvm, expected):
    probe = runpy.run_path(str(SCRIPT))
    monkeypatch.setattr(probe["os"], "access", lambda *args: have_kvm)
    assert probe["acceleration"](firmware, medium, force) == expected
