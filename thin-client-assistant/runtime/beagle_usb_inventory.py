#!/usr/bin/env python3
"""Report the USB devices and exports the endpoint currently has."""
import json
import subprocess
import sys

from beagle_android_usb_export import KERNEL_EXPORTS, SYSFS, exported_busids


def inventory(output, android, kernel=KERNEL_EXPORTS, sysfs=SYSFS, *, microphones=()):
    devices = []
    for line in output.splitlines():
        if line.lstrip().startswith('- busid '):
            prefix, _, ids = line.strip().partition('(')
            busid = prefix.split()[-1]
            device = {'busid': busid, 'description': ids.rstrip(')'),
                      'bound': busid in android or (kernel / busid).is_dir()}
            if not device['bound'] and busid in microphones:
                device['reserved_for'] = 'microphone_bridge'
            try:
                device['product'] = (sysfs / busid / 'product').read_text().strip()
            except OSError:
                pass
            devices.append(device)
        elif devices and line.startswith('    ') and line.strip():
            devices[-1].setdefault('interfaces', []).append(line.strip())
    return {'devices': devices, 'device_count': len(devices),
            'bound_count': sum(device['bound'] for device in devices)}


if __name__ == '__main__':
    try:
        android = exported_busids(timeout=2)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        android = set()
    try:
        output = subprocess.run([sys.argv[1], 'list', '-l'], capture_output=True,
                                text=True, check=True, timeout=4).stdout
    except (OSError, subprocess.SubprocessError):
        output = ''
    print(json.dumps(inventory(output, android, microphones=set(sys.argv[2:]))))
