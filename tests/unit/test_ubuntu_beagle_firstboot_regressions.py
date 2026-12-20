from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FIRSTBOOT_TEMPLATE = ROOT / "beagle-host" / "templates" / "ubuntu-beagle" / "firstboot-provision.sh.tpl"


def test_firstboot_repairs_interrupted_dpkg_between_apt_retries() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "for attempt in $(seq 1 4); do" in script
    assert 'repair_interrupted_dpkg || true\n    if "$@"; then' in script
    assert 'if repair_interrupted_dpkg; then\n        return 0' in script
    assert "audit_output=\"$(dpkg --audit 2>&1 || true)\"" in script
    assert "apt-get install -f -y || true" in script


def test_firstboot_repairs_dpkg_after_each_desktop_install_phase() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "zenity\n  repair_interrupted_dpkg\n  systemctl enable --now qemu-guest-agent.service" in script
    assert "fonts-hack-ttf\n  repair_interrupted_dpkg\n  if [[ -n \"$DESKTOP_PACKAGES\" ]]; then" in script
    assert "apt_retry apt-get install -y --fix-missing --no-install-recommends ${DESKTOP_PACKAGES}\n    repair_interrupted_dpkg" in script
    assert "apt_retry apt-get install -y --fix-missing --no-install-recommends ${SOFTWARE_PACKAGES}\n    repair_interrupted_dpkg" in script
    assert "apt_retry apt-get install -y --no-install-recommends --reinstall \"$TMPDIR_WORK/beagle-stream-server.deb\"\n  repair_interrupted_dpkg" in script


def test_firstboot_installs_guest_agent_before_heavy_desktop_payload() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "apt_retry apt-get install -y --fix-missing --no-install-recommends \\\n    qemu-guest-agent" in script
    assert "systemctl enable --now qemu-guest-agent.service >/dev/null 2>&1 || true" in script
    assert script.index("qemu-guest-agent.service") < script.index("if [[ -n \"$DESKTOP_PACKAGES\" ]]; then")


def test_firstboot_prefers_beaglestream_server_package() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert 'STREAM_RUNTIME_STATUS_FILE="/etc/beagle/stream-runtime.env"' in script
    assert 'write_stream_runtime_status() {' in script
    assert 'BEAGLE_STREAM_SERVER_URL="__BEAGLE_STREAM_SERVER_URL__"' in script
    assert 'BEAGLE_STREAM_SERVER_SHA256="__BEAGLE_STREAM_SERVER_SHA256__"' in script
    assert 'BEAGLE_STREAM_SERVER_SHA256SUMS_URL' in script
    assert 'Checksum entry for' in script
    assert '-o "$TMPDIR_WORK/beagle-stream-server.deb" \\' in script
    assert '"$BEAGLE_STREAM_SERVER_URL"' in script
    assert 'stream_runtime_variant="beagle-stream-server"' in script
    assert 'stream_runtime_variant="beagle-stream-server-fallback"' not in script
    assert 'write_stream_runtime_status "$stream_runtime_variant" "$stream_runtime_package_url"' in script
    assert 'Checksum mismatch for beagle-stream-server package' in script


def test_firstboot_bootstraps_vscode_repository() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "install_visual_studio_code_repo() {" in script
    assert "https://packages.microsoft.com/repos/code stable main" in script
    assert "install_visual_studio_code_repo" in script
    assert "packages.microsoft.gpg" in script
    assert script.index("install_visual_studio_code_repo") < script.index('if [[ -n "$SOFTWARE_PACKAGES" ]]; then')


def test_firstboot_configures_cyberpunk_standard_apps_and_flathub() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "configure_flatpak_flathub() {" in script
    assert "https://flathub.org/repo/flathub.flatpakrepo" in script
    assert "configure_flatpak_flathub" in script
    assert "install_beagle_web_apps" in script
    assert "beagle-launchpad.html" in script
    assert "beagle-launchpad.desktop" in script
    assert "beagle-chatgpt.desktop" in script
    assert "beagle-microsoft-365.desktop" in script
    assert "beagle-google-workspace.desktop" in script
    assert "beagle-whatsapp.desktop" in script
    assert "applications:beagle-launchpad.desktop,applications:google-chrome.desktop,applications:beagle-chatgpt.desktop" in script
    assert "applications:thunderbird.desktop" in script
    assert "applications:libreoffice-writer.desktop" in script
    assert "applications:org.kde.okular.desktop" in script
    assert "applications:org.kde.spectacle.desktop" in script
    assert "applications:org.kde.discover.desktop" in script


def test_firstboot_installs_desktop_profile_refresh_for_guest_updates() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "BEAGLE_DESKTOP_PROFILE_REFRESH_B64" in script
    assert "/usr/local/sbin/beagle-desktop-profile-refresh" in script
    assert 'chmod 0755 /usr/local/sbin/beagle-desktop-profile-refresh' in script


def test_firstboot_detects_beagle_stream_server_exec_path_dynamically() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    # After deb install, the package binary must win over stale local fallback binaries.
    assert 'if [[ -x /usr/bin/beagle-stream-server ]]; then' in script
    assert 'BEAGLE_STREAM_SERVER_EXEC=/usr/bin/beagle-stream-server' in script
    assert 'BEAGLE_STREAM_SERVER_EXEC="$(command -v beagle-stream-server 2>/dev/null || true)"' in script
    assert "beagle-stream-server binary was not installed by stream runtime package" in script
    assert "cat > /usr/local/bin/beagle-stream-server <<'EOF'" not in script
    assert 'exec /usr/local/bin/sunshine "$@"' not in script
    assert "ExecStart=${BEAGLE_STREAM_SERVER_EXEC}" in script
    assert "ExecStart=/usr/local/bin/beagle-stream-server\n" not in script


def test_firstboot_normalizes_usb_microphone_defaults() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert 'BEAGLE_USB_MICROPHONE_VOLUME="${BEAGLE_USB_MICROPHONE_VOLUME:-250%}"' in script
    assert "cat > /usr/local/bin/beagle-normalize-usb-microphones <<'EOF'" in script
    assert 'sources="$(pactl list short sources 2>/dev/null)" || exit 0' in script
    assert '$2 == "beagle_tc_microphone"' in script
    assert 'pactl set-default-source "$bridge_source"' in script
    assert "^alsa_input\\.usb-" in script
    assert 'pactl set-default-source "$source_name"' in script
    assert 'pactl set-source-mute "$source_name" 0' in script
    assert 'pactl set-source-volume "$source_name" "$volume"' in script
    assert 'beagle-usb-microphone-normalize.service' in script
    assert 'beagle-usb-microphone-normalize.timer' in script
    assert 'OnUnitActiveSec=30s' in script
    assert 'install_usb_microphone_normalizer' in script
    assert script.index('install_usb_microphone_normalizer') < script.index('systemctl enable --now beagle-stream-server.service')


def test_firstboot_installs_thinclient_microphone_bridge() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert 'install_thinclient_microphone_bridge()' in script
    assert '/usr/local/bin/beagle-tc-mic-bridge' in script
    assert 'ExecStart=/usr/local/bin/beagle-tc-mic-bridge' in script
    assert 'cat > /usr/local/bin/beagle-tc-mic-bridge' not in script
    assert 'local mic_bridge_port="__MIC_BRIDGE_PORT__"' in script
    assert 'Environment=BEAGLE_TC_MIC_BRIDGE_HOST=__USB_ATTACH_HOST__' in script
    assert 'Environment=BEAGLE_TC_MIC_BRIDGE_PORT=${mic_bridge_port}' in script
    assert 'systemctl enable --now beagle-tc-mic-bridge.service' in script
    assert script.index('install_usb_microphone_normalizer') < script.index('install_thinclient_microphone_bridge')
    assert script.index('install_thinclient_microphone_bridge') < script.index('systemctl enable --now beagle-stream-server.service')


def test_firstboot_writes_beaglestream_config_before_sunshine_compat_copy() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    write_marker = 'cat > "/home/$GUEST_USER/.config/beagle-stream-server/beagle-stream-server.conf" <<EOF'
    copy_marker = 'cp "/home/$GUEST_USER/.config/beagle-stream-server/beagle-stream-server.conf" "/home/$GUEST_USER/.config/beagle-stream-server/sunshine.conf"'
    assert write_marker in script
    assert copy_marker in script
    assert script.index(write_marker) < script.index(copy_marker)


def test_firstboot_disables_display_idle_and_lockers_for_streaming() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "/etc/X11/xorg.conf.d/20-beagle-software-cursor.conf" in script
    assert 'Identifier "Beagle Virtio GPU Software Cursor"' in script
    assert 'Driver "modesetting"' in script
    assert 'Option "SWCursor" "true"' in script
    assert "/etc/X11/Xsession.d/19-beagle-lightdm-session-compat" in script
    assert "if ! type has_option >/dev/null 2>&1; then" in script
    assert ': "${OPTIONFILE:=/etc/X11/Xsession.options}"' in script
    assert "/etc/X11/Xsession.d/90-beagle-disable-display-idle" in script
    assert "xset -dpms >/dev/null 2>&1 || true" in script
    assert "xset s off >/dev/null 2>&1 || true" in script
    assert "xset s noblank >/dev/null 2>&1 || true" in script
    assert '"/home/$GUEST_USER/.local"' in script
    assert '"/home/$GUEST_USER/.local/state"' in script
    assert '"/home/$GUEST_USER/.local/state/wireplumber"' in script
    assert '"/home/$GUEST_USER/.config/autostart/light-locker.desktop"' in script
    assert '"/home/$GUEST_USER/.config/autostart/xfce4-power-manager.desktop"' in script
    assert '"/home/$GUEST_USER/.config/autostart/xfce4-screensaver.desktop"' in script
    assert 'chown -R "$GUEST_USER:$GUEST_USER" "/home/$GUEST_USER/.config" "/home/$GUEST_USER/.local"' in script
    assert '"/home/$GUEST_USER/.xprofile"' in script


def test_firstboot_contains_plasma_profile_and_wallpaper_flow() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert 'DESKTOP_THEME_VARIANT="__DESKTOP_THEME_VARIANT__"' in script
    assert 'DESKTOP_WALLPAPER_FILENAME="__DESKTOP_WALLPAPER_FILENAME__"' in script
    assert '"/var/lib/beagle/seed/${DESKTOP_WALLPAPER_FILENAME}"' in script
    assert '"/var/lib/cloud/seed/nocloud/${DESKTOP_WALLPAPER_FILENAME}"' in script
    assert 'install -m 0644 "$source_path" "$BEAGLE_WALLPAPER_DIR/$DESKTOP_WALLPAPER_FILENAME"' in script
    assert 'configure_plasma_profile() {' in script
    assert r'plasma-apply-lookandfeel -a "\$LOOK_AND_FEEL"' in script
    assert r'plasma-apply-wallpaperimage "\$WALLPAPER_PATH"' in script
    assert 'OnlyShowIn=KDE;' in script


def test_firstboot_uses_stable_x11vnc_runtime_flags() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "cat > /etc/systemd/system/beagle-x11vnc.service <<EOF" in script
    assert "ExecStart=/usr/bin/x11vnc -display :0 -rfbport 5901" in script
    assert "-noxfixes -noxrecord -nosel -cursor arrow" in script


def test_user_data_template_embeds_wallpaper_asset_via_write_files() -> None:
    template = (ROOT / "beagle-host" / "templates" / "ubuntu-beagle" / "user-data.tpl").read_text(encoding="utf-8")

    assert "__DESKTOP_WALLPAPER_WRITE_FILE__" in template
    assert "write_files:" in template


def test_stream_readiness_survives_slow_service_and_closed_ports(tmp_path) -> None:
    import subprocess

    template = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")
    start = template.index("wait_for_beagle_stream_server_ready() {")
    check = template[start:template.index("\n}", start) + 2]
    script = r"""
set -euo pipefail
BEAGLE_STREAM_SERVER_PORT=50100
probes=0
systemctl() { probes=$((probes + 1)); (( probes > 2 )); }
sleep() { :; }
repair() { echo "repair $probes" >> events; }
ss() {
  if (( probes > 30 )) && [[ "$*" == *":50101 "* ]]; then
    echo LISTEN
  fi
}
""" + check.replace("/usr/local/bin/beagle-stream-server-healthcheck", "repair")
    script += '\nwait_for_beagle_stream_server_ready\necho "ready $probes" >> events\n'
    subprocess.run(["bash", "-c", script], cwd=tmp_path, check=True, timeout=8)
    assert (tmp_path / "events").read_text().splitlines() == ["repair 30", "ready 31"]


def test_callback_outage_retries_without_a_second_reboot(tmp_path) -> None:
    import subprocess

    template = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")
    finalization = template[template.index('if [[ ! -f "$CALLBACK_DONE_FILE" ]]'):]
    script = """
set -eu
DONE_FILE=ubuntu-firstboot.done
CALLBACK_DONE_FILE=ubuntu-firstboot-callback.done
post_completion_callback() { [[ -f manager_available ]]; }
systemctl() { [[ "$1" == reboot ]] && echo reboot >> operations; }
reboot() { echo reboot >> operations; }
""" + finalization

    def run():
        return subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, timeout=5)

    (tmp_path / "ubuntu-firstboot.done").touch()
    acknowledged = tmp_path / "ubuntu-firstboot-callback.done"
    assert run().returncode == 0
    assert not acknowledged.exists()
    assert run().returncode != 0
    assert not acknowledged.exists()
    (tmp_path / "manager_available").touch()
    assert run().returncode == 0
    assert acknowledged.is_file()
    assert run().returncode == 0
    assert (tmp_path / "operations").read_text().splitlines() == ["reboot"]

    # A rejected reboot must never leave the service permanently disabled.
    acknowledged.unlink()
    marker = tmp_path / "ubuntu-firstboot.done.reboot"
    marker.unlink()
    failed = script.replace("echo reboot >> operations", "return 1")
    assert subprocess.run(["bash", "-c", failed], cwd=tmp_path, timeout=5).returncode != 0
    assert not acknowledged.exists() and not marker.exists()
    assert run().returncode == 0
    assert acknowledged.is_file() and marker.is_file()


def test_progress_is_optional_and_failure_never_reports_command_arguments(tmp_path) -> None:
    import json
    import subprocess

    template = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")
    functions = template[template.index("callback_tls_args() {"):template.index("trap 'firstboot_exit")]
    script = r"""
set -eu
CALLBACK_URL=https://manager.invalid/complete
FAILED_CALLBACK_URL=https://manager.invalid/failed
CALLBACK_PINNED_PUBKEY=test-pin
DONE_FILE=ubuntu-firstboot.done
cleanup_tmpdir() { :; }
curl() {
  printf '%s\n' "$@" >> arguments
  while [[ $# -gt 0 ]]; do
    if [[ "$1" == --data-binary ]]; then cp "${2#@}" failure.json; fi
    shift
  done
  return 22
}
""" + functions + """
trap 'firstboot_exit $? "$LINENO"' EXIT
report_progress desktop
echo reached > progress
echo "private-information" >/dev/null
exit 43
"""
    result = subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, timeout=5)
    assert result.returncode == 43
    assert (tmp_path / "progress").read_text().strip() == "reached"
    arguments = (tmp_path / "arguments").read_text().splitlines()
    assert "https://manager.invalid/progress" in arguments
    assert "https://manager.invalid/failed" in arguments
    assert arguments.count("test-pin") == 2
    assert '{"stage":"desktop"}' in arguments
    error = json.loads((tmp_path / "failure.json").read_text())["error"]
    assert "exit=43" in error and "stage=desktop" in error
    assert "command" not in error and "private-information" not in error
