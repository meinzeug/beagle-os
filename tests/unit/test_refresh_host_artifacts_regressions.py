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


def test_dashboard_takes_only_the_refresh_snapshot_and_never_rescans_all_commands(tmp_path, monkeypatch):
    import json

    monkeypatch.syspath_prepend(str(ROOT / "beagle-host" / "services"))
    import server_settings

    def unexpected_scan(*args, **kwargs):
        raise AssertionError("The dashboard must not collect unrelated command lines")

    service = server_settings.ServerSettingsService(data_dir=tmp_path)
    monkeypatch.setattr(server_settings.subprocess, "run", unexpected_scan)
    snapshot = {
        "status": "running", "progress": 76, "message": "ISO wird geschrieben",
        "build_activity": {
            "label": "ISO wird geschrieben", "detail": "Bereits geprüft", "hint": "Wird aktualisiert",
            "active_processes": [
                {"pid": "18", "ppid": "17", "elapsed_seconds": 55, "cpu_percent": "0.5",
                 "mem_percent": "0.2", "command": "xorriso", "argv": "private-data"},
                "legacy apt-get -o private-data", {"pid": "23", "command": "bash -c private-data"},
            ],
        },
    }
    active = service._artifact_build_activity(refresh_status=snapshot, running_refresh=True)
    assert active["label"] == "ISO wird geschrieben" and active["progress"] == 76
    assert [row["command"] for row in active["active_processes"]] == ["xorriso"]
    assert "private-data" not in json.dumps(active)
    assert not service._artifact_build_activity(refresh_status=snapshot, running_refresh=False)["active_processes"]


def test_build_monitor_classifies_only_descendants_and_keeps_command_arguments_private(tmp_path):
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location("activity", ROOT / "scripts/lib/artifact_activity.py")
    monitor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(monitor)
    tasks = {
        11: (10, ["bash", "/opt/beagle/scripts/prepare-host-downloads.sh"]),
        12: (11, ["bash", "/opt/beagle/scripts/build-thin-client-installer.sh",
                  "--iso-from-live", "/private-data", "/somewhere/output.iso"]),
        13: (12, ["cp", "private-data", "stage"]),
        14: (11, ["sh", "-c", "echo mksquashfs private-data"]),
        16: (1, ["mksquashfs", "/unrelated-job", "out"]),
        17: (1, ["apt-get", "install", "other"]),
    }
    lines = []
    for pid, (parent, argv) in reversed(list(tasks.items())):
        dest = tmp_path / str(pid)
        dest.mkdir()
        (dest / "cmdline").write_bytes(b"\0".join(part.encode() for part in argv) + b"\0")
        lines.append(f"{pid} {parent} 9 2.0 0.1")
    lines.extend(["20 11 1 1 1", "invalid line"])
    result = monitor.activity(10, lines, proc=tmp_path)
    assert result["step"] == "thin-client-iso" and result["progress"] >= 76
    assert {p["pid"] for p in result["active_processes"]}.issubset({"11", "12", "13"})
    assert result["active_processes"]
    assert "private-data" not in json.dumps(result)
    (tmp_path / "12/cmdline").write_bytes(b"/usr/bin/mksquashfs\0/private-data\0")
    assert monitor.activity(10, lines, proc=tmp_path)["step"] == "thin-client-squashfs"
    (tmp_path / "12/cmdline").write_bytes(b"/usr/bin/sha256sum\0/private-data\0")
    assert monitor.activity(10, lines, proc=tmp_path)["step"] == "checksums"
    assert monitor.activity(77, lines, proc=tmp_path)["active_processes"] == []


def test_same_build_never_reports_lower_progress_between_worker_processes(tmp_path):
    import json
    import os
    import subprocess

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    status = tmp_path / "status"
    (tmp_path / "VERSION").write_text("8.3.20\n")
    (tmp_path / ".beagle-installed-commit").write_text("a" * 40 + "\n")
    body = SCRIPT.read_text().split("\ntrap 'capture_refresh_error", 1)[0]
    probe = scripts / "refresh.sh"
    probe.write_text(body + """
update_refresh_step prepare-host-downloads 20 preparing
CURRENT_ACTIVITY='{"step":"thin-client-iso","progress":76,"label":"Generating ISO","active_processes":[]}'
write_status_payload running
CURRENT_ACTIVITY='{"step":"package","progress":28,"label":"Packaging","active_processes":[]}'
write_status_payload running
CURRENT_ACTIVITY='{"active_processes":[]}'
write_status_payload running
""")
    env = {**os.environ, "PVE_DCV_STATUS_DIR": str(status), "BEAGLE_CONTROL_USER": "beagle-test-nogroup"}
    subprocess.run(["bash", str(probe)], check=True, env=env)
    history = json.loads((status / "artifact-build-history.json").read_text())
    assert [(row["step"], row["progress"]) for row in history] == [
        ("prepare-host-downloads", 20), ("thin-client-iso", 76), ("package", 76),
    ]
    latest = json.loads((status / "refresh.status.json").read_text())
    assert latest["message"] == "Packaging" and latest["build_activity"]["label"] == "Packaging"
    assert latest["progress"] == latest["build_activity"]["progress"] == 76
