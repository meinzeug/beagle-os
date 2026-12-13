#!/usr/bin/env python3
"""Exercise the actual thin-client ISO and its Windows USB boot files in QEMU.

No host disks or physical USB devices are passed to QEMU. The Windows test
uses a temporary FAT image with the same partition layout as DiskPart.
"""
import argparse
import hashlib
import json
import os
import selectors
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MENU = b"1) Load VM profile from USB"
READY = b"BEAGLE_MEDIA_43_READY"
CHECK = (
    b"test -x /usr/local/bin/beagle-stream-client && "
    b"test -x /usr/local/bin/beagle-netbridge-agent && "
    b"grep -qw systemd.ssh_auto=no /proc/cmdline && "
    b"systemctl is-active --quiet systemd-networkd.service && "
    b"test \"$(systemctl is-active systemd-networkd-wait-online.service)\" = inactive && "
    b"test ! -e /usr/bin/hostname.distrib && "
    b"test ! -e /usr/sbin/start-stop-daemon.distrib && "
    b"test \"$(hostname)\" = \"$(uname -n)\" && "
    b"start-stop-daemon --version | grep -q start-stop-daemon && "
    b"test -s /opt/beagle-stream-client/appimage.sha256 && "
    b"test -s /usr/local/lib/pve-thin-client/usb/usb_preset.py && "
    b"test -s /run/live/medium/live/filesystem.squashfs && "
    b"echo BEAGLE_MEDIA_$((41+2))_READY || echo BEAGLE_MEDIA_$((41+2))_FAILED\n"
)
BOOT_ERRORS = (b"Unknown command `if'", b"error: no suitable video mode found", b"Kernel panic",
               b"Unable to find a medium", b"systemd-ssh-generator failed with exit status", b"BEAGLE_MEDIA_43_FAILED",
               b"BdsDxe: No bootable option or device was found.", b"No bootable device.")


def verify_windows_boot_disk(raw: Path, boot: Path, config: Path) -> None:
    """Verify the MBR, both FAT32 boot records and the files OVMF must read."""
    with raw.open("rb") as disk:
        mbr = disk.read(512)
        start, sectors = struct.unpack_from("<II", mbr, 454)
        if (mbr[446] != 0x80 or mbr[450] != 0x0C or mbr[510:] != b"\x55\xaa" or start != 2048
                or not sectors or (start + sectors) * 512 > raw.stat().st_size):
            raise ValueError("Invalid MBR for the Windows USB boot test")
        disk.seek(start * 512)
        vbr = disk.read(512)
        hidden, total = struct.unpack_from("<II", vbr, 28)
        reserved = struct.unpack_from("<H", vbr, 14)[0]
        backup = struct.unpack_from("<H", vbr, 50)[0]
        if (vbr[510:] != b"\x55\xaa" or struct.unpack_from("<H", vbr, 11)[0] != 512 or vbr[82:90] != b"FAT32   "
                or hidden != start or not 0 < total <= sectors or not 0 < backup < reserved):
            raise ValueError(f"Invalid FAT32 geometry: partition={start}, hidden={hidden}, size={total}")
        disk.seek((start + backup) * 512)
        if disk.read(512) != vbr:
            raise ValueError("Mismatched FAT32 backup boot sector")
    for source, dest in ((boot / "bootx64.efi", "EFI/BOOT/BOOTX64.EFI"), (config, "boot/grub/grub.cfg")):
        data = subprocess.check_output(["mtype", "-i", f"{raw}@@{start * 512}", "::/" + dest], timeout=30)
        if not data or data != source.read_bytes():
            raise ValueError(f"Windows boot image readback failed for {dest}")
        print(f"Verified {dest} sha256={hashlib.sha256(data).hexdigest()}", flush=True)


def windows_boot_disk(iso: Path, work: Path) -> Path:
    """Check that the boot code locates grub.cfg on the selected FAT partition."""
    boot = work / "winusb"
    subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", iso, "-extract", "/winusb", boot],
        check=True, timeout=60, stdout=subprocess.DEVNULL,
    )
    subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=boot, check=True, timeout=30)
    raw = work / "windows.raw"
    with raw.open("xb") as disk:
        disk.truncate(96 * 1024 * 1024)
    subprocess.run(["sfdisk", "-q", raw], input=b"label: dos\nstart=2048, type=c, bootable\n",
                   check=True, timeout=30)
    # For a file, --offset positions the filesystem but leaves the FAT
    # hidden-sector count at zero. DiskPart uses the partition offset.
    subprocess.run(["mkfs.vfat", "-F", "32", "-h", "2048", "--offset=2048", raw], check=True, timeout=30)
    # Execute only pure boot helpers from the actual writer. Never invoke DiskPart.
    writer = Path(__file__).resolve().parents[1] / "thin-client-assistant/usb/pve-thin-client-usb-installer.ps1"
    harness = work / "boot.ps1"
    harness.write_text(r"""
param($Source, $Disk, $Boot)
$ErrorActionPreference = 'Stop'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$null, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
foreach ($fn in $ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]}, $false)) {
    . ([scriptblock]::Create($fn.Extent.Text))
}
$file = [IO.File]::Open($Disk, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
try {
    $id = Get-FatVolumeUuid $file 1MB
    if ($id -notmatch '^[0-9A-F]{4}-[0-9A-F]{4}$') { throw "Invalid FAT ID" }
    Write-BiosBootCode $file $Boot 1MB
} finally {
    $file.Dispose()
}
""", encoding="utf-8")
    subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", harness, writer, raw, boot],
                   check=True, timeout=60)
    config = work / "grub.cfg"
    config.write_text(
        "serial --unit=0 --speed=115200\nterminal_output serial\n"
        "echo BEAGLE_FAT_OK $grub_platform $root\nhalt\n",
        encoding="ascii",
    )
    spec = f"{raw}@@1048576"
    subprocess.run(["mmd", "-i", spec, "::/EFI", "::/EFI/BOOT", "::/boot", "::/boot/grub"],
                   check=True, timeout=30)
    for source, dest in ((boot / "bootx64.efi", "::/EFI/BOOT/BOOTX64.EFI"), (config, "::/boot/grub/grub.cfg")):
        subprocess.run(["mcopy", "-i", spec, source, dest], check=True, timeout=30)
    verify_windows_boot_disk(raw, boot, config)
    return raw


def save_boot_screen(monitor: Path, destination: Path) -> None:
    """Capture the generic installer console if firmware produced no serial log."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with socket.socket(socket.AF_UNIX) as control:
        control.settimeout(4)
        control.connect(str(monitor))
        with control.makefile("rb") as messages:
            if "QMP" not in json.loads(messages.readline()):
                raise ValueError("Missing QMP greeting")
            for command in (
                {"execute": "qmp_capabilities"},
                {"execute": "screendump", "arguments": {"filename": str(destination.resolve()), "format": "png"}},
                {"execute": "query-blockstats"},
            ):
                control.sendall(json.dumps(command).encode() + b"\n")
                while True:
                    reply = json.loads(messages.readline())
                    if "event" not in reply:
                        if "return" not in reply:
                            raise ValueError(f"QMP {command['execute']} failed")
                        if command["execute"] == "query-blockstats":
                            for device in reply["return"]:
                                stats = device.get("stats", {})
                                print("QEMU disk", device.get("device") or device.get("qdev"),
                                      "bytes read", stats.get("rd_bytes"), "reads", stats.get("rd_operations"),
                                      file=sys.stderr)
                        break
    print(f"Boot console saved to {destination}", file=sys.stderr)


def acceleration(firmware: str, medium: str, uefi_usb_tcg: bool) -> str:
    # Hosted nested KVM with QEMU 10.2 and OVMF intermittently stalls during
    # USB discovery, even when replaying the same verified FAT32 image.
    if uefi_usb_tcg and firmware == "uefi" and medium in {"usb", "winusb"}:
        return "tcg"
    return "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"


def boot(image: Path, firmware: str, medium: str, work: Path, timeout: int, diagnostics: Path | None = None,
         *, uefi_usb_tcg: bool = False) -> None:
    windows = medium == "winusb"
    name = f"{firmware}/{medium}"
    args = ["qemu-system-x86_64", "-m", "384" if windows else "1536", "-smp", "2",
            "-display", "none", "-monitor", "none", "-serial", "stdio", "-no-reboot",
            "-nic", "none" if medium != "dvd" else "user,model=virtio-net-pci,restrict=on"]
    monitor = work / f"{firmware}-{medium}.sock"
    if diagnostics:
        args.extend(["-qmp", f"unix:{str(monitor).replace(',', ',,')},server=on,wait=off"])
    accelerator = acceleration(firmware, medium, uefi_usb_tcg)
    args.extend(["-accel", accelerator, "-cpu", "host" if accelerator == "kvm" else "max"])
    if firmware == "uefi":
        ovmf = Path("/usr/share/OVMF")
        variables = work / "vars.fd"
        shutil.copyfile(ovmf / "OVMF_VARS_4M.fd", variables)
        args.extend(["-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={ovmf}/OVMF_CODE_4M.fd",
                     "-drive", f"if=pflash,format=raw,unit=1,file={variables}"])
    media = "media=cdrom,if=ide" if medium == "dvd" else "if=none,id=stick"
    args.extend(["-drive", f"{media},format=raw,readonly=on,file={str(image).replace(',', ',,')}"])
    if medium == "dvd":
        args.extend(["-boot", "order=d"])
    else:
        args.extend(["-device", "qemu-xhci", "-device", "usb-storage,drive=stick,removable=on,bootindex=1"])
    print(f"Booting {name} ({accelerator})", flush=True)
    expected = b"BEAGLE_FAT_OK " + (b"pc " if firmware == "bios" else b"efi ") if windows else READY
    deadline = time.monotonic() + timeout
    output = b""
    sent = False
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc, selectors.DefaultSelector() as selector:
        try:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                if not selector.select(max(0, deadline - time.monotonic())):
                    break
                data = os.read(proc.stdout.fileno(), 8192)
                if not data:
                    break
                output = (output + data)[-32768:]
                if any(error in output for error in BOOT_ERRORS):
                    break
                if not windows and not sent and MENU in output and b"4) Open shell" in output and b"Choice:" in output:
                    proc.stdin.write(b"4\n")
                    proc.stdin.flush()
                    time.sleep(2)
                    proc.stdin.write(CHECK)
                    proc.stdin.flush()
                    sent = True
                if expected in output and (windows or sent):
                    print(f"{name} passed", flush=True)
                    return
            sys.stderr.buffer.write(output[-3500:])
            if diagnostics and proc.poll() is None:
                try:
                    save_boot_screen(monitor, diagnostics / f"{firmware}-{medium}.png")
                except (OSError, ValueError) as exc:
                    print(f"Cannot save boot console: {exc}", file=sys.stderr)
            if diagnostics and windows and image == work / "windows.raw":
                # This small synthetic FAT fixture contains only GRUB and a
                # test menu. Keep the exact failed image for a local replay.
                diagnostics.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(image, diagnostics / "windows-fat32.raw")
            raise RuntimeError(f"{name} failed to reach the expected boot milestone")
        finally:
            proc.kill()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--timeout", type=int, default=540, help="seconds allowed per boot")
    parser.add_argument("--medium", choices=["all", "dvd", "usb", "winusb"], default="all")
    parser.add_argument("--uefi-usb-tcg", action="store_true",
                        help="use software emulation for UEFI USB probes on nested CI runners")
    parser.add_argument("--diagnostics-dir", type=Path, help="save the console and any failed synthetic FAT image")
    args = parser.parse_args()
    iso = args.iso.resolve(strict=True)
    if not iso.is_file():
        parser.error("Provide a regular ISO file")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        media = ("winusb", "dvd", "usb") if args.medium == "all" else (args.medium,)
        for medium in media:
            image = windows_boot_disk(iso, work) if medium == "winusb" else iso
            for firmware in ("bios", "uefi"):
                boot(image, firmware, medium, work, args.timeout, args.diagnostics_dir,
                     uefi_usb_tcg=args.uefi_usb_tcg)


if __name__ == "__main__":
    main()
