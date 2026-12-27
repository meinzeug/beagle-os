import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


def test_source_archive_revision_precedes_previous_install(tmp_path):
    source = (ROOT / "scripts/install-beagle-host.sh").read_text()
    function = source.split("source_repo_commit() {", 1)[1].split("\n}\n", 1)[0]
    archive = tmp_path / "archive"
    installed = tmp_path / "installed"
    archive.mkdir()
    installed.mkdir()
    revision = "a" * 40
    (archive / ".beagle-source-commit").write_text(revision + "\n")
    (installed / ".beagle-installed-commit").write_text("b" * 40 + "\n")
    result = subprocess.run(
        ["bash", "-c", "source_repo_commit() {" + function + "\n}\nsource_repo_commit"],
        env={**os.environ, "ROOT_DIR": str(archive), "INSTALL_DIR": str(installed)},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == revision


@pytest.mark.parametrize("proxy_status", [0, 42])
def test_postinstall_starts_enabled_maintenance_only_after_proxy(tmp_path, proxy_status):
    scripts = tmp_path / "scripts"
    (scripts / "lib").mkdir(parents=True)
    (tmp_path / "VERSION").write_text("8.3.20\n")
    for name in ("install-beagle-host-postinstall.sh", "lib/trace-guard.sh"):
        shutil.copyfile(ROOT / "scripts" / name, scripts / name)
    events = tmp_path / "events"
    stubs = {
        "install-beagle-host-services.sh":
            'echo "services:${BEAGLE_DEFER_MAINTENANCE_TIMERS:-0}" >> "$EVENTS"',
        "install-beagle-proxy.sh":
            f'echo proxy >> "$EVENTS"; exit {proxy_status}',
        "systemctl": '''
            if [ "$1" = is-enabled ]; then
                [ "$3" != beagle-artifacts-watchdog.timer ]
            else
                echo "$*" >> "$EVENTS"
            fi
        ''',
    }
    for name, body in stubs.items():
        path = scripts / name
        path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
        path.chmod(0o755)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("BEAGLE_", "PVE_"))}
    env.update(INSTALL_DIR=str(tmp_path), PVE_DCV_CONFIG_DIR=str(tmp_path / "config"),
               EVENTS=str(events), PATH=f"{scripts}:{env['PATH']}")
    result = subprocess.run(["bash", str(scripts / "install-beagle-host-postinstall.sh")],
                            env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == proxy_status, result.stderr
    expected = ["services:1", "proxy"]
    if proxy_status == 0:
        expected += [f"start beagle-{name}.timer" for name in
                     ("artifacts-refresh", "repo-auto-update", "system-updates")]
    assert events.read_text().splitlines() == expected


@pytest.mark.parametrize("deferred", ["0", "1"])
def test_service_startup_publishes_revision_before_updates(deferred):
    source = (ROOT / "scripts/install-beagle-host-services.sh").read_text()
    start = source.index('write_installed_commit_stamp\nstart_units=')
    end = source.index('\nif [[ -x "$INSTALL_DIR/scripts/apply-beagle-firewall.sh"', start)
    setup = '''
        set -eu
        write_installed_commit_stamp() { echo revision; }
        has_ui_reapply_units() { return 1; }
        systemctl() { printf '%s\n' "$@"; }
        TIMER_NAME=artifacts
        WATCHDOG_TIMER_NAME=watchdog
        REPO_AUTO_UPDATE_TIMER_NAME=repo-updates
        SYSTEM_UPDATES_TIMER_NAME=system-updates
        BEAGLE_CONTROL_SERVICE=control
        BEAGLE_CLUSTER_AUTO_JOIN_SERVICE=cluster
        BEAGLE_WIREGUARD_RECONCILE_PATH=wireguard
        artifact_watchdog_enabled=1
        repo_auto_update_enabled=1
    '''
    result = subprocess.run(["bash", "-c", setup + source[start:end]],
                            env={**os.environ, "BEAGLE_DEFER_MAINTENANCE_TIMERS": deferred,
                                 "BEAGLE_PUBLIC_STREAMS_ENABLED": "0"},
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    expected = ["revision", "start", "control", "cluster", "wireguard"]
    if deferred == "0":
        expected += ["artifacts", "watchdog", "repo-updates", "system-updates"]
    assert result.stdout.splitlines() == expected
