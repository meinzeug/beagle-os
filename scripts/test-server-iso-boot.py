#!/usr/bin/env python3
"""Boot a server installer ISO from DVD and USB under both supported firmware types."""
import argparse
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import time

PROMPT = b"root@beagle-server-installer:"
CHECK = (
    b"test -x /usr/local/bin/beagle-server-installer && "
    b"test -s /run/live/medium/live/filesystem.squashfs && "
    b"echo BEAGLE_INSTALLER_$((15+16))_READY\n"
)
READY = b"BEAGLE_INSTALLER_31_READY"


def boot(iso, firmware, medium, work, timeout):
    args = ["qemu-system-x86_64", "-m", "1280", "-smp", "2", "-display", "none",
            "-monitor", "none", "-serial", "stdio", "-no-reboot", "-nic", "none"]
    if os.access("/dev/kvm", os.R_OK | os.W_OK):
        args.extend(["-accel", "kvm", "-cpu", "host"])
    else:
        args.extend(["-accel", "tcg"])
    if firmware == "uefi":
        ovmf = Path("/usr/share/OVMF")
        variables = work / "vars.fd"
        shutil.copyfile(ovmf / "OVMF_VARS_4M.fd", variables)
        args.extend(["-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={ovmf}/OVMF_CODE_4M.fd",
                     "-drive", f"if=pflash,format=raw,unit=1,file={variables}"])
    # The only guest storage is the read-only installation medium.
    device = "if=none,id=stick" if medium == "usb" else "media=cdrom,if=ide"
    args.extend(["-drive", f"{device},format=raw,readonly=on,file={str(iso).replace(',', ',,')}"])
    if medium == "usb":
        args.extend(["-device", "qemu-xhci", "-device", "usb-storage,drive=stick,bootindex=1"])
    else:
        args.extend(["-boot", "order=d"])
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + timeout
    output = b""
    sent = False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                if not selector.select(max(0, deadline - time.monotonic())):
                    break
                data = os.read(proc.stdout.fileno(), 8192)
                if not data:
                    break
                output = (output + data)[-16384:]
                if not sent and PROMPT in output:
                    proc.stdin.write(CHECK)
                    proc.stdin.flush()
                    sent = True
                if sent and READY in output:
                    print(f"{firmware}/{medium}: live filesystem and Beagle installer ready", flush=True)
                    return
        sys.stderr.buffer.write(output[-4000:])
        raise RuntimeError(f"{firmware}/{medium}: did not reach the live installer")
    finally:
        proc.kill()
        proc.wait()
        proc.stdin.close()
        proc.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--timeout", type=int, default=360, help="seconds allowed per boot")
    args = parser.parse_args()
    iso = args.iso.resolve(strict=True)
    with tempfile.TemporaryDirectory() as work:
        for firmware in ("bios", "uefi"):
            for medium in ("dvd", "usb"):
                boot(iso, firmware, medium, Path(work), args.timeout)


if __name__ == "__main__":
    main()
