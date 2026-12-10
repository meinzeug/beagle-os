"""Exercise SSH failures without connecting to a real thin client."""
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def run_tunnel(tmp_path, error, status):
    ssh = tmp_path / 'ssh'
    ssh.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$ARG_LOG"\nprintf "%s\\n" "$ERROR" >&2\nexit "$STATUS"\n')
    ssh.chmod(0o755)
    env = dict(os.environ, BEAGLE_ADB_SSH_BIN=str(ssh), BEAGLE_ADB_SSH_KEY='/key',
               BEAGLE_ADB_KNOWN_HOSTS='/known', BEAGLE_ADB_SSH_TARGET='thinclient@example',
               ERROR=error, STATUS=str(status), ARG_LOG=str(tmp_path / 'args'))
    result = subprocess.run(['bash', str(ROOT / 'scripts/beagle-adb-tunnel')], env=env,
                            capture_output=True, text=True, timeout=5)
    return result, (tmp_path / 'args').read_text()


def test_changed_host_key_stops_retries_and_keeps_verification(tmp_path):
    result, args = run_tunnel(tmp_path, 'Host key verification failed.', 255)
    assert result.returncode == 78
    assert 'verify the thin-client host key independently' in result.stderr
    assert 'StrictHostKeyChecking=yes' in args
    assert 'UserKnownHostsFile=/known' in args
    assert '127.0.0.1:5038:127.0.0.1:5037' in args


def test_network_error_remains_retryable(tmp_path):
    result, _ = run_tunnel(tmp_path, 'Connection timed out', 255)
    assert result.returncode == 255


def test_clean_disconnect_is_restarted_by_systemd(tmp_path):
    result, _ = run_tunnel(tmp_path, '', 0)
    assert result.returncode == 0
    unit = (ROOT / 'scripts/lib/beagle-adb-tunnel.service').read_text()
    assert 'Restart=always' in unit and 'RestartPreventExitStatus=78' in unit
