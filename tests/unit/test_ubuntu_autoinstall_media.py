"""Install from the local Ubuntu base image before asking APT for desktop packages."""
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

TEMPLATES = Path(__file__).resolve().parents[2] / "beagle-host/templates/ubuntu-beagle"
USER_DATA = (TEMPLATES / "user-data.tpl").read_text()


def test_base_install_uses_offline_fallback_and_keeps_dhcp_for_callbacks():
    apt = USER_DATA[USER_DATA.index("  apt:"):USER_DATA.index("  locale:")]
    assert yaml.safe_load(apt)["apt"] == {
        "geoip": False, "mirror-selection": {"primary": []}, "fallback": "offline-install",
    }
    assert "dhcp4: true" in USER_DATA
    assert "linux-generic linux-tools-generic" in (TEMPLATES / "firstboot-provision.sh.tpl").read_text()


@pytest.mark.parametrize("checksum", [True, False])
def test_failure_callback_reports_only_a_bounded_reason_and_preserves_pin(tmp_path, checksum):
    section = USER_DATA[USER_DATA.index("  error-commands:"):USER_DATA.index("  late-commands:")]
    script, = yaml.safe_load(section)["error-commands"]
    log = tmp_path / "curtin.log"
    log.write_text("private seed and log data\n" + ("E: Hash Sum mismatch" if checksum else "failed"))
    curl = tmp_path / "curl"
    curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OBSERVED"\n')
    curl.chmod(0o700)
    script = (
        script.replace("__CALLBACK_URL__", "https://manager.invalid/abc/complete")
        .replace("__PREPARE_FIRSTBOOT_PINNED__", "1")
        .replace("__PREPARE_FIRSTBOOT_CURL_ARGS__", '-k --pinnedpubkey "sha256//pin"')
        .replace("/var/log/installer/curtin-install.log", str(log))
    )
    observed = tmp_path / "args"
    env = dict(os.environ, PATH=f"{tmp_path}:/bin:/usr/bin", OBSERVED=str(observed))
    subprocess.run(["sh", "-ec", script], env=env, check=True, timeout=5)
    args = observed.read_text().splitlines()
    assert args[-1] == "https://manager.invalid/abc/failed"
    assert args[args.index("--pinnedpubkey") + 1] == "sha256//pin"
    payload = json.loads(args[args.index("--data") + 1])
    assert payload["phase"] == "autoinstall"
    assert payload["error"] == ("apt_checksum_mismatch" if checksum else "ubuntu_autoinstall_failed")
    assert "private seed" not in observed.read_text()


def test_firstboot_propagates_apt_download_error_after_a_clean_dpkg_audit():
    template = (TEMPLATES / "firstboot-provision.sh.tpl").read_text()
    function = template[template.index("apt_retry() {"):template.index("repair_interrupted_dpkg() {")]
    script = """
set -eu
repair_interrupted_dpkg() { return 0; }
sleep() { :; }
ensure_dns_resolution() { :; }
download() { echo attempt; return 100; }
""" + function + "\napt_retry download"
    proc = subprocess.run(["bash", "-c", script], check=False, capture_output=True, text=True, timeout=4)
    assert proc.stdout.splitlines() == ["attempt"] * 4
    assert proc.returncode == 100
