"""Checks for the independent thin-client audio and camera bridges."""
from pathlib import Path
import os
import select
import shutil
import socket
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_audio_bridge_starts_as_unprivileged_user_without_log_directory():
    bridge = ROOT / 'thin-client-assistant/runtime/beagle_audio_input_bridge.py'
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(
        ['python3', str(bridge), '--host', '127.0.0.1', '--port', str(port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert process.stderr is not None
        ready, _, _ = select.select([process.stderr], [], [], 5)
        assert ready, 'audio bridge did not start'
        assert 'listening on 127.0.0.1' in process.stderr.readline()
        assert process.poll() is None
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_camera_mjpeg_stream_can_be_decoded_without_saving_images():
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        pytest.skip('ffmpeg not installed')
    source = subprocess.run(
        [ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
         '-i', 'testsrc=size=160x120:rate=5', '-frames:v', '3',
         '-threads', '1', '-c:v', 'mjpeg', '-f', 'mjpeg', 'pipe:1'],
        capture_output=True, timeout=15, check=True,
    )
    assert source.stdout
    decoded = subprocess.run(
        [ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'mjpeg',
         '-i', 'pipe:0', '-frames:v', '3', '-f', 'null', '-'],
        input=source.stdout, capture_output=True, timeout=15,
    )
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')


def test_camera_sender_and_guest_receivers_agree_on_wire_format():
    sender = (ROOT / 'thin-client-assistant/runtime/beagle-camera-stream').read_text()
    receiver = (ROOT / 'scripts/lib/beagle-camera-receive').read_text()
    provisioner = (ROOT / 'scripts/configure-beagle-stream-server-guest.sh').read_text()
    assert '-f mjpeg' in sender and 'tcp://127.0.0.1:${STREAM_PORT}' in sender
    assert '-f mjpeg' in receiver and 'v4l2loopback-ctl add' in receiver
    assert 'base64 -w0 "$SCRIPT_DIR/lib/beagle-camera-receive"' in provisioner


@pytest.mark.parametrize('ssh_exit,expected', [(255, 255), (0, 75)])
def test_camera_forward_requests_its_own_listener_and_retries(tmp_path, ssh_exit, expected):
    runtime = ROOT / 'thin-client-assistant/runtime'
    ssh = tmp_path / 'ssh'
    ssh.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS"\nexit "$SSH_EXIT"\n')
    ssh.chmod(0o755)
    key = tmp_path / 'key'
    key.write_text('fixture')
    env = {
        **os.environ, 'RUNTIME_SCRIPT_DIR': str(runtime), 'BEAGLE_SSH_BIN': str(ssh),
        'ARGS': str(tmp_path / 'args'), 'SSH_EXIT': str(ssh_exit),
        'PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_PRIVATE_KEY_FILE': str(key),
        'PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_KNOWN_HOSTS_FILE': str(key),
        'PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_HOST': 'manager.invalid',
        'PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_PORT': '43007',
        'PVE_THIN_CLIENT_BEAGLE_USB_ATTACH_HOST': '192.0.2.1',
        'PVE_THIN_CLIENT_BEAGLE_CAMERA_STREAM_PORT': '54007',
        'PVE_THIN_CLIENT_BEAGLE_CAMERA_LOCAL_STREAM_PORT': '8191',
    }
    command = 'source "$1/beagle_usb_runtime_env.sh"; source "$1/beagle_usb_runtime_actions.sh"; run_camera_tunnel'
    result = subprocess.run(['bash', '-euc', command, 'test', str(runtime)], env=env, timeout=5)
    assert result.returncode == expected
    args = (tmp_path / 'args').read_text().splitlines()
    assert args.count('-R') == 1
    assert args[args.index('-R') + 1] == '192.0.2.1:54007:127.0.0.1:8191'
    assert 'ExitOnForwardFailure=yes' in args and 'StrictHostKeyChecking=yes' in args
    (tmp_path / 'args').unlink()
    env['PVE_THIN_CLIENT_BEAGLE_USB_CAMERA_TUNNEL_ENABLED'] = '0'
    subprocess.run(['bash', '-euc', command, 'test', str(runtime)], env=env, timeout=5, check=True)
    assert not (tmp_path / 'args').exists()


def test_extender_builder_rejects_unverified_source(tmp_path):
    archive = tmp_path / 'wrong.tar.gz'
    archive.write_bytes(b'untrusted content')
    result = subprocess.run(
        ['bash', str(ROOT / 'scripts/build-beagle-usbip-extender.sh'), str(tmp_path / 'extender')],
        env={**os.environ, 'BEAGLE_EXTENDER_ARCHIVE': str(archive)},
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert 'checksum' in result.stderr
    assert not (tmp_path / 'extender').exists()


def test_native_image_installs_camera_units_and_executables(tmp_path):
    builder = (ROOT / 'scripts/build-beagle-os.sh').read_text()
    function = builder[builder.index('install_thin_client_runtime() {'):builder.index('\nseed_endpoint_profile()')]
    units = tmp_path / 'etc/systemd/system'
    units.mkdir(parents=True)
    (tmp_path / 'usr/local/sbin').mkdir(parents=True)
    subprocess.run(
        ['bash', '-euc', function + '\ninstall_thin_client_runtime'],
        env={**os.environ, 'ROOT_DIR': str(ROOT), 'ROOTFS_DIR': str(tmp_path)}, check=True, timeout=30,
    )
    for unit in ('beagle-camera-stream.service', 'beagle-camera-forward.service'):
        command = next(line for line in (units / unit).read_text().splitlines() if line.startswith('ExecStart='))
        executable = command.removeprefix('ExecStart=').split()[0]
        assert os.access(tmp_path / executable.lstrip('/'), os.X_OK)
    assert 'ffmpeg' in (ROOT / 'beagle-os/packages/base.list').read_text().splitlines()
