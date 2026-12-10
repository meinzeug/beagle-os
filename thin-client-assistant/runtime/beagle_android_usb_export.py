#!/usr/bin/env python3
"""Export only Android ADB devices, without grabbing local input or media."""
import json
import logging
from pathlib import Path
import subprocess
import time

SYSFS = Path('/sys/bus/usb/devices')
KERNEL_EXPORTS = Path('/sys/bus/usb/drivers/usbip-host')
EXTENDER = '/usr/local/bin/beagle-usbip-extender'
SOCKET = '/run/beagle-android-usb/extender.sock'


def read(path):
    try:
        return path.read_text().strip().lower()
    except OSError:
        return ''


def eligible(device, sysfs=SYSFS):
    """Require ADB, and fail closed for HID, storage, media, BT and hubs."""
    if read(device / 'bDeviceClass') in ('03', '09', 'e0', ''):
        return False
    interfaces = list(sysfs.glob(device.name + ':*'))
    if not interfaces:
        return False
    adb = False
    for interface in interfaces:
        klass = read(interface / 'bInterfaceClass')
        subclass = read(interface / 'bInterfaceSubClass')
        protocol = read(interface / 'bInterfaceProtocol')
        # Only Android ADB and MTP/PTP/vendor interfaces are supported.
        if klass not in ('06', 'ff'):
            return False
        if (klass, subclass, protocol) == ('ff', '42', '01'):
            adb = True
    return adb


def candidates(sysfs=SYSFS, kernel_exports=KERNEL_EXPORTS):
    result = {}
    for device in sysfs.iterdir():
        if ':' in device.name or not (device / 'idVendor').is_file():
            continue
        if (kernel_exports / device.name).exists() or not eligible(device, sysfs):
            continue
        # Device address changes on unplug/replug even when the bus path is reused.
        identity = (read(device / 'busnum'), read(device / 'devnum'),
                    read(device / 'idVendor'), read(device / 'idProduct'))
        if all(identity):
            result[device.name] = identity
    return result


def call(*args, timeout=8):
    return subprocess.run([EXTENDER, '--socket', SOCKET, *args], check=True,
                          capture_output=True, text=True, timeout=timeout).stdout


def exported_busids(timeout=8):
    data = json.loads(call('--format', 'json', 'status', timeout=timeout))
    return {item['bus_id'] for item in data['exported_devices']}


def reconcile(previous, available, exported, action):
    """Rebind changed/removed devices; preserve unchanged active sessions."""
    current = dict(previous)
    for busid in sorted(exported):
        if busid not in available or (busid in previous and previous[busid] != available[busid]):
            if action('unbind', busid):
                exported.remove(busid)
                current.pop(busid, None)
    for busid in sorted(set(available) - exported):
        if action('bind', busid):
            current[busid] = available[busid]
    for busid in set(available) & exported:
        if busid not in previous or previous[busid] == available[busid]:
            current[busid] = available[busid]
    for busid in set(current) - set(available) - exported:
        current.pop(busid, None)
    return current


def main():
    previous = {}
    while True:
        try:
            available = candidates()
            exported = exported_busids()

            def action(verb, busid):
                try:
                    call(verb, '--busid', busid)
                    logging.info('%s Android USB device %s', verb, busid)
                    return True
                except (subprocess.SubprocessError, OSError) as exc:
                    logging.warning('%s %s failed: %s', verb, busid, exc)
                    return False

            previous = reconcile(previous, available, exported, action)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            logging.warning('Android USB export monitor: %s', exc)
        time.sleep(5)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    main()
