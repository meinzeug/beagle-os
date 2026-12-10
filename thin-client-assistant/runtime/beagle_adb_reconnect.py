#!/usr/bin/env python3
"""Reconnect only to the wireless debugging address enrolled on this client."""
import ipaddress
from pathlib import Path
import subprocess

from beagle_adb_listener import live_state


def reconnect(config, run=subprocess.run):
    try:
        peer = config.read_text().strip()
    except FileNotFoundError:
        return
    host, sep, port = peer.rpartition(':')
    if not sep or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError(f'Expected an IP address and connection port in {config}')
    ip = ipaddress.ip_address(host.removeprefix('[').removesuffix(']'))
    if host != (f'[{ip}]' if ip.version == 6 else str(ip)):
        raise ValueError(f'Invalid wireless debugging address in {config}')
    adb = ['/usr/bin/adb', '-H', '127.0.0.1', '-P', '5037']
    devices = run([*adb, 'devices'], check=True, capture_output=True, text=True, timeout=4)
    if [peer, 'device'] not in [line.split() for line in devices.stdout.splitlines()]:
        run([*adb, 'connect', peer], check=True, timeout=8)


if __name__ == '__main__':
    state = live_state()
    config = (state if state else Path('/etc/beagle-os')) / 'adb-wireless-endpoint'
    reconnect(config)
