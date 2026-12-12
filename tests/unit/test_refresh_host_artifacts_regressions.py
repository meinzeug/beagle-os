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
