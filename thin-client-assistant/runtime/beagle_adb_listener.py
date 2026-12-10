#!/usr/bin/env python3
"""Start a loopback ADB server with per-client pairing and no physical USB."""
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile

ADB = Path('/usr/bin/adb')
LIVE_MOUNTS = ('/run/beagle-live-medium', '/run/live/medium', '/lib/live/mount/medium')


def live_state():
    for mount in map(Path, LIVE_MOUNTS):
        state = mount / 'pve-thin-client/state'
        if mount.is_mount() and (state / 'thinclient.conf').is_file():
            return state
    return None


def prepare_home(home, state):
    if state is None:
        return home
    persistent = state / 'adb-home'
    if (not persistent.is_dir() or persistent.stat().st_uid != os.getuid()
            or not os.access(persistent, os.W_OK)):
        print('ADB pairing uses the desktop home. Persistent live storage is unavailable.', file=sys.stderr)
        return home
    android = persistent / '.android'
    if not android.exists():
        # Keep a previously paired identity intact on the first upgrade.
        with tempfile.TemporaryDirectory(dir=persistent) as temp:
            initial = Path(temp) / '.android'
            initial.mkdir(mode=0o700)
            for name in ('adbkey', 'adbkey.pub', 'adb_known_hosts.pb'):
                source = home / '.android' / name
                if source.is_file():
                    shutil.copyfile(source, initial / name)
                    (initial / name).chmod(0o600)
            initial.rename(android)
    # Live boots may have an empty desktop home. Use OpenSSH's second default
    # authorized-keys path only when the operator enrolled a dedicated VM key.
    enrolled = state / 'adb-vm-authorized-key'
    if enrolled.is_file():
        ssh = home / '.ssh'
        try:
            ssh.mkdir(mode=0o700, exist_ok=True)
            (ssh / 'authorized_keys2').symlink_to(enrolled)
        except FileExistsError:
            pass
        except OSError as error:
            print(f'Could not link the enrolled VM key: {error}', file=sys.stderr)
    return persistent


def replace_desktop_server(line, port=5037):
    fields = line.split()
    if len(fields) < 6 or fields[3] != f'127.0.0.1:{port}':
        return
    match = re.search(r'"adb",pid=(\d+),fd=(\d+)', line)
    if not match:
        return
    pid = int(match[1])
    try:
        handle = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        proc = Path('/proc') / str(pid)
        if proc.stat().st_uid != os.getuid() or not (proc / 'exe').samefile(ADB):
            return
        args = (proc / 'cmdline').read_bytes().split(b'\0')
        if b'fork-server' not in args or b'server' not in args:
            return
        endpoints = {f'tcp:{port}'.encode(), f'tcp:127.0.0.1:{port}'.encode(),
                     f'tcp:localhost:{port}'.encode()}
        if not any(arg == b'-L' and value in endpoints for arg, value in zip(args, args[1:])):
            return
        if not (proc / 'fd' / match[2]).is_socket():
            return
        print('Releasing the desktop ADB server so USB/IP can claim the phone.', flush=True)
        signal.pidfd_send_signal(handle, signal.SIGTERM)
        poll = select.poll()
        poll.register(handle, select.POLLIN)
        poll.poll(3000)
    except (FileNotFoundError, ProcessLookupError):
        pass
    finally:
        os.close(handle)


if __name__ == '__main__':
    if os.getuid() == 0:
        sys.exit('Run as the thin-client desktop user')
    result = subprocess.run(['ss', '-H', '-ltnp', 'sport = :5037'], check=True,
                            capture_output=True, text=True, timeout=5)
    for listener in result.stdout.splitlines():
        replace_desktop_server(listener)
    os.umask(0o077)
    os.environ['HOME'] = str(prepare_home(Path.home(), live_state()))
    os.execv(ADB, [str(ADB), '-L', 'tcp:5037', 'server', 'nodaemon'])
