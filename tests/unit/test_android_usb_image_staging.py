"""Verify live-image overlay stages the Android USB runtime and its units."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_existing_live_image_overlay_stages_android_usb(tmp_path):
    script = (ROOT / 'scripts/prepare-host-downloads.sh').read_text()
    start = script.index('populate_live_rootfs_stage_from_repo() {')
    end = script.index('\nwrite_live_rootfs_overlay_defs() {', start)
    function = script[start:end]
    binary = tmp_path / 'extender'
    binary.write_text('pinned build output')
    binary.chmod(0o755)
    stage = tmp_path / 'stage'
    command = '''set -euo pipefail
bash() {
  if [[ "$1" == */ensure-beagle-usbip-extender.sh ]]; then
    printf '%s\\n' "$MOCK_EXTENDER"
  else
    command bash "$@"
  fi
}
''' + function + '\npopulate_live_rootfs_stage_from_repo "$STAGE" 0\n'
    env = dict(os.environ, ROOT_DIR=str(ROOT), MOCK_EXTENDER=str(binary), STAGE=str(stage))
    subprocess.run(['bash', '-c', command], env=env, check=True, timeout=30)
    assert (stage / 'usr/local/bin/beagle-usbip-extender').read_text() == 'pinned build output'
    assert (stage / 'usr/local/lib/pve-thin-client/runtime/beagle_usbip_mux.py').is_file()
    assert (stage / 'usr/local/lib/pve-thin-client/runtime/beagle_android_usb_export.py').is_file()
    runtime = stage / 'usr/local/lib/pve-thin-client/runtime'
    for name in ('beagle_adb_listener.py', 'beagle_adb_reconnect.py'):
        assert (runtime / name).is_file()
    assert (stage / 'etc/beagle-android-usb.toml').is_file()
    units = stage / 'etc/systemd/system'
    for name in ('beagle-android-usb-exporter.service', 'beagle-android-usb-monitor.service',
                 'beagle-usbip-mux.service', 'beagle-adb-local.service'):
        assert (units / name).is_file()
        assert (units / 'multi-user.target.wants' / name).is_symlink()
    bridge = 'beagle-netbridge-agent.service'
    assert (stage / 'usr/local/bin/beagle-netbridge-agent').read_bytes() == (
        ROOT / 'beagle-host/netbridge/beagle-netbridge-agent'
    ).read_bytes()
    assert (units / 'multi-user.target.wants' / bridge).readlink() == Path('/etc/systemd/system') / bridge
    assert (units / bridge).is_file()
    reconnect = (units / 'beagle-adb-reconnect.service').read_text()
    for base in ('/run/beagle-live-medium', '/run/live/medium', '/lib/live/mount/medium'):
        assert f'ConditionPathExists=|{base}/pve-thin-client/state/adb-wireless-endpoint' in reconnect
    assert 'ConditionPathExists=|/etc/beagle-os/adb-wireless-endpoint' in reconnect
    local = (units / 'beagle-adb-local.service').read_text()
    assert 'PrivateDevices=yes' in local and 'Environment=ADB_USB=0' in local
    assert 'Wants=beagle-adb-reconnect.timer' in local
    assert (units / 'beagle-adb-reconnect.timer').is_file()
    assert (units / 'beagle-adb-reconnect.service').is_file()
    tunnel = (units / 'beagle-usb-tunnel.service').read_text()
    assert 'beagle-usbip-mux.service' in tunnel
    assert 'Wants=beagle-camera-forward.service beagle-camera-stream.service' in tunnel
    forward = (units / 'beagle-camera-forward.service').read_text()
    assert 'Restart=on-failure' in forward and 'beagle-usbctl.sh camera-tunnel' in forward
    assert (units / 'beagle-camera-stream.service').is_file()


def test_native_staging_uses_the_configured_desktop_account(tmp_path):
    stage = tmp_path / 'stage'
    subprocess.run(['bash', str(ROOT / 'scripts/lib/stage-android-usb.sh'), str(stage),
                    '/bin/true', 'kiosk'], check=True)
    units = stage / 'etc/systemd/system'
    for name in ('beagle-adb-local.service', 'beagle-adb-reconnect.service'):
        assert (units / (name + '.d') / 'user.conf').read_text() == '[Service]\nUser=kiosk\n'
    for name in ('beagle-adb-local.service', 'beagle-usbip-mux.service'):
        assert os.readlink(units / 'multi-user.target.wants' / name) == f'/etc/systemd/system/{name}'
    for file in ('beagle-os/packages/base.list',
                 'thin-client-assistant/live-build/config/package-lists/pve-thin-client.list.chroot'):
        assert 'adb' in (ROOT / file).read_text().splitlines()


def test_retry_can_stage_stream_bundle_without_leaking_a_cleanup_trap(tmp_path):
    builder = (ROOT / 'scripts/build-thin-client-installer.sh').read_text()
    start = builder.index('stage_beagle_stream_client_assets()')
    end = builder.index('\ncleanup_stale_build_mounts()', start)
    appimage = tmp_path / 'fixture'
    appimage.write_text('#!/bin/sh\nmkdir -p squashfs-root/usr/bin\n'
                        'cp /bin/true squashfs-root/usr/bin/beagle-stream\n')
    temp = tmp_path / 'work'
    temp.mkdir()
    build = tmp_path / 'build'
    command = '''
set -euo pipefail
curl() { while [[ "$1" != -o ]]; do shift; done; cp "$FIXTURE" "$2"; }
verify_sha256() { :; }
patchelf() { :; }
''' + builder[start:end] + '''
stage_live_runtime() { stage_beagle_stream_client_assets; }
stage_live_runtime
stage_live_runtime
'''
    env = dict(os.environ, TMPDIR=str(temp), BUILD_DIR=str(build), FIXTURE=str(appimage),
               BEAGLE_STREAM_CLIENT_URL='fixture', BEAGLE_STREAM_CLIENT_SHA256='fixture')
    subprocess.run(['bash', '-c', command], env=env, check=True, timeout=15)
    assert (build / 'config/includes.chroot/opt/beagle-stream-client/usr/bin/beagle-stream').is_file()
    assert not list(temp.iterdir())
