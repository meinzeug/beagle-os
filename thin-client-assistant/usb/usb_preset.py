#!/usr/bin/env python3
"""Read dashboard VM profiles as data, including from a separate FAT USB stick."""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

STATE = Path("/run/pve-thin-client")
SCRIPT_NAME = re.compile(r"pve-thin-client-(?:usb-installer|live-usb)-vm-([0-9]+)\.(sh|ps1)", re.IGNORECASE)
SHELL_FIELD = re.compile(r'^PVE_THIN_CLIENT_PRESET_B64="\$\{PVE_THIN_CLIENT_PRESET_B64:-([A-Za-z0-9+/=]+)\}"$', re.MULTILINE)
WINDOWS_FIELD = re.compile(r'^\$DefaultPresetBase64 = "([A-Za-z0-9+/=]+)"$', re.MULTILINE)
MAX_PROFILE = 256 * 1024


def parse_profile(data: bytes) -> dict[str, str]:
    if len(data) > MAX_PROFILE or b"\0" in data:
        raise ValueError("Invalid VM profile size or encoding")
    values = {}
    for line in data.decode("utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        if not sep or not re.fullmatch(r"PVE_THIN_CLIENT_PRESET_[A-Z0-9_]+", key) or key in values:
            raise ValueError("Invalid or duplicate VM profile assignment")
        fields = shlex.split(raw)
        if len(fields) != 1 or any(ord(char) < 32 or ord(char) == 127 for char in fields[0]):
            raise ValueError("Invalid VM profile value")
        values[key] = fields[0]
    if not values:
        raise ValueError("Empty VM profile")
    # These fields also become GRUB command-line arguments.
    hostname = values.get("PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE") or "beagle-os"
    interface = values.get("PVE_THIN_CLIENT_PRESET_NETWORK_INTERFACE") or "eth0"
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", hostname) or not re.fullmatch(r"[a-zA-Z0-9_.:-]+", interface):
        raise ValueError("Invalid host name or network interface")
    mode = values.get("PVE_THIN_CLIENT_PRESET_NETWORK_MODE") or "dhcp"
    if mode == "static":
        address = values.get("PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_ADDRESS", "")
        prefix = values.get("PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_PREFIX") or "24"
        gateway = values.get("PVE_THIN_CLIENT_PRESET_NETWORK_GATEWAY")
        ipaddress.IPv4Interface(f"{address}/{prefix}")
        if gateway:
            ipaddress.IPv4Address(gateway)
    elif mode != "dhcp":
        raise ValueError("Invalid network mode")
    return values


def read_limited(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("VM profile or writer is too large")
    return data


def profile_from_writer(path: Path) -> dict[str, str]:
    name = SCRIPT_NAME.fullmatch(path.name)
    if not name:
        raise ValueError("Unknown writer name")
    text = read_limited(path, 2 * 1024 * 1024).decode("utf-8-sig").replace("\r\n", "\n")
    pattern = SHELL_FIELD if name[2].lower() == "sh" else WINDOWS_FIELD
    fields = pattern.findall(text)
    if len(fields) != 1:
        raise ValueError("Expected exactly one embedded profile")
    values = parse_profile(base64.b64decode(fields[0], validate=True))
    vmid = values.get("PVE_THIN_CLIENT_PRESET_BEAGLE_VMID", "")
    if vmid != name[1] or not re.fullmatch(r"[1-9][0-9]{0,9}", vmid):
        raise ValueError("The VM ID does not match the filename")
    return values


def removable_volumes(disks: list[dict]):
    for disk in disks:
        if disk.get("type") != "disk" or disk.get("tran") != "usb" or disk.get("rm") not in (True, "1"):
            continue
        for volume in [disk, *disk.get("children", [])]:
            if (volume.get("type") in ("disk", "part") and volume.get("fstype") == "vfat"
                    and not any(volume.get("mountpoints") or [])):
                yield volume["path"]


def find_usb_profile() -> dict[str, str]:
    devices = json.loads(subprocess.check_output(
        ["lsblk", "-Jp", "--tree", "-o", "PATH,TYPE,TRAN,RM,FSTYPE,MOUNTPOINTS"], timeout=10,
    ))
    selected = None
    for device in removable_volumes(devices["blockdevices"]):
        mount = Path(tempfile.mkdtemp(dir="/run", prefix="beagle-profile-"))
        try:
            result = subprocess.run(
                ["mount", "-t", "vfat", "-o", "ro,nosuid,nodev,noexec,umask=077", device, str(mount)],
                check=False, timeout=15, stderr=subprocess.DEVNULL,
            )
            if result.returncode:
                continue
            try:
                for entry in mount.iterdir():
                    if not SCRIPT_NAME.fullmatch(entry.name):
                        continue
                    if selected is not None:
                        raise ValueError("Multiple VM scripts found. Leave only one on the USB stick.")
                    selected = profile_from_writer(entry)
            finally:
                subprocess.run(["umount", str(mount)], check=True, timeout=15)
        finally:
            # Never recursively remove a mount directory, even if unmount fails.
            mount.rmdir()
    if not selected:
        raise ValueError("No VM script found on a removable FAT32 USB stick.")
    return selected


def cache_profile(values: dict[str, str], state: Path) -> None:
    state.mkdir(parents=True, exist_ok=True)
    file = state / "bundled-preset.env"
    if file.exists():
        raise ValueError("A profile is already active")
    with tempfile.NamedTemporaryFile(mode="w", dir=state, encoding="utf-8", delete=False) as out:
        for key, value in values.items():
            out.write(f"{key}={shlex.quote(value)}\n")
    try:
        # Keep external drives out of the installation target list for this boot.
        (state / "bundled-preset.source").write_text("usb-profile\n", encoding="ascii")
        os.replace(out.name, file)
    finally:
        Path(out.name).unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--read", type=Path)
    mode.add_argument("--import-usb", action="store_true")
    args = parser.parse_args()
    try:
        if args.read:
            for key, value in parse_profile(read_limited(args.read, MAX_PROFILE)).items():
                print(f"{key}={value}")
        else:
            profile = find_usb_profile()
            cache_profile(profile, STATE)
            print(profile["PVE_THIN_CLIENT_PRESET_BEAGLE_VMID"])
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
        # Avoid echoing raw input, credentials or filenames to installation logs.
        print(f"Could not load a unique VM profile ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
