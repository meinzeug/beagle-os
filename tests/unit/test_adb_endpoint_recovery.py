"""Exercise per-client identity, wireless reconnects and ADB listener ownership."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from types import SimpleNamespace

import pytest

RUNTIME = Path(__file__).resolve().parents[2] / 'thin-client-assistant/runtime'
sys.path.insert(0, str(RUNTIME))
import beagle_adb_listener as listener
import beagle_adb_reconnect as wireless
from beagle_usb_inventory import inventory
sys.path.remove(str(RUNTIME))


def test_live_home_preserves_pairing_across_empty_boots(tmp_path):
    home = tmp_path / 'home'
    (home / '.android').mkdir(parents=True)
    (home / '.android/adbkey').write_text('test original')
    (home / '.android/adb_known_hosts.pb').write_bytes(b'test pairing')
    state = tmp_path / 'state'
    (state / 'adb-home').mkdir(parents=True, mode=0o700)
    enrolled = state / 'adb-vm-authorized-key'
    enrolled.touch()
    persistent = listener.prepare_home(home, state)
    assert (persistent / '.android/adbkey').read_text() == 'test original'
    assert (persistent / '.android/adbkey').stat().st_mode & 0o777 == 0o600
    (persistent / '.android/adbkey').write_text('updated')
    next_boot = tmp_path / 'new-home'
    next_boot.mkdir()
    assert listener.prepare_home(next_boot, state) == persistent
    assert (persistent / '.android/adbkey').read_text() == 'updated'
    assert (persistent / '.android/adb_known_hosts.pb').read_bytes() == b'test pairing'
    assert (next_boot / '.ssh/authorized_keys2').resolve() == enrolled
    other = next_boot / '.ssh/authorized_keys2'
    other.unlink()
    other.write_text('existing keys')
    listener.prepare_home(next_boot, state)
    assert other.read_text() == 'existing keys'
    assert listener.prepare_home(home, None) == home


@pytest.mark.parametrize('address', ['192.0.2.1:30881', '[2001:db8::1]:41000'])
def test_restore_one_wireless_endpoint_without_touching_online_devices(tmp_path, address):
    config = tmp_path / 'endpoint'
    calls = []
    online = 'other\tdevice\n'

    def run(args, **kwargs):
        calls.append(args[5:])
        return SimpleNamespace(stdout='List of devices attached\n' + online)

    wireless.reconnect(config, run)
    assert not calls
    config.write_text(address + '\n')
    wireless.reconnect(config, run)
    assert calls == [['devices'], ['connect', address]]
    online += address + '\tdevice\n'
    calls.clear()
    wireless.reconnect(config, run)
    assert calls == [['devices']]


def test_invalid_peer_never_reaches_adb(tmp_path):
    config = tmp_path / 'endpoint'
    config.write_text('bad.example:65536')
    with pytest.raises(ValueError):
        wireless.reconnect(config, lambda *args, **kwargs: pytest.fail('unexpected ADB call'))


@pytest.mark.skipif(not listener.ADB.exists() or not shutil.which('ss'), reason='requires distro adb and ss')
def test_managed_listener_takes_over_only_a_forked_adb_server(tmp_path):
    # A separate port, identity and disabled transports isolate the user's ADB.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    args = [str(listener.ADB), '-P', str(port)]
    env = dict(os.environ, HOME=str(tmp_path), ADB_USB='0', ADB_MDNS='0')
    def listeners():
        return subprocess.check_output(['ss', '-H', '-ltnp', f'sport = :{port}'], text=True).splitlines()
    subprocess.run([*args, 'start-server'], env=env, check=True, timeout=10)
    try:
        lines = listeners()
        assert len(lines) == 1
        listener.replace_desktop_server(lines[0], port + 1)
        assert listeners()
        listener.replace_desktop_server(lines[0], port)
        assert not listeners()
    finally:
        if listeners():
            subprocess.run([*args, 'kill-server'], env=env, timeout=5)


def test_inventory_uses_actual_kernel_and_userspace_exports(tmp_path):
    kernel = tmp_path / 'kernel'
    (kernel / '1-2').mkdir(parents=True)
    sysfs = tmp_path / 'sys'
    (sysfs / '1-1').mkdir(parents=True)
    (sysfs / '1-1/product').write_text('Test Android\n')
    output = ' - busid 1-1 (2717:0001)\n - busid 1-2 (1234:2345)\n - busid 1-3 (2345:3456)\n'
    result = inventory(output, {'1-1'}, kernel, sysfs)
    assert result['devices'][0]['product'] == 'Test Android'
    assert [entry['bound'] for entry in result['devices']] == [True, True, False]
    assert result['bound_count'] == 2
    assert inventory(output, set(), kernel, sysfs)['bound_count'] == 1
