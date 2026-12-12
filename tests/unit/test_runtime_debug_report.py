from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


DEBUG = Path(__file__).resolve().parents[2] / "thin-client-assistant/runtime/runtime_debug_report.sh"


def test_debug_export_sanitizes_settings_and_manifest_in_one_pass(tmp_path: Path):
    cfg = tmp_path / "source config"
    cfg.mkdir()
    (cfg / "thinclient.conf").write_text(
        "PVE_THIN_CLIENT_MODE=runtime\n"
        "export PASSWORD='secret-one'\n"
        "PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN=secret-two\n"
        "URL=https://example.invalid/?access=secret-three\n"
        "# secret-comment\n"
        "TRICK=$(touch sentinel)\n"
    )
    (cfg / "local-auth.env").write_text("LOGIN=secret-four\n")
    (cfg / "credentials.env").write_text("LOGIN=secret-five\n")
    (cfg / "install-manifest.json").write_text(json.dumps({
        "project_version": "8.3.21", "installed_slot": "A", "vmlinuz_sha256": "c" * 64,
        "payload_source_url": "https://example.invalid/?access=secret-six",
        "nested": {"secret": "secret-seven"},
    }))
    (cfg / "broken.json").write_text('{"value":"secret-eight"')
    (cfg / "link.env").symlink_to(cfg / "credentials.env")
    debug = tmp_path / "debug"
    previous = debug / "config-redacted"
    previous.mkdir(parents=True)
    (previous / "old.env").write_text("STALE=secret-nine\n")
    live = tmp_path / "live"
    live.mkdir()
    command = r'''
set -euo pipefail
source "$1"
CONFIG_DIR="$2"
PVE_THIN_CLIENT_DEBUG_DIR="$3"
LIVE_DIR="$4"
find_live_state_dir() { echo "$LIVE_DIR"; }
runtime_debug_collect_command() { :; }
runtime_debug_collect_systemd_unit() { :; }
python3() { echo call >> "$PWD/calls"; command python3 "$@"; }
write_runtime_debug_report prepare-ready
'''
    subprocess.run(["bash", "-c", command, "_", str(DEBUG), str(cfg), str(debug), str(live)],
                   check=True, cwd=tmp_path, env={**os.environ, "LC_ALL": "C"}, timeout=10)
    assert (tmp_path / "calls").read_text().splitlines() == ["call"]
    assert not (tmp_path / "sentinel").exists()
    exported = live / "debug/config-redacted"
    assert {p.name for p in exported.iterdir()} == {
        "thinclient.conf", "local-auth.env", "credentials.env", "install-manifest.json", "broken.json",
    }
    assert json.loads((exported / "install-manifest.json").read_text()) == {
        "project_version": "8.3.21", "installed_slot": "A", "vmlinuz_sha256": "c" * 64,
    }
    assert json.loads((exported / "broken.json").read_text()) == {}
    settings = (exported / "thinclient.conf").read_text()
    assert "PVE_THIN_CLIENT_MODE=runtime" in settings and "PASSWORD=<redacted>" in settings
    for exported_file in exported.iterdir():
        assert "secret-" not in exported_file.read_text()
        assert exported_file.stat().st_mode & 0o777 == 0o600
