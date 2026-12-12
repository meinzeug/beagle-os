from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "refresh-host-artifacts.sh"


def test_refresh_host_artifacts_seeds_download_status_placeholder_when_missing() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert 'DOWNLOAD_STATUS_FILE="$ROOT_DIR/dist/beagle-downloads-status.json"' in script
    assert "write_download_status_placeholder()" in script
    assert '"status": "refreshing"' in script
    assert 'write_download_status_placeholder' in script.split('update_refresh_step "prepare-host-downloads" 20', 1)[1]


def test_refresh_host_artifacts_skips_duplicate_prepare_runs_when_lock_is_busy() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert 'BEAGLE_ARTIFACT_LOCK_SKIP_IF_BUSY=1 \\' in script
    assert '"$ROOT_DIR/scripts/prepare-host-downloads.sh"' in script


def test_public_status_readable_during_first_refresh_with_private_service_umask(tmp_path) -> None:
    import stat
    import subprocess

    definitions = SCRIPT.read_text().split("\ntrap 'capture_refresh_error", 1)[0]
    dist = tmp_path / "dist"
    command = definitions + '''
umask 077
ROOT_DIR=$1
DOWNLOAD_STATUS_FILE=$1/dist/beagle-downloads-status.json
PVE_DCV_DOWNLOADS_BASE_URL=https://test.invalid/downloads
PVE_DCV_PROXY_SERVER_NAME=test.invalid
PVE_DCV_PROXY_LISTEN_PORT=443
PVE_DCV_DOWNLOADS_PATH=/downloads
CURRENT_MESSAGE=refresh
REFRESH_STATUS_GROUP=beagle-nonexistent-test-group
write_download_status_placeholder
'''
    (tmp_path / "VERSION").write_text("1.0")
    subprocess.run(["bash", "-ec", command, "_", str(tmp_path)], check=True)
    status = dist / "beagle-downloads-status.json"
    assert stat.S_IMODE(dist.stat().st_mode) == 0o755
    assert stat.S_IMODE(status.stat().st_mode) == 0o644
    status.write_text('{"status":"ready"}')
    dist.chmod(0o700)
    subprocess.run(["bash", "-ec", command, "_", str(tmp_path)], check=True)
    assert stat.S_IMODE(dist.stat().st_mode) == 0o755
    assert status.read_text() == '{"status":"ready"}'


def test_heartbeat_keeps_source_identity_after_checkout_changes(tmp_path) -> None:
    import json
    import os
    import subprocess

    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    status = tmp_path / 'status'
    (tmp_path / 'VERSION').write_text('8.3.20\n')
    (tmp_path / '.beagle-installed-commit').write_text('a' * 40 + '\n')
    body = SCRIPT.read_text().split("\ntrap 'capture_refresh_error", 1)[0]
    probe = scripts / 'refresh.sh'
    probe.write_text(body + '''
update_refresh_step preflight 5 first
printf '8.3.21\\n' > "$ROOT_DIR/VERSION"
printf '%040d\\n' 0 > "$COMMIT_FILE"
update_refresh_step finalize 95 last
write_status_payload ok
''')
    env = {**os.environ, 'PVE_DCV_STATUS_DIR': str(status), 'BEAGLE_CONTROL_USER': 'beagle-test-nogroup'}
    subprocess.run(['bash', str(probe)], check=True, env=env)
    history = json.loads((status / 'artifact-build-history.json').read_text())
    assert [row['status'] for row in history] == ['running', 'running', 'ok']
    latest = json.loads((status / 'refresh.status.json').read_text())
    assert {(row['version'], row['build_commit']) for row in [*history, latest]} == {('8.3.20', 'a' * 40)}
