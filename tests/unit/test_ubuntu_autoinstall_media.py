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


@pytest.mark.parametrize("empty_indexes", [True, False])
def test_firstboot_refreshes_only_suites_with_incomplete_installer_indexes(tmp_path, empty_indexes):
    template = (TEMPLATES / "firstboot-provision.sh.tpl").read_text()
    start = template.index("remove_incomplete_apt_indexes() {")
    function = template[start:template.index("callback_tls_args() {", start)]
    assert template.index("\n  remove_incomplete_apt_indexes\n") < template.index("apt_retry apt-get update --error-on=any")
    script = function.replace("/var/lib/apt/lists", str(tmp_path)) + "\nremove_incomplete_apt_indexes"

    prefix = "archive.ubuntu.com_ubuntu_dists_noble"
    empty = [tmp_path / (prefix + suffix) for suffix in (
        "_InRelease", "_main_binary-amd64_Packages", "_main_i18n_Translation-en",
        "_universe_dep11_Components-amd64.yml.gz",
    )]
    for path in empty if empty_indexes else []:
        path.touch()
        os.utime(path, (1714057881, 1714057881))
    for name in ("lock", "unrelated"):
        (tmp_path / name).touch()
    lock_inode = (tmp_path / "lock").stat().st_ino
    valid = tmp_path / (prefix + "-security_InRelease")
    valid.write_bytes(b"signed index")
    partial = tmp_path / "partial"
    partial.mkdir()
    (partial / empty[0].name).touch()
    truncated = tmp_path / (prefix + "_universe_binary-amd64_Packages")
    truncated.write_bytes(b"partial index")
    (partial / truncated.name).symlink_to(truncated)
    link = tmp_path / (prefix + "-security_link")
    link.symlink_to(tmp_path / "unrelated")

    for _ in range(2):
        subprocess.run(["bash", "-ec", script], check=True, timeout=5)
        assert not any(path.exists() for path in empty)
        assert valid.read_bytes() == b"signed index"
        assert (tmp_path / "lock").stat().st_ino == lock_inode
        assert not (partial / empty[0].name).exists()
        assert not truncated.exists()
        assert not (partial / truncated.name).is_symlink()
        assert link.is_symlink() and link.exists()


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
