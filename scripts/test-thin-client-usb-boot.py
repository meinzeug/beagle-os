#!/usr/bin/env python3
"""Boot a simulated Beagle USB stick and verify the resulting local desktop.

Only use disposable test profiles. QEMU sees a snapshot of a regular raw file,
never a host block device. Use systemd-run with PrivateNetwork=yes. A fresh
loopback-only network namespace keeps the test manager offline while letting
QEMU supply a DHCP lease with a default route.
"""
import argparse
import contextlib
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import time
from pathlib import Path

DISK_BYTES = 14 * 1024**3
FATAL = (
    "Kernel panic", "Unable to find a medium", "systemd-ssh-generator failed with exit status",
    "[Preset Install Failed]", "[Ethernet Not Ready]", "[Target Disk Missing]",
    "[No Bundled Preset Found]", "[No Network Hardware]",
)
FIRMWARE = ("bios", "uefi")


def qemu_args(work: Path, firmware: str, stick: Path | None, target: Path | None, port: int | None,
              *, offline_install: bool = False):
    args = ["qemu-system-x86_64", "-nodefaults", "-display", "none", "-vga", "std",
            "-monitor", "none", "-no-reboot", "-boot", "strict=on", "-m", "1472",
            "-smp", "1", "-chardev", "stdio,id=tty,signal=off,logfile=serial.log",
            "-serial", "chardev:tty"]
    if os.access("/dev/kvm", os.R_OK | os.W_OK):
        args += ["-accel", "kvm", "-cpu", "host"]
    else:
        args += ["-accel", "tcg", "-cpu", "max"]
    # QEMU restrict=on also omits the DHCP gateway. That would leave a
    # correctly functioning Ethernet menu waiting for operator input.
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Run in a private loopback-only network namespace (PrivateNetwork=yes)")
    if offline_install and (not stick or not target or port is not None):
        raise ValueError("Only the installer may boot without a network adapter")
    network = "none" if offline_install else "user,model=virtio-net-pci"
    if port:
        network += f",hostfwd=tcp:127.0.0.1:{port}-:22"
    args += ["-nic", network]
    if firmware == "uefi":
        ovmf = Path("/usr/share/OVMF")
        shutil.copyfile(ovmf / "OVMF_VARS_4M.fd", work / "vars.fd")
        args += ["-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={ovmf}/OVMF_CODE_4M.fd",
                 "-drive", "if=pflash,unit=1,format=raw,file=vars.fd"]
    if stick:
        escaped = str(stick).replace(",", ",,")
        args += ["-device", "qemu-xhci",
                 "-drive", f"if=none,id=stick,format=raw,snapshot=on,file={escaped}",
                 "-device", "usb-storage,drive=stick,removable=on,serial=BEAGLELABUSB,bootindex=1"]
    if target:
        # Never accept a destination from the command line.
        if target != work / "target.raw" or not target.is_file() or target.is_symlink():
            raise ValueError("Invalid scratch disk")
        args += ["-drive", "if=none,id=target,format=raw,file=target.raw",
                 "-device", "virtio-blk-pci,drive=target,serial=BEAGLEINSTALL,bootindex=2"]
    return args


@contextlib.contextmanager
def guest(work: Path, firmware: str, stick: Path | None, target: Path | None, port=None,
          *, offline_install: bool = False):
    args = qemu_args(work, firmware, stick, target, port, offline_install=offline_install)
    (work / "serial.log").write_bytes(b"")
    # QEMU also creates a writable snapshot for the simulated USB device.
    env = {**os.environ, "TMPDIR": str(work.resolve())}
    with subprocess.Popen(args, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def console(work: Path) -> str:
    # Serial output can contain profile data. Never copy it to a CI log.
    text = (work / "serial.log").read_bytes().decode("utf-8", "replace")
    text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", text).replace("\r", "")
    for marker in FATAL:
        if marker in text:
            raise RuntimeError(f"Boot failed at {marker}")
    return text


def install(work: Path, args) -> Path:
    target = work / "target.raw"
    with target.open("xb") as disk:
        disk.truncate(DISK_BYTES)
    # With no wired or wireless device the first and only choice must be
    # the local payload. Never confirm disk erasure after a different prompt.
    network = "1) offline" if args.offline_install else "1) ethernet"
    steps = [
        (("[Beagle OS Installer]", "1) Start preset installation", "Choice:"), b"1"),
        (("[Internet Connection]", network, "Choice:"), b"1"),
        (("The disk /dev/vda will be fully erased.", "Type YES to continue:"), b"YES"),
        (("Installation is complete. Remove the USB stick now.", "Press ENTER to continue."), b""),
    ]
    with guest(work, args.firmware, args.stick, target, offline_install=args.offline_install) as proc:
        deadline = time.monotonic() + args.timeout
        start = 0
        for terms, answer in steps:
            while time.monotonic() < deadline and proc.poll() is None:
                text = console(work)
                if all(term in text[start:] for term in terms):
                    print(terms[0], flush=True)
                    start = len(text)
                    proc.stdin.write(answer + b"\n")
                    proc.stdin.flush()
                    break
                time.sleep(1)
            else:
                raise RuntimeError(f"Installer did not reach {terms[0]}")
        if proc.wait(timeout=180) != 0 or target.stat().st_blocks * 512 < 512 * 1024**2:
            raise RuntimeError("Installer failed to populate the test disk and reboot cleanly")
    print("Starting the installed disk with no removable media", flush=True)
    return target


def desktop_check(firmware: str, installed: bool) -> str:
    medium = "/dev/vda2 ext4" if installed else "/dev/sda1 vfat"
    firmware_test = "test -d /sys/firmware/efi" if firmware == "uefi" else "test ! -d /sys/firmware/efi"
    return f"""set -eu
{firmware_test}
grep -qw 'pve_thin_client.mode=runtime' /proc/cmdline
test "$(findmnt -rn -o SOURCE,FSTYPE /run/live/medium)" = "{medium}"
test "$(hostname)" = "$(uname -n)"
ip -4 -o addr show scope global |grep -q 'inet 10[.]0[.]2[.]'
ip -4 route show default |grep -q '^default via 10[.]0[.]2[.]2 '
systemctl is-active --quiet pve-thin-client-runtime.service
systemctl is-active --quiet beagle-netbridge-agent.service
test -x "$(command -v beagle-stream-client)"
test -x /opt/beagle-stream-client/usr/bin/beagle-stream || test -x /opt/beagle-stream-client/usr/bin/beagle-stream-client
pgrep -x Xorg >/dev/null
pgrep -x openbox >/dev/null
echo BEAGLE_USB_DESKTOP_OK
"""


def runtime_prepared(text: str) -> bool:
    # SSH starts with the live system, before the VM profile provisions the
    # local user. A connection at that point would test the wrong password.
    return bool(re.search(r"Finished (?:beagle-thin-client-pre|pve-thin-client-runtime)", text))


def desktop(work: Path, args, target: Path | None) -> None:
    firmware = (args.disk_firmware or args.firmware) if target else args.firmware
    # Reserve a random loopback port until startup. QEMU exits if the bind fails.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command = [
        "sshpass", "-f", str(args.password_file), "ssh", "-F", "/dev/null",
        "-o", "ConnectTimeout=35", "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={work / 'known_hosts'}", "-o", "PubkeyAuthentication=no",
        "-o", "NumberOfPasswordPrompts=1", "-o", "PasswordAuthentication=yes", "-n",
        "-p", str(port), "thinclient@127.0.0.1", desktop_check(firmware, bool(target)),
    ]
    with guest(work, firmware, None if target else args.stick, target, port) as proc:
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline and proc.poll() is None:
            time.sleep(5)
            if not runtime_prepared(console(work)):
                continue
            try:
                # The guest SSH socket can exist before a DHCP lease or a usable sshd.
                with socket.create_connection(("127.0.0.1", port), timeout=4) as connection:
                    if not connection.recv(128).startswith(b"SSH-"):
                        continue
                result = subprocess.run(command, check=False, capture_output=True, timeout=160)
            except (OSError, subprocess.TimeoutExpired) as exc:
                if isinstance(exc, FileNotFoundError):
                    raise
                continue
            if result.returncode == 0 and b"BEAGLE_USB_DESKTOP_OK" in result.stdout.splitlines():
                console(work)
                print(f"BEAGLE_USB_DESKTOP_OK {args.kind} {firmware} DHCP Xorg Openbox client", flush=True)
                return
            if result.returncode in (5, 6, 7):
                raise RuntimeError("The test login or host key was rejected")
    raise RuntimeError("The test desktop did not pass its SSH checks")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("live", "installer"))
    parser.add_argument("stick", type=Path, help="raw file from test-thin-client-usb-writer.sh")
    parser.add_argument("--firmware", choices=FIRMWARE, default="uefi")
    parser.add_argument("--disk-firmware", choices=FIRMWARE, help="optional firmware for the cold boot")
    parser.add_argument("--offline-install", action="store_true",
                        help="omit the network adapter during installation, then check DHCP after the cold boot")
    parser.add_argument("--password-file", type=Path, required=True, help="private test-only thinclient password file")
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per boot")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Run QEMU as an unprivileged user")
    if args.disk_firmware and args.kind != "installer":
        parser.error("--disk-firmware requires installer")
    if args.offline_install and args.kind != "installer":
        parser.error("--offline-install requires installer")
    if not args.stick.is_file() or args.stick.is_symlink() or args.stick.stat().st_size != 8 * 1024**3:
        parser.error("An 8 GiB regular raw test image is required")
    if not args.password_file.is_file() or args.password_file.is_symlink():
        parser.error("Provide a regular password file")
    auth = args.password_file.stat()
    if auth.st_uid != os.getuid() or stat.S_IMODE(auth.st_mode) & 0o077 or not 1 <= auth.st_size <= 512:
        parser.error("Use a private, nonempty test password file owned by the current user")
    args.stick = args.stick.resolve()
    args.password_file = args.password_file.resolve()
    os.umask(0o077)
    # On a 4 GiB runner /tmp may be a 2 GiB tmpfs. Two simultaneous
    # installations can fill it and silently pause QEMU on a write.
    scratch = os.environ.get("TMPDIR") or "/var/tmp"
    with tempfile.TemporaryDirectory(prefix="beagle-boot-", dir=scratch) as directory:
        work = Path(directory)
        target = install(work, args) if args.kind == "installer" else None
        desktop(work, args, target)


if __name__ == "__main__":
    main()
