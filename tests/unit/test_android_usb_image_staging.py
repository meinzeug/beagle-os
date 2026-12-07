"""Verify live-image overlay stages the Android USB runtime and its units."""
import os
from pathlib import Path
import subprocess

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
    assert (stage / 'etc/beagle-android-usb.toml').is_file()
    units = stage / 'etc/systemd/system'
    for name in ('beagle-android-usb-exporter.service', 'beagle-android-usb-monitor.service',
                 'beagle-usbip-mux.service'):
        assert (units / name).is_file()
        assert (units / 'multi-user.target.wants' / name).is_symlink()
    tunnel = (units / 'beagle-usb-tunnel.service').read_text()
    assert 'beagle-usbip-mux.service' in tunnel
    assert 'Wants=beagle-camera-forward.service beagle-camera-stream.service' in tunnel
    forward = (units / 'beagle-camera-forward.service').read_text()
    assert 'Restart=on-failure' in forward and 'beagle-usbctl.sh camera-tunnel' in forward
    assert (units / 'beagle-camera-stream.service').is_file()
