"""Exercise live-state host key restoration without touching system keys."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / 'thin-client-assistant/runtime/runtime_ssh_host_keys.sh'


class HostKeyPersistenceTests(unittest.TestCase):
    def test_missing_key_type_is_created_and_survives_reboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ssh_dir = root / 'ssh'
            state = root / 'state'
            ssh_dir.mkdir()
            state.mkdir()
            (ssh_dir / 'ssh_host_rsa_key').write_text('existing RSA')
            keygen = root / 'keygen'
            keygen.write_text('#!/bin/sh\n[ "$1" = -A ] || exit 1\n'
                              'test -s "$PVE_THIN_CLIENT_SSH_DIR/ssh_host_ed25519_key" || '
                              'printf stable > "$PVE_THIN_CLIENT_SSH_DIR/ssh_host_ed25519_key"\n')
            keygen.chmod(0o755)
            env = dict(os.environ, PVE_THIN_CLIENT_SSH_DIR=str(ssh_dir),
                       BEAGLE_SSH_KEYGEN_BIN=str(keygen))
            script = '''set -e
source "$1"
generate_runtime_ssh_host_keys_if_missing
persist_runtime_ssh_host_keys "$2"
printf changed > "$PVE_THIN_CLIENT_SSH_DIR/ssh_host_ed25519_key"
copy_persistent_ssh_keys_to_runtime "$2"
generate_runtime_ssh_host_keys_if_missing
persist_runtime_ssh_host_keys "$2"
'''
            subprocess.run(['bash', '-c', script, 'test', str(HELPER), str(state)],
                           env=env, check=True, timeout=5)
            self.assertEqual((ssh_dir / 'ssh_host_rsa_key').read_text(), 'existing RSA')
            self.assertEqual((ssh_dir / 'ssh_host_ed25519_key').read_text(), 'stable')
            self.assertEqual((state / 'ssh_host_ed25519_key').read_text(), 'stable')
            self.assertEqual((state / 'ssh_host_ed25519_key').stat().st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()
