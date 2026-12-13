#!/usr/bin/env python3
"""Boot a simulated Beagle USB stick or ISO and verify the resulting local desktop.

Only use disposable test profiles. QEMU sees either a snapshot of a regular
raw file or a read-only ISO and a second read-only profile stick. A fresh
loopback-only network namespace keeps the test manager offline while letting
QEMU supply a DHCP lease with a default route. Use PrivateNetwork=yes.
"""
import argparse
import contextlib
import json
import os
import re
import shlex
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
    "[No Bundled Preset Found]", "[No Network Hardware]", "[VM profile not loaded]", "[Installer busy]",
)
FIRMWARE = ("bios", "uefi")
ISO_MEDIA = ("usb", "dvd")
USB_CONTROLLERS = {"xhci": "qemu-xhci", "ehci": "usb-ehci"}
# Only fixed models, guest device names and partition paths go into the test.
DISKS = {
    "virtio": ("virtio-blk-pci", "/dev/vda", "/dev/vda2"),
    "sata": ("ide-hd,bus=ahci.0", "/dev/sda", "/dev/sda2"),
    "nvme": ("nvme", "/dev/nvme0n1", "/dev/nvme0n1p2"),
}


def qemu_args(work: Path, firmware: str, stick: Path | None, target: Path | None, port: int | None,
              *, offline_install: bool = False, disk_bus="virtio", usb_controller="xhci", iso_medium=None):
    if disk_bus not in DISKS or usb_controller not in USB_CONTROLLERS:
        raise ValueError("Unknown virtual hardware")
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
    if iso_medium is not None:
        profile = work / "profile.raw"
        if (iso_medium not in ISO_MEDIA or not stick or not target or port is not None
                or not profile.is_file() or profile.is_symlink()):
            raise ValueError("Invalid ISO or profile stick configuration")
        boot = "ide-cd,drive=disc" if iso_medium == "dvd" else "usb-storage,drive=disc,removable=on"
        escaped = str(stick).replace(",", ",,")
        args += ["-device", USB_CONTROLLERS[usb_controller],
                 "-qmp", "unix:installer.qmp,server=on,wait=off",
                 "-drive", f"if=none,id=disc,format=raw,readonly=on,file={escaped}",
                 "-device", f"{boot},bootindex=1",
                 "-drive", "if=none,id=profile,format=raw,readonly=on,file=profile.raw",
                 "-device", "usb-storage,id=profileusb,drive=profile,removable=on,serial=BEAGLEPROFILE"]
    elif stick:
        escaped = str(stick).replace(",", ",,")
        args += ["-device", USB_CONTROLLERS[usb_controller],
                 "-drive", f"if=none,id=stick,format=raw,snapshot=on,file={escaped}",
                 "-device", "usb-storage,drive=stick,removable=on,serial=BEAGLELABUSB,bootindex=1"]
    if target:
        # Never accept a destination from the command line.
        if target != work / "target.raw" or not target.is_file() or target.is_symlink():
            raise ValueError("Invalid scratch disk")
        if disk_bus == "sata":
            args += ["-device", "ich9-ahci,id=ahci"]
        model = DISKS[disk_bus][0]
        args += ["-drive", "if=none,id=target,format=raw,file=target.raw",
                 "-device", f"{model},drive=target,serial=BEAGLEINSTALL,bootindex=2"]
    return args


@contextlib.contextmanager
def guest(work: Path, firmware: str, stick: Path | None, target: Path | None, port=None,
          *, offline_install: bool = False, disk_bus="virtio", usb_controller="xhci", iso_medium=None):
    args = qemu_args(work, firmware, stick, target, port, offline_install=offline_install,
                     disk_bus=disk_bus, usb_controller=usb_controller, iso_medium=iso_medium)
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


def make_profile_stick(work: Path, writer: Path) -> str:
    """Copy the original dashboard script as data. The installer parses the preset."""
    name = re.fullmatch(r"pve-thin-client-(?:usb-installer|live-usb)-vm-([1-9][0-9]{0,9})\.(?:sh|ps1)",
                        writer.name, re.IGNORECASE)
    if not name or not writer.is_file() or writer.is_symlink() or not 0 < writer.stat().st_size <= 2 * 1024**2:
        raise ValueError("Provide the original VM-specific .sh or .ps1 download")
    image = work / "profile.raw"
    with image.open("xb") as disk:
        disk.truncate(128 * 1024**2)
    subprocess.run(["sfdisk", "--quiet", image], check=True, input=b"label: dos\nstart=2048, type=c\n")
    subprocess.run(["mkfs.vfat", "-F", "32", "-n", "QAPROFILE", "--offset=2048", image],
                   check=True, stdout=subprocess.DEVNULL)
    volume = f"{image}@@1048576"
    subprocess.run(["mcopy", "-i", volume, writer.resolve(), "::/"], check=True)
    if subprocess.check_output(["mtype", "-i", volume, "::/" + writer.name]) != writer.read_bytes():
        raise RuntimeError("The profile stick failed readback")
    return name[1]


def unplug_profile(work: Path) -> None:
    # The installer explicitly asks for removal of just the profile stick.
    # Its DEVICE_DELETED event may arrive before the command acknowledgement.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        sock.connect(str(work / "installer.qmp"))
        with sock.makefile("rb") as events:
            if "QMP" not in json.loads(events.readline()):
                raise RuntimeError("Missing installer monitor")
            for name, arguments in (("qmp_capabilities", {}), ("device_del", {"id": "profileusb"})):
                message = {"execute": name, "arguments": arguments}
                sock.sendall(json.dumps(message).encode() + b"\n")
                acknowledged = False
                removed = name != "device_del"
                while not (acknowledged and removed):
                    reply = json.loads(events.readline())
                    if "error" in reply:
                        raise RuntimeError("Cannot remove the VM profile stick")
                    if "return" in reply:
                        acknowledged = True
                    if reply.get("event") == "DEVICE_DELETED" and reply.get("data", {}).get("device") == "profileusb":
                        removed = True
    print("VM profile read and secondary stick removed", flush=True)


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
        ((f"The disk {DISKS[args.disk_bus][1]} will be fully erased.", "Type YES to continue:"), b"YES"),
        (("Installation is complete. Remove the USB stick now.", "Press ENTER to continue."), b""),
    ]
    medium = args.iso_medium
    vmid = None
    if medium:
        vmid = make_profile_stick(work, args.profile_writer)
        steps[:0] = [
            (("[Beagle OS Installer]", "1) Load VM profile from USB", "Choice:"), b"1"),
            (("[VM profile loaded]", "Press ENTER to continue."), b""),
        ]
    with guest(work, args.firmware, args.stick, target, offline_install=args.offline_install,
               disk_bus=args.disk_bus, usb_controller=args.usb_controller, iso_medium=medium) as proc:
        deadline = time.monotonic() + args.timeout
        start = 0
        for terms, answer in steps:
            while time.monotonic() < deadline and proc.poll() is None:
                text = console(work)
                screen = text[start:]
                if answer == b"YES" and "Type YES to continue:" in screen:
                    disks = re.findall(r"The disk (\S+) will be fully erased\.", screen)
                    if disks != [DISKS[args.disk_bus][1]]:
                        raise RuntimeError("Unexpected or ambiguous installation disk")
                if all(term in screen for term in terms):
                    if terms[0] == "[VM profile loaded]":
                        if re.findall(r"VM ([0-9]+) is ready\.", screen) != [vmid]:
                            raise RuntimeError("Unexpected or ambiguous VM profile")
                        unplug_profile(work)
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


# Run in the disposable guest. Only the exit code crosses the SSH boundary.
# Test it against an isolated directory tree without starting a virtual machine.
HEALTH_PROBE = """
import json
from pathlib import Path
import runpy
import sys

root = Path(sys.argv[1])
def read_pairs(path):
    return dict(line.split("=", 1) for line in (root / path).read_text().splitlines() if "=" in line)

health = read_pairs("var/lib/beagle-os/health.status")
status = json.loads((root / "var/lib/beagle-os/update/status.json").read_text())
version = read_pairs("etc/beagle-os/build-info").get("PROJECT_VERSION")
# The private network deliberately lacks a streaming target.
ok = (health.get("autologin_state") == "active"
      and health.get("beagle_stream_client_binary") == "1"
      and health.get("beagle_stream_binary") == "1"
      and status.get("health_failure") is False
      and status.get("rollback_recommended") is False
      and not status.get("health_error")
      and status.get("state") in {"current", "idle", "disabled"}
      and version and version == status.get("current_version")
      and status.get("pending_reboot") is False and status.get("pending_confirm") is False)
if status.get("state") == "disabled":
    updater = runpy.run_path(str(root / "usr/local/sbin/beagle-update-client"))
    _, config = updater["load_config"]()
    ok = ok and not updater["bool_from_config"](config.get("PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED", "1"), True)
if sys.argv[2] == "disk":
    manifest = json.loads((root / "run/live/medium/pve-thin-client/state/install-manifest.json").read_text())
    ok = (ok and version == manifest.get("project_version")
          and manifest.get("installed_slot") == status.get("current_slot") == "a")
sys.exit(0 if ok else 1)
"""


def desktop_check(firmware: str, installed: bool, *, verify_health: bool = False, disk_bus="virtio") -> str:
    probe = ""
    if verify_health:
        probe = shlex.join(["sudo", "-n", "python3", "-I", "-c", HEALTH_PROBE, "/", "disk" if installed else "live"])
    medium = DISKS[disk_bus][2] + " ext4" if installed else "/dev/sda1 vfat"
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
{probe}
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
        "-p", str(port), "thinclient@127.0.0.1",
        desktop_check(firmware, bool(target), verify_health=args.verify_health, disk_bus=args.disk_bus),
    ]
    with guest(work, firmware, None if target else args.stick, target, port,
               disk_bus=args.disk_bus, usb_controller=args.usb_controller) as proc:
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
                extra = " health" if args.verify_health else ""
                hardware = f"usb={args.usb_controller} disk={args.disk_bus if target else 'none'}"
                print(f"BEAGLE_USB_DESKTOP_OK {args.kind} {firmware} DHCP Xorg Openbox client{extra} {hardware}", flush=True)
                return
            if result.returncode in (5, 6, 7):
                raise RuntimeError("The test login or host key was rejected")
    raise RuntimeError("The test desktop did not pass its SSH checks")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("live", "installer", "iso"))
    parser.add_argument("stick", type=Path, help="raw file from test-thin-client-usb-writer.sh or generic ISO")
    parser.add_argument("--profile-writer", type=Path, help="VM-specific .sh or .ps1 to copy onto a second USB stick")
    parser.add_argument("--iso-medium", choices=ISO_MEDIA, help="expose the ISO as a USB stick (default) or DVD")
    parser.add_argument("--firmware", choices=FIRMWARE, default="uefi")
    parser.add_argument("--disk-firmware", choices=FIRMWARE, help="optional firmware for the cold boot")
    parser.add_argument("--usb-controller", choices=USB_CONTROLLERS, default="xhci",
                        help="USB 3 (xhci) or USB 2 (ehci) for the simulated stick")
    parser.add_argument("--disk-bus", choices=DISKS, help="model of the new, disposable installation target")
    parser.add_argument("--offline-install", action="store_true",
                        help="omit the network adapter during installation, then check DHCP after the cold boot")
    parser.add_argument("--verify-health", action="store_true",
                        help="also check autologin, local health and fresh disk slot via the test user's sudo access")
    parser.add_argument("--password-file", type=Path, required=True, help="private test-only thinclient password file")
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per boot")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Run QEMU as an unprivileged user")
    if args.kind == "live" and (args.disk_firmware or args.disk_bus or args.offline_install):
        parser.error("Select installer or iso for a disk installation")
    args.disk_bus = args.disk_bus or "virtio"
    if not args.stick.is_file() or args.stick.is_symlink():
        parser.error("A regular test image is required")
    if args.kind == "iso":
        if not args.profile_writer:
            parser.error("The generic ISO requires --profile-writer")
        args.iso_medium = args.iso_medium or "usb"
        with args.stick.open("rb") as image:
            image.seek(16 * 2048)
            if image.read(7) != b"\x01CD001\x01":
                parser.error("Expected an ISO 9660 image")
    elif args.profile_writer or args.iso_medium:
        parser.error("--profile-writer and --iso-medium apply only to iso")
    elif args.stick.stat().st_size != 8 * 1024**3:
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
        target = install(work, args) if args.kind != "live" else None
        desktop(work, args, target)


if __name__ == "__main__":
    main()
