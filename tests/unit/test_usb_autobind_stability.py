"""Regression coverage for USB/IP reconciliation and guest configuration."""
import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'thin-client-assistant/runtime/beagle_usb_runtime_usbipd.sh'
ATTACH = ROOT / 'scripts/lib/beagle-usb-attach'
ACTIONS = ROOT / 'thin-client-assistant/runtime/beagle_usb_runtime_actions.sh'


class UsbStabilityTests(unittest.TestCase):
    def test_microphone_inventory_and_bind_agree_with_usb_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            devices = {
                '1-2.1.2': ('01', '01', '01', '03'),  # SC420 and its HID buttons
                '1-3': ('01', '0e'),  # webcam
                '1-4': ('03',),  # keyboard
                '1-5': ('01',),  # playback only
                '1-6': ('01', '07'),  # also exports a printer
            }
            for busid, classes in devices.items():
                (root / busid).mkdir()
                (root / busid / 'bDeviceClass').write_text('00')
                for index, code in enumerate(classes):
                    interface = root / f'{busid}:1.{index}'
                    interface.mkdir()
                    (interface / 'bInterfaceClass').write_text(code)
                if '01' in classes:
                    pcm = 'pcmC3D0p' if busid == '1-5' else 'pcmC3D0c'
                    (root / f'{busid}:1.0/sound/card3' / pcm).mkdir(parents=True)
            for script in (RUNTIME, RUNTIME.parent / 'beagle_usb_runtime_payloads.sh'):
                (root / script.name).write_text(script.read_text().replace('/sys/bus/usb/devices', tmp))
            usbip = root / 'usbip'
            usbip.write_text('#!/bin/sh\n' + ''.join(f'echo " - busid {busid} (3212:1a03)"\n' for busid in devices))
            usbip.chmod(0o755)
            script = r'''
source "$1/beagle_usb_runtime_payloads.sh"
BEAGLE_USB_RUNTIME_USBIPD_SH="$1/beagle_usb_runtime_usbipd.sh"
source "$2"
usbip_bin() { echo "$TEST_DIR/usbip"; }
require_enabled() { :; }
ensure_usbipd() { :; }
is_bound_to_usbip_host() { return 1; }
autobind_hotplug_device() { echo unexpected-bind; }
usb_list_json() { list_local_usb_json; }
bind_usb_device 1-2.1.2 && exit 10
bind_usb_device 1-4 && exit 11
_is_eligible_for_autobind 1-6 || exit 12
PVE_THIN_CLIENT_BEAGLE_AUDIO_INPUT_BRIDGE_ENABLED=0
_is_eligible_for_autobind 1-2.1.2 || exit 13
list_local_usb_json
'''
            result = subprocess.run(
                ['bash', '-euc', script, 'test', tmp, str(ACTIONS)], check=True,
                env=dict(os.environ, RUNTIME_SCRIPT_DIR=str(RUNTIME.parent), TEST_DIR=tmp,
                         PVE_THIN_CLIENT_BEAGLE_AUDIO_INPUT_BRIDGE_ENABLED='1'),
                timeout=10, capture_output=True, text=True,
            )
            mic, keyboard, disabled = map(json.loads, result.stdout.splitlines())
            self.assertEqual(mic, keyboard)
            self.assertEqual([d['busid'] for d in mic['devices'] if d.get('reserved_for') == 'microphone_bridge'],
                             ['1-2.1.2'])
            self.assertFalse(any('reserved_for' in d for d in disabled['devices']))
            self.assertIn('Beagle Thin Client Microphone', result.stderr)
            self.assertIn('refusing to bind local input/reserved USB device: 1-4', result.stderr)

    def test_mux_can_restart_while_tunnel_starts(self):
        script = r'''source "$1"
systemctl() { [[ "$*" == "show -p LoadState --value beagle-usbip-mux.service" ]] && echo "$LOAD"; }
LOAD=loaded
usb_forward_backend_port /bin/true
usb_forward_backend_port /missing/extender
LOAD=not-found
usb_forward_backend_port /bin/true
'''
        result = subprocess.run(['bash', '-ec', script, 'test', str(ACTIONS)], check=True,
                                capture_output=True, text=True, env=dict(os.environ, RUNTIME_SCRIPT_DIR=str(RUNTIME.parent)))
        self.assertEqual(result.stdout.splitlines(), ['3242', '3240', '3240'])

    def test_clean_usb_tunnel_disconnect_requests_a_restart(self):
        script = r'''source "$1/beagle_usb_runtime_env.sh"
source "$1/beagle_usb_runtime_actions.sh"
require_enabled() { :; }
usb_host() { echo example; }
usb_port() { echo 43100; }
usb_key_file() { echo "$ENROLLED"; }
usb_known_hosts_file() { echo "$ENROLLED"; }
auto_bind_eligible_devices() { :; }
sync_bound_devices() { :; }
start_audio_input_bridge() { :; }
audio_input_bridge_enabled() { return 1; }
append_extra_reverse_forwards() { :; }
ssh_bin() { echo true; }
pgrep_bin() { echo false; }
run_usb_tunnel_daemon
'''
        # Reuse a non-empty local fixture as the enrolled file in this shell test.
        result = subprocess.run(['bash', '-ec', script, 'test', str(RUNTIME.parent)],
                                capture_output=True, text=True, check=False, env=dict(os.environ,
                                RUNTIME_SCRIPT_DIR=str(RUNTIME.parent), ENROLLED=str(ACTIONS)))
        self.assertEqual(result.returncode, 75, result.stderr)

    def test_already_attached_device_is_not_rebound_or_daemon_restarted(self):
        script = r'''
source "$1"
usb_auto_bind() { echo 1; }
require_enabled() { :; }
is_bound_to_usbip_host() { return 0; }
bound_add() { :; }
state_bound_busids() { echo 1-2.1; }
ensure_usbipd() { :; }
usbip_bin() { echo false; }
restart_usbipd() { echo forbidden; return 1; }
autobind_hotplug_device 1-2.1
sync_bound_devices
'''
        result = subprocess.run(['bash', '-c', script, 'test', str(RUNTIME)], capture_output=True, text=True, check=True)
        self.assertNotIn('forbidden', result.stdout)

    def test_manual_bind_is_idempotent_and_preserves_other_devices(self):
        script = r'''BEAGLE_USB_RUNTIME_USBIPD_SH="$1"
source "$2"
require_enabled() { :; }
ensure_usbipd() { :; }
_is_eligible_for_autobind() { return 0; }
is_bound_to_usbip_host() { return 0; }
autobind_hotplug_device() { echo unexpected-rebind; return 1; }
restart_usbipd() { echo unexpected-restart; return 1; }
systemctl_bin() { echo /bin/true; }
bound_add() { :; }
usb_list_json() { echo ready; }
bind_usb_device 1-2.1
'''
        result = subprocess.run(['bash', '-c', script, 'test', str(RUNTIME), str(ACTIONS)], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'ready')

    def test_manual_bind_failure_is_not_recorded_as_success(self):
        script = r'''BEAGLE_USB_RUNTIME_USBIPD_SH="$1"
source "$2"
require_enabled() { :; }
ensure_usbipd() { :; }
_is_eligible_for_autobind() { return 0; }
is_bound_to_usbip_host() { return 1; }
autobind_hotplug_device() { return 0; }
systemctl_bin() { echo /bin/true; }
bound_add() { echo unexpected-saved; }
usb_list_json() { :; }
bind_usb_device 1-2.1
'''
        result = subprocess.run(['bash', '-c', script, 'test', str(RUNTIME), str(ACTIONS)], capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('unexpected-saved', result.stdout)
        self.assertIn('unable to bind', result.stderr)

    def test_successful_unbind_does_not_restart_usbip(self):
        script = r'''BEAGLE_USB_RUNTIME_USBIPD_SH="$1"
source "$2"
require_enabled() { :; }
is_bound_to_usbip_host() { return 0; }
usbip_bin() { echo /bin/true; }
bound_remove() { echo removed; }
restart_usbipd() { echo unexpected-restart; }
usb_list_json() { :; }
unbind_usb_device 1-2.1
'''
        result = subprocess.run(['bash', '-c', script, 'test', str(RUNTIME), str(ACTIONS)], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'removed')

    def test_failed_unbind_preserves_state_and_other_devices(self):
        script = r'''BEAGLE_USB_RUNTIME_USBIPD_SH="$1"
source "$2"
require_enabled() { :; }
is_bound_to_usbip_host() { return 0; }
usbip_bin() { echo /bin/false; }
bound_remove() { echo unexpected-removed; }
restart_usbipd() { echo unexpected-restart; }
usb_list_json() { :; }
unbind_usb_device 1-2.1
'''
        result = subprocess.run(['bash', '-c', script, 'test', str(RUNTIME), str(ACTIONS)], capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('unexpected', result.stdout)
        self.assertIn('unable to unbind', result.stderr)

    def test_guest_reads_configured_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'env').write_text('BEAGLE_USB_ATTACH_HOST=10.88.1.1\nBEAGLE_USB_ATTACH_PORT=3240\n')
            for name, content in {'modprobe': 'exit 0', 'usbip': 'echo "$*" >> "$CALLS"; exit 1'}.items():
                path = root / name
                path.write_text('#!/bin/sh\n' + content + '\n')
                path.chmod(0o755)
            env = dict(os.environ, PATH=f'{root}:' + os.environ['PATH'], CALLS=str(root / 'calls'), BEAGLE_USB_ATTACH_ENV_FILE=str(root / 'env'))
            proc = subprocess.Popen(
                ['bash', str(ATTACH)], env=env, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
            expected = '--tcp-port 3240 list -r 10.88.1.1'
            calls = root / 'calls'
            try:
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    if calls.is_file() and expected in calls.read_text():
                        break
                    time.sleep(.02)
                self.assertIn(expected, calls.read_text() if calls.is_file() else '')
            finally:
                # The shell can be waiting on a pipeline or a sleeping child.
                # Stop the whole isolated test session before deleting its files.
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)

    def test_guest_attaches_kernel_and_userspace_bus_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'env').write_text('BEAGLE_USB_ATTACH_HOST=127.0.0.1\nBEAGLE_USB_ATTACH_PORT=13240\n')
            commands = {
                'modprobe': 'exit 0',
                'sleep': 'exec /bin/sleep 10',
                'usbip': r'''case "$*" in
                  *" list "*) printf "    1-2.1.3: kernel device\\n    1-55-3: userspace device\\n    invalid-device: ignore\\n" ;;
                  *" attach "*) printf "%s\\n" "$*" >> "$CALLS" ;;
                  *) exit 0 ;;
                esac''',
            }
            for name, content in commands.items():
                path = root / name
                path.write_text('#!/bin/sh\n' + content + '\n')
                path.chmod(0o755)
            env = dict(os.environ, PATH=f'{root}:' + os.environ['PATH'], CALLS=str(root / 'calls'), BEAGLE_USB_ATTACH_ENV_FILE=str(root / 'env'))
            proc = subprocess.Popen(['bash', str(ATTACH)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                for _ in range(100):
                    if (root / 'calls').exists() and len((root / 'calls').read_text().splitlines()) >= 2:
                        break
                    time.sleep(.02)
                calls = (root / 'calls').read_text().splitlines()
                self.assertEqual(len(calls), 2)
                self.assertTrue(any('-b 1-2.1.3' in line for line in calls))
                self.assertTrue(any('-b 1-55-3' in line for line in calls))
            finally:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)

    def test_guest_distinguishes_bus_id_prefixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = {
                'modprobe': 'exit 0',
                'sleep': 'exec /bin/sleep 10',
                'usbip': r'''case "$*" in
                  *" list "*) printf "    1-2: phone\\n    1-2.1: attached\\n" ;;
                  "port") printf "usbip://127.0.0.1:3240/1-2.1\\n" ;;
                  *" attach "*) printf "%s\\n" "$*" >> "$CALLS" ;;
                esac''',
            }
            for name, content in commands.items():
                path = root / name
                path.write_text('#!/bin/sh\n' + content + '\n')
                path.chmod(0o755)
            env = dict(os.environ, PATH=f'{root}:' + os.environ['PATH'], CALLS=str(root / 'calls'),
                       BEAGLE_USB_ATTACH_PORT='3240')
            proc = subprocess.Popen(['bash', str(ATTACH)], env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                for _ in range(100):
                    if (root / 'calls').exists():
                        break
                    time.sleep(.02)
                calls = (root / 'calls').read_text().splitlines()
                self.assertEqual(len(calls), 1)
                self.assertTrue(calls[0].endswith('-b 1-2'))
            finally:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)

    def test_guest_does_not_confuse_local_port_with_remote_bus_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commands = {
                'modprobe': 'exit 0',
                'sleep': 'exec /bin/sleep 10',
                'usbip': r'''case "$*" in
                  *" list "*) printf "    3-2: new phone\\n" ;;
                  "port") printf "  3-2 -> usbip://127.0.0.1:3240/1-2\\n" ;;
                  *" attach "*) printf "%s\\n" "$*" >> "$CALLS" ;;
                esac''',
            }
            for name, content in commands.items():
                path = root / name
                path.write_text('#!/bin/sh\n' + content + '\n')
                path.chmod(0o755)
            env = dict(os.environ, PATH=f'{root}:' + os.environ['PATH'], CALLS=str(root / 'calls'),
                       BEAGLE_USB_ATTACH_PORT='3240')
            proc = subprocess.Popen(['bash', str(ATTACH)], env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                for _ in range(100):
                    if (root / 'calls').exists():
                        break
                    time.sleep(.02)
                self.assertTrue((root / 'calls').read_text().strip().endswith('-b 3-2'))
            finally:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)


if __name__ == '__main__':
    unittest.main()
