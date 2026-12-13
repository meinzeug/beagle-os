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


@pytest.mark.parametrize("scenario", [
    "native", "wrapper", "download", "disconnected", "missing", "no_default", "invalid", "no_connections",
])
def test_firstboot_requires_only_the_selected_app_snap_runtimes(tmp_path, scenario):
    template = (TEMPLATES / "firstboot-provision.sh.tpl").read_text()
    function = template[template.index("ensure_desktop_snap_content() {"):template.index("configure_system_locale() {")]
    assert template.index('ensure_desktop_snap_content "$desktop_snap"') < template.index("\n  configure_flatpak_flathub\n")
    assert "python3-yaml" in template
    wrapper = tmp_path / "thunderbird"
    wrapper.write_text("#!/bin/sh\n" + ("exit 0\n" if scenario == "native" else "exec /snap/bin/thunderbird\n"))
    wrapper.chmod(0o755)
    root = tmp_path / "snap"
    meta = root / "thunderbird/current/meta/snap.yaml"
    plugs = {
        "gpu-2404": {"interface": "content", "default-provider": "mesa-2404:gpu-2404"},
        "gtk": {"interface": "content", "default-provider": "gtk-common-themes"},
        "icon": {"interface": "content", "default-provider": "gtk-common-themes"},
        "optional": {"interface": "content"},
        "network": None,
    }
    if scenario == "no_default":
        plugs = {"optional": plugs["optional"]}
    elif scenario == "invalid":
        plugs["bad"] = {"interface": "content", "default-provider": "-x"}
    source = tmp_path / "app.yml"
    source.write_text(yaml.safe_dump({"plugs": plugs}))
    if scenario not in {"native", "wrapper"}:
        meta.parent.mkdir(parents=True)
        meta.write_bytes(source.read_bytes())
    # No real Snap commands, sleeps or DNS changes on the test machine.
    script = r"""
set -eu -o pipefail
sleep() { :; }
ensure_dns_resolution() { :; }
snap() {
  echo "$*" >>"$WORK/calls"
  case "$1" in
    install)
      if [[ "$SCENARIO" == "download" && "$2" == "mesa-2404" && ! -e "$WORK/failed" ]]; then
        touch "$WORK/failed"
        return 2
      fi
      mkdir -p "$WORK/snap/$2/current/meta"
      cp "$WORK/app.yml" "$WORK/snap/$2/current/meta/snap.yaml";;
    connections)
      [[ "$SCENARIO" != "no_connections" ]] || return 2
      echo 'content[gtk] thunderbird:gtk gtk-common-themes:gtk -'
      echo 'content[icon] thunderbird:icon gtk-common-themes:icon -'
      echo 'content[optional] thunderbird:optional - -'
      echo 'content[gpu-2404] other:gpu-2404 mesa-2404:gpu-2404 -'
      if [[ "$SCENARIO" == "disconnected" ]]; then
        echo 'content[gpu-2404] thunderbird:gpu-2404 - -'
      elif [[ "$SCENARIO" != "missing" ]]; then
        echo 'content[gpu-2404] thunderbird:gpu-2404 mesa-2404:gpu-2404 -'
      fi;;
    *) return 3;;
  esac
}
""" + function + '\nensure_desktop_snap_content thunderbird "$WORK/snap" "$WORK"\n'
    result = subprocess.run(["bash", "-c", script], env=dict(os.environ, WORK=str(tmp_path), SCENARIO=scenario),
                            capture_output=True, timeout=8, text=True)
    calls = (tmp_path / "calls").read_text().splitlines() if (tmp_path / "calls").exists() else []
    if scenario in {"disconnected", "missing", "no_connections"}:
        assert result.returncode == 1
        assert calls.count("connections thunderbird") == 4
        assert "Unable to provision" in result.stderr
    elif scenario == "invalid":
        assert result.returncode != 0 and not calls
        assert "Invalid snap" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        if scenario in {"native", "no_default"}:
            assert not calls
        else:
            assert calls.count("install thunderbird") == int(scenario == "wrapper")
            assert calls.count("install mesa-2404") == (2 if scenario == "download" else 1)
            assert calls.count("install gtk-common-themes") == 1
            assert calls[-1] == "connections thunderbird"


@pytest.mark.parametrize("scenario", ["no_session", "bridge", "physical", "monitor_only"])
def test_microphone_timer_survives_login_and_prefers_the_remote_source(tmp_path, scenario):
    template = (TEMPLATES / "firstboot-provision.sh.tpl").read_text()
    direct = (TEMPLATES.parents[2] / "scripts/configure-beagle-stream-server-guest.sh").read_text()
    script = template.split("beagle-normalize-usb-microphones <<'EOF'\n", 1)[1].split("\nEOF\n", 1)[0]
    repair = direct.split("beagle-normalize-usb-microphones <<'MICNORM'\n", 1)[1].split("\nMICNORM\n", 1)[0]
    assert repair.replace(r"\$", "$") == script
    pactl = tmp_path / "pactl"
    pactl.write_text("""#!/bin/sh
echo "$*" >> "$CALLS"
if test "$1" = list; then
  test "$SCENARIO" != no_session || exit 1
  echo '1 alsa_input.usb-bad.monitor'
  if test "$SCENARIO" != monitor_only; then echo '2 alsa_input.usb-good'; fi
  if test "$SCENARIO" = bridge; then echo '3 beagle_tc_microphone'; fi
fi
""")
    pactl.chmod(0o755)
    calls = tmp_path / "calls"
    env = dict(PATH=f"{tmp_path}:/bin:/usr/bin", CALLS=str(calls), SCENARIO=scenario)
    subprocess.run(["bash", "-c", script], env=env, check=True, timeout=4)
    expected = ["list short sources"]
    if scenario in {"bridge", "physical"}:
        name, volume = ("beagle_tc_microphone", "100%") if scenario == "bridge" else ("alsa_input.usb-good", "250%")
        expected += [f"set-default-source {name}", f"set-source-mute {name} 0", f"set-source-volume {name} {volume}"]
    assert calls.read_text().splitlines() == expected
