#!/usr/bin/env python3
"""Install a stock server ISO onto a new temporary UEFI disk and exercise first-boot HTTP endpoints."""
import argparse
import contextlib
import http.client
import json
import os
import secrets
import select
import shlex
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
from pathlib import Path


@contextlib.contextmanager
def guest(args):
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()


def installer_diagnostics(proc, password):
    # The installer log can include provisioning commands. Only retain bounded
    # diagnostic lines and remove generated values before writing CI output.
    proc.stdin.write(b"printf '\\nBEAGLE_DIAG_%d_BEGIN\\n' 23; "
                     b"grep -Ei 'step:|^E: |error|failed|no space|unable|not found|temporary failure' "
                     b"/var/log/beagle-server-installer.log | tail -12; "
                     b"journalctl -u beagle-iso-acceptance --no-pager -o cat -n 100 | "
                     b"grep -Ei 'installer failure in|^E: |error:|failed|not found|no such file|permission denied|no space|cannot|unable|requires' | tail -18; "
                     b"df -h / /mnt/beagle-server-target 2>/dev/null; printf 'BEAGLE_DIAG_%d_END\\n' 23\n")
    proc.stdin.flush()
    capture = b""
    end = time.monotonic() + 10
    while time.monotonic() < end and b"BEAGLE_DIAG_23_END" not in capture:
        if select.select([proc.stdout], [], [], 1)[0]:
            data = os.read(proc.stdout.fileno(), 8192)
            if not data:
                break
            capture = (capture + data)[-16384:]
    excerpt = capture.partition(b"BEAGLE_DIAG_23_BEGIN")[2].partition(b"BEAGLE_DIAG_23_END")[0]
    for line in excerpt.decode(errors="replace").splitlines():
        if line and not any(word in line.lower() for word in ("password", "token", "authorization", "secret", "private key")):
            print(line.replace(password, "[redacted]")[:240], flush=True)


SERIAL_INSTALL_COMMAND = (
    b"systemctl mask --runtime --now getty@tty1.service && "
    b"mount -o ro,nosuid,nodev /dev/disk/by-label/BEAGLESEED /media && "
    b"test -r /media/beagle-seed.yaml && systemd-run --unit=beagle-iso-acceptance "
    b"/usr/local/bin/beagle-server-installer || echo INSTALL_FAIL_$((10+7))\n"
)


def install(proc, deadline, password):
    started = False
    last_poll = 0
    tail = b""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            if started and proc.returncode == 0:
                return
            raise RuntimeError(f"Installer VM exited early ({proc.returncode})")
        if select.select([proc.stdout], [], [], 2)[0]:
            data = os.read(proc.stdout.fileno(), 8192)
            tail = (tail + data)[-12000:]
        if not started and b"root@beagle-server-installer:" in tail:
            # The stock graphical tty1 also runs the installer automatically.
            # Stop its getty before exposing the seed, then launch only this unit.
            proc.stdin.write(SERIAL_INSTALL_COMMAND)
            proc.stdin.flush()
            started = True
            last_poll = time.monotonic()
            print("Started stock installer with a separate read-only seed", flush=True)
        if b"INSTALL_FAIL_17" in tail:
            installer_diagnostics(proc, password)
            raise RuntimeError("Installer failed on the fresh disk")
        if started and time.monotonic() - last_poll > 60:
            proc.stdin.write(b"if systemctl is-failed --quiet beagle-iso-acceptance; then echo INSTALL_FAIL_$((10+7)); fi\n")
            proc.stdin.flush()
            last_poll = time.monotonic()
            print("Waiting for the automatic reboot", flush=True)
    raise TimeoutError("The installer did not reboot in time")


def dashboard(port, proc, deadline, password, browser_screenshot=None):
    def request(method, path, payload=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        conn = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=12)
        try:
            conn.request(method, path, body=json.dumps(payload) if payload is not None else None, headers=headers)
            response = conn.getresponse()
            body = response.read()
            if response.status not in (200, 201):
                raise RuntimeError(f"{method} {path} returned {response.status}")
            return body
        finally:
            conn.close()

    prefix = "/beagle-api/api/v1"
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            # Trust only the new guest's certificate on our loopback forwarding port.
            cert = ssl.get_server_certificate(("127.0.0.1", port), timeout=4)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.load_verify_locations(cadata=cert)
            body = json.loads(request("GET", prefix + "/auth/onboarding/status"))
            if body.get("ok"):
                break
        except (OSError, ValueError, RuntimeError, http.client.HTTPException):
            time.sleep(3)
    else:
        if proc.poll() is not None:
            raise RuntimeError(f"Installed VM exited before onboarding (QEMU exit {proc.returncode})")
        raise TimeoutError("First-boot onboarding did not become available within five minutes")
    if b"auth-modal" not in request("GET", "/"):
        raise RuntimeError("Dashboard login form missing")
    if not body.get("onboarding", {}).get("pending"):
        raise RuntimeError("Unexpected onboarding state on first boot")
    creds = {"username": "operator", "password": password}
    if browser_screenshot:
        # Playwright bounds individual stages and writes progress directly to CI.
        # Leave headroom between those checks and the subprocess watchdog.
        try:
            subprocess.run(["node", str(Path(__file__).with_name("test-server-first-login.mjs"))],
                           input=json.dumps({"port": port, "certificate": cert, **creds,
                                             "screenshot": str(browser_screenshot)}),
                           text=True, check=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise TimeoutError("Chrome first-login watchdog expired; see the last Chrome stage above") from None
    else:
        request("POST", prefix + "/auth/onboarding/complete", {**creds, "password_confirm": password})
    session = json.loads(request("POST", prefix + "/auth/login", creds))
    token = session["access_token"]
    try:
        for path in ("/auth/me", "/health", "/vms", "/virtualization/overview"):
            data = json.loads(request("GET", prefix + path, token=token))
            if data.get("ok") is False:
                raise RuntimeError(f"First-boot check failed at {path}")
            if path == "/auth/me":
                logged_in = session["user"]
                current = data["user"]
                if not current.get("permissions") or any(
                    logged_in.get(key) != current.get(key)
                    for key in ("username", "role", "permissions", "tenant_id")
                ):
                    raise RuntimeError("Login and authenticated identity do not agree")
            if path == "/vms" and data.get("vms") != []:
                raise RuntimeError("Expected an empty first-boot inventory")
            print(f"Installed host {path} returned HTTP 200", flush=True)
    finally:
        result = json.loads(request("POST", prefix + "/auth/logout", {"refresh_token": session["refresh_token"]}, token))
        if not result.get("revoked"):
            raise RuntimeError("Failed to revoke the first-boot test session")


def check_installed_host(port, password, work, full_check):
    ssh = ["sshpass", "-e", "ssh", "-o", "PreferredAuthentications=password",
           "-o", "PubkeyAuthentication=no", "-o", "StrictHostKeyChecking=accept-new",
           "-o", f"UserKnownHostsFile={work}/host-check-known-hosts", "-o", "ConnectTimeout=12",
           "-p", str(port), "operator@127.0.0.1", "sudo -S -p '' timeout 150 /opt/beagle/scripts/check-beagle-host.sh"]
    env = {**os.environ, "SSHPASS": password}
    network_check = "sudo -S -p '' python3 -c " + shlex.quote("""
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

def virsh(*args):
    return subprocess.check_output(['virsh', '--connect', 'qemu:///system', *args], text=True)

assert 'beagle' in virsh('net-list', '--name').splitlines()
assert 'local' in virsh('pool-list', '--name').splitlines()
network = ET.fromstring(virsh('net-dumpxml', 'beagle'))
gateway = network.find('ip').attrib['address']
lines = Path('/etc/beagle/beagle-manager.env').read_text().splitlines()
callback = next(line.partition('=')[2].strip(chr(34) + chr(39)) for line in lines if line.startswith('BEAGLE_INTERNAL_CALLBACK_HOST='))
assert callback == gateway
assert not Path('/etc/beagle/libvirt-firstboot.pending').exists()
assert not Path('/etc/beagle/wireguard-firstboot.pending').exists()
assert subprocess.check_output(['systemctl', 'is-enabled', 'beagle-wireguard-reconcile.service'],
                               text=True).strip() == 'enabled'
# Check what the running manager received. An environment file written after
# the API started would leave the first enrolled thin client without a route.
pid = int(subprocess.check_output(['systemctl', 'show', '-p', 'MainPID', '--value', 'beagle-control-plane.service']))
assert pid > 1
env = dict(entry.split(b'=', 1) for entry in Path(f'/proc/{pid}/environ').read_bytes().split(bytes([0])) if b'=' in entry)
assert env.get(b'BEAGLE_WIREGUARD_ENABLED') == b'1'
iface = env[b'BEAGLE_WIREGUARD_INTERFACE'].decode()
port = subprocess.check_output(['wg', 'show', iface, 'listen-port']).strip()
assert port == env[b'BEAGLE_WIREGUARD_PORT'] and int(port) > 0
assert env[b'BEAGLE_WIREGUARD_SERVER_ENDPOINT'].endswith(b':' + port)
assert env[b'BEAGLE_WIREGUARD_SERVER_PUBLIC_KEY'] == subprocess.check_output(['wg', 'show', iface, 'public-key']).strip()
guard = subprocess.check_output(['nft', '-nn', 'list', 'table', 'inet', 'beagle_guard'])
assert b'udp dport ' + port + b' ' in guard
assert b'masquerade' in subprocess.check_output(['nft', 'list', 'table', 'ip', 'beagle_wireguard_nat'])
""")
    network = subprocess.run([*ssh[:-1], network_check], input=password + "\n", capture_output=True,
                             text=True, env=env, timeout=45)
    if network.returncode:
        raise RuntimeError(f"First-boot guest network, pool, callback or WireGuard check failed ({network.returncode})")
    print("First-boot guest network, local storage pool and callback gateway verified", flush=True)
    print("WireGuard verified in the running API, kernel and firewall", flush=True)
    if not full_check:
        return
    for attempt in range(1, 4):
        result = subprocess.run(ssh, input=password + "\n", capture_output=True, text=True, env=env, timeout=180)
        rows = result.stdout.splitlines()
        failed = [row for row in rows if row.startswith("ERR ")]
        print(f"Host validation {attempt}: {sum(row.startswith('OK ') for row in rows)} passed, "
              f"{len(failed)} reported failures, exit {result.returncode}", flush=True)
        for row in failed:
            print(row.replace(password, "[redacted]")[:250], flush=True)
        if result.returncode == 0 and "Host validation completed successfully." in rows:
            return
        if attempt < 3:
            time.sleep(60)
    raise RuntimeError("Installed candidate did not pass check-beagle-host.sh")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--timeout", type=int, default=5400, help="maximum installation time in seconds")
    parser.add_argument("--browser-screenshot", type=Path, help="perform first onboarding and login in Chrome, then save the inventory screenshot")
    parser.add_argument("--check-virtualization", action="store_true", help="verify the guest network, pool and callback after onboarding")
    parser.add_argument("--host-check", action="store_true", help="run the host validation script after onboarding")
    args = parser.parse_args()
    iso = args.iso.resolve(strict=True)
    if not iso.is_file():
        parser.error("Expected an ISO file")
    with tempfile.TemporaryDirectory(prefix="beagle-iso-install-") as workdir:
        work = Path(workdir)
        password = secrets.token_urlsafe(27)
        (work / "beagle-seed.yaml").write_text(
            "hostname: beagle-iso-test\nadmin_username: operator\nadmin_password: " + password +
            "\ndisk: /dev/vda\nraid: 0\nnetwork:\n  mode: dhcp\n  interface: ens3\n"
        )
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-V", "BEAGLESEED",
                        "-o", "seed.iso", "beagle-seed.yaml"], cwd=work, check=True)
        disk = work / "disk.qcow2"
        subprocess.run(["qemu-img", "create", "-f", "qcow2", str(disk), "48G"], check=True)
        ovmf = Path("/usr/share/OVMF")
        shutil.copyfile(ovmf / "OVMF_VARS_4M.fd", work / "vars.fd")
        with socket.socket() as sock, socket.socket() as ssh_socket:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            ssh_socket.bind(("127.0.0.1", 0))
            ssh_port = ssh_socket.getsockname()[1]
        ssh_forward = f",hostfwd=tcp:127.0.0.1:{ssh_port}-:22" if args.host_check or args.check_virtualization else ""
        qemu = ["qemu-system-x86_64", "-m", "2304", "-smp", "2", "-display", "none",
                "-monitor", "none", "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={ovmf}/OVMF_CODE_4M.fd",
                "-drive", f"if=pflash,format=raw,unit=1,file={work}/vars.fd",
                "-drive", f"if=virtio,format=qcow2,file={disk}", "-netdev",
                f"user,id=lan,ipv6=off,hostfwd=tcp:127.0.0.1:{port}-:443{ssh_forward}",
                "-device", "virtio-net-pci,netdev=lan,addr=03.0"]
        if os.access("/dev/kvm", os.R_OK | os.W_OK):
            qemu.extend(["-accel", "kvm", "-cpu", "host"])
        else:
            qemu.extend(["-accel", "tcg"])
        media = ["-drive", f"file={str(iso).replace(',', ',,')},media=cdrom,if=ide,index=2,readonly=on",
                 "-drive", f"file={work}/seed.iso,media=cdrom,if=ide,index=3,readonly=on", "-boot", "once=d"]
        with guest(qemu + media + ["-no-reboot", "-serial", "stdio"]) as proc:
            install(proc, time.monotonic() + args.timeout, password)
        print("Booting installed disk without installer or seed", flush=True)
        serial = work / "installed-serial.log"
        with guest(qemu + ["-serial", f"file:{serial}"]) as proc:
            try:
                dashboard(port, proc, time.monotonic() + 300, password, args.browser_screenshot)
                if args.host_check or args.check_virtualization:
                    check_installed_host(ssh_port, password, work, args.host_check)
            except Exception:
                for line in serial.read_text(errors="replace").splitlines()[-200:] if serial.exists() else []:
                    if any(marker in line for marker in ("BdsDxe:", "Linux version ", "Kernel panic", "ALERT!", "emergency mode", "login:", "Failed to start", "No bootable")):
                        print(line.replace(password, "[redacted]")[:250], flush=True)
                if proc.poll() is not None:
                    print("QEMU diagnostic:", proc.stdout.read(1024).decode(errors="replace").replace(password, "[redacted]"), flush=True)
                raise


if __name__ == "__main__":
    main()
