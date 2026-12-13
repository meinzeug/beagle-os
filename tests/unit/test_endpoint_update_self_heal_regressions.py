from __future__ import annotations

import importlib.machinery
import importlib.util
import sys

import pytest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SERVICES = ROOT / "beagle-host" / "services"
if str(SERVICES) not in sys.path:
    sys.path.insert(0, str(SERVICES))

from update_feed import UpdateFeedService
from vm_http_surface import VmHttpSurfaceService


UPDATE_CLIENT = ROOT / "beagle-os" / "overlay" / "usr" / "local" / "sbin" / "beagle-update-client"
GUEST_UPDATER = ROOT / "beagle-host" / "bin" / "beagle-guest-updater"
UBUNTU_FIRSTBOOT = ROOT / "beagle-host" / "templates" / "ubuntu-beagle" / "firstboot-provision.sh.tpl"
HEALTHCHECK = ROOT / "beagle-os" / "overlay" / "usr" / "local" / "sbin" / "beagle-healthcheck"
EGRESS_APPLY = ROOT / "beagle-os" / "overlay" / "usr" / "local" / "sbin" / "beagle-egress-apply"
ENDPOINT_DISPATCH = ROOT / "beagle-os" / "overlay" / "usr" / "local" / "sbin" / "beagle-endpoint-dispatch"
PREPARE_RUNTIME = ROOT / "thin-client-assistant" / "runtime" / "prepare-runtime.sh"
SYSTEMD_UNITS = [
    ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-update-scan.service",
    ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-update-boot-scan.service",
    ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-endpoint-report.service",
    ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-endpoint-dispatch.service",
    ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-healthcheck.service",
]
MAIN_JS = ROOT / "website" / "main.js"


def test_update_client_persists_state_and_cache_on_live_medium() -> None:
    script = UPDATE_CLIENT.read_text(encoding="utf-8")

    assert "ensure_persistent_update_paths()" in script
    assert 'persistent_state = state_dir / "update"' in script
    assert 'persistent_cache = state_dir / "update-cache"' in script
    assert "replace_with_symlink(STATE_ROOT, persistent_state)" in script
    assert "replace_with_symlink(CACHE_ROOT, persistent_cache)" in script


def test_update_client_prevents_parallel_update_commands_and_stalled_downloads() -> None:
    script = UPDATE_CLIENT.read_text(encoding="utf-8")

    assert "LOCK_FILE = Path(\"/run/beagle-os/update-client.lock\")" in script
    assert "def acquire_command_lock(command: str)" in script
    assert "another update command is running" in script
    assert "class UpdateDeferred(RuntimeError):" in script
    assert "PAYLOAD_DOWNLOAD_MAX_TIME_SECONDS" in script
    assert "--speed-limit" in script
    assert "--speed-time" in script
    assert "payload download timed out or stalled" in script


def test_update_client_preserves_live_usb_kernel_flags_when_rewriting_grub() -> None:
    script = UPDATE_CLIENT.read_text(encoding="utf-8")

    assert "preserved_runtime_kernel_args()" in script
    assert "pve_thin_client.network_tui=1" in script
    assert "pve_thin_client.live_usb=" in script
    assert "pve_thin_client.update_persistence=" in script
    assert "pve_thin_client.mode=runtime{extra_args}" in script


def _load_update_client_module():
    loader = importlib.machinery.SourceFileLoader("beagle_update_client_test", str(UPDATE_CLIENT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.mark.parametrize("slot", ["a", "b"])
@pytest.mark.parametrize("live_usb", [False, True])
def test_updater_generates_bootable_grub_entries_for_both_firmware_paths(tmp_path, monkeypatch, slot, live_usb):
    import shutil
    import subprocess

    module = _load_update_client_module()
    get_text = module.Path.read_text
    # The previous updater removed the boot flags. Regenerate from this degraded state.
    cmdline = "boot=live live-media-path=/live/a pve_thin_client.mode=runtime"
    if live_usb:
        cmdline += " pve_thin_client.network_tui=1 pve_thin_client.update_persistence=1"
    monkeypatch.setattr(module.Path, "read_text", lambda p, **kw: cmdline if str(p) == "/proc/cmdline" else get_text(p, **kw))
    monkeypatch.setattr(module, "root_uuid_for_medium", lambda medium: "DEAD-BEEF")
    menu = tmp_path / "boot/grub/grub.cfg"
    module.write_grub_cfg(tmp_path, "qa-host", slot)
    text = menu.read_text()
    kernels = [line.split() for line in text.splitlines() if line.strip().startswith("linux ")]
    initrds = [line.split()[1] for line in text.splitlines() if line.strip().startswith("initrd ")]
    assert len(kernels) == len(initrds) == (6 if live_usb else 7)
    for kernel, initrd, target in zip(kernels, initrds, [slot] * (len(kernels) - 2) + ["a", "b"]):
        assert kernel[1] == f"/live/{target}/vmlinuz"
        assert initrd == f"/live/{target}/initrd.img"
        assert f"live-media-path=/live/{target}" in kernel
        assert "live-media=/dev/disk/by-uuid/DEAD-BEEF" in kernel
        assert [x for x in kernel if x.startswith("ip=")] == ["ip=none"]
        assert {"systemd.ssh_auto=no", "usbcore.autosuspend=-1", "pve_thin_client.mode=runtime"} <= set(kernel)
        assert ("pve_thin_client.network_tui=1" in kernel) == live_usb
    assert sum("toram" in kernel for kernel in kernels) == 1
    assert "toram" not in kernels[0]
    if live_usb:
        assert not any(word in text for word in ("insmod ", "search ", "gfxterm"))
        assert {"rootwait", "usb-storage.delay_use=5", "pve_thin_client.update_persistence=1"} <= set(kernels[0])
    else:
        assert text.count("search --no-floppy --fs-uuid --set=root DEAD-BEEF") == len(kernels)
        assert "pve_thin_client.client_mode=desktop" in kernels[0]
        assert "pve_thin_client.client_mode=gaming" in kernels[1]
    if shutil.which("grub-script-check"):
        subprocess.run(["grub-script-check", str(menu)], check=True)
    before = menu.stat().st_ino
    module.write_grub_cfg(tmp_path, "qa-host", slot)
    assert menu.stat().st_ino == before


@pytest.mark.parametrize("gateway", ["", "10.44.0.1"])
def test_updater_keeps_writer_static_network_without_copying_arbitrary_arguments(monkeypatch, gateway):
    module = _load_update_client_module()
    static = f"ip=10.44.0.2::{gateway}:255.255.255.0:qa-host:enp0s3:none"
    args = f"{static} ip=dhcp pve_thin_client.live_usb=1 pve_thin_client.update_persistence=x;halt toram"
    monkeypatch.setattr(module.Path, "read_text", lambda *_a, **_kw: args)
    kept = module.preserved_runtime_kernel_args().split()
    assert [arg for arg in kept if arg.startswith("ip=")] == [static]
    assert "pve_thin_client.live_usb=1" in kept
    assert "toram" not in kept
    assert "halt" not in " ".join(kept)


def test_update_scan_leaves_a_new_live_stick_untouched_until_staging(tmp_path, monkeypatch):
    module = _load_update_client_module()
    live = tmp_path / "live"
    live.mkdir()
    for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
        (live / name).write_bytes(b"live")
    monkeypatch.setattr(module, "live_medium", lambda: tmp_path)
    monkeypatch.setattr(module, "ensure_medium_writable", lambda *_: pytest.fail("unexpected write"))
    assert module.ensure_slot_layout({}) == (tmp_path, "a")
    assert not (live / "a").exists()
    assert not (live / "current").exists()
    monkeypatch.setattr(module, "ensure_medium_writable", lambda *_: None)
    monkeypatch.setattr(module, "log", lambda *_: None)
    monkeypatch.setattr(module, "root_uuid_for_medium", lambda *_: "AABB-CCDD")
    assert module.ensure_slot_layout({}, writable=True) == (tmp_path, "a")
    assert module.linked_slot(live / "current") == "a"
    assert (live / "a/filesystem.squashfs").read_bytes() == b"live"
    assert "ip=none" in (tmp_path / "boot/grub/grub.cfg").read_text()


@pytest.mark.parametrize("previous", ["original", "legacy", "healthy"])
def test_confirm_boot_repairs_only_degraded_slot_menu(tmp_path, monkeypatch, previous):
    module = _load_update_client_module()
    menu = tmp_path / "boot/grub/grub.cfg"
    menu.parent.mkdir(parents=True)
    slot = "current" if previous == "original" else "a"
    flags = "" if previous == "legacy" else "ip=none systemd.ssh_auto=no"
    original = f"linux /live/{slot}/vmlinuz live-media-path=/live/{slot} {flags}\n"
    menu.write_text(original)
    monkeypatch.setattr(module, "boot_mode", lambda: "runtime")
    monkeypatch.setattr(module, "ensure_slot_layout", lambda config: (tmp_path, "a"))
    monkeypatch.setattr(module, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(module, "STAGED_MANIFEST_FILE", tmp_path / "staged.json")
    monkeypatch.setattr(module, "read_pending_install_manifest", lambda _: {})
    monkeypatch.setattr(module, "running_slot", lambda: "a" if slot == "a" else "")
    monkeypatch.setattr(module, "read_install_manifest", lambda _: {"project_version": "1.0"})
    monkeypatch.setattr(module, "update_status", lambda **kw: kw)
    monkeypatch.setattr(module, "ensure_medium_writable", lambda *_: None)
    monkeypatch.setattr(module, "root_uuid_for_medium", lambda medium: "AA55-02CD")
    assert module.confirm_boot({})["state"] == "current"
    if previous == "legacy":
        assert "systemd.ssh_auto=no" in menu.read_text()
        assert "ip=none" in menu.read_text()
    else:
        assert menu.read_text() == original


def _load_guest_updater_module():
    loader = importlib.machinery.SourceFileLoader("beagle_guest_updater_test", str(GUEST_UPDATER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_update_client_resolves_live_media_uuid_from_cmdline_when_root_is_tmpfs(monkeypatch) -> None:
    module = _load_update_client_module()

    def fake_check_output(args, **_kwargs):
        if args[:3] == ["findmnt", "-nro", "SOURCE"]:
            return "tmpfs\n"
        raise AssertionError(f"unexpected command: {args}")

    original_read_text = module.Path.read_text

    def fake_read_text(path, *args, **kwargs):
        if str(path) == "/proc/cmdline":
            return "boot=live live-media=/dev/disk/by-uuid/8051f327-e67d-4ee2-9339-9ab140f0348d live-media-path=/live/current toram"
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(module.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(module.Path, "read_text", fake_read_text)

    assert module.root_uuid_for_medium(Path("/run/live/medium")) == "8051f327-e67d-4ee2-9339-9ab140f0348d"


def test_update_client_ignores_unknown_manifest_version_for_build_info_fallback(monkeypatch) -> None:
    module = _load_update_client_module()

    monkeypatch.setattr(module, "read_install_manifest", lambda _medium: {"project_version": "unknown"})
    monkeypatch.setattr(module, "read_env_file", lambda _path: {"PROJECT_VERSION": "8.3.1"})

    assert module.current_version({}, Path("/run/live/medium")) == "8.3.1"


def test_update_client_load_config_applies_runtime_update_env_overrides(tmp_path: Path, monkeypatch) -> None:
    module = _load_update_client_module()

    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "thinclient.conf").write_text(
        "\n".join(
            [
                "PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED='1'",
                "PVE_THIN_CLIENT_BEAGLE_UPDATE_CHANNEL='stable'",
                "PVE_THIN_CLIENT_BEAGLE_UPDATE_BEHAVIOR='prompt'",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    runtime_env = tmp_path / "state" / "device-updates.env"
    runtime_env.parent.mkdir(parents=True, exist_ok=True)
    runtime_env.write_text(
        "\n".join(
            [
                "export PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED='0'",
                "export PVE_THIN_CLIENT_BEAGLE_UPDATE_CHANNEL='rolling'",
                "export PVE_THIN_CLIENT_BEAGLE_UPDATE_BEHAVIOR='auto'",
                "export PVE_THIN_CLIENT_BEAGLE_UPDATE_VERSION_PIN='8.4.0'",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(module, "CONFIG_DIR_CANDIDATES", [config_dir])
    monkeypatch.setattr(module, "DEVICE_UPDATE_ENV_CANDIDATES", [runtime_env])

    _, config = module.load_config()

    assert config["PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED"] == "0"
    assert config["PVE_THIN_CLIENT_BEAGLE_UPDATE_CHANNEL"] == "rolling"
    assert config["PVE_THIN_CLIENT_BEAGLE_UPDATE_BEHAVIOR"] == "auto"
    assert config["PVE_THIN_CLIENT_BEAGLE_UPDATE_VERSION_PIN"] == "8.4.0"


def test_update_scan_defers_volatile_cache_without_failed_unit(monkeypatch) -> None:
    module = _load_update_client_module()

    feed = {
        "latest_version": "8.3.18",
        "available": True,
        "behavior": "auto",
        "channel": "stable",
    }

    monkeypatch.setattr(module, "boot_mode", lambda: "runtime")
    monkeypatch.setattr(module, "ensure_slot_layout", lambda _config, writable=False: (Path("/run/live/medium"), "a"))
    monkeypatch.setattr(module, "fetch_feed", lambda _config, _medium: feed)
    monkeypatch.setattr(module, "current_version", lambda _config, _medium: "8.3.17")
    monkeypatch.setattr(module, "current_boot_id", lambda: "boot-test")

    def fake_stage_update(_feed, _config, *, force=False):
        raise module.UpdateDeferred("update cache fell back to volatile RAM-backed storage")

    stored_status: dict = {}

    def fake_update_status(**kwargs):
        stored_status.update(kwargs)
        return dict(stored_status)

    monkeypatch.setattr(module, "stage_update", fake_stage_update)
    monkeypatch.setattr(module, "update_status", fake_update_status)

    status = module.scan_command({}, auto_apply_if_idle=True)

    assert status["state"] == "deferred"
    assert status["current_version"] == "8.3.17"
    assert status["latest_version"] == "8.3.18"
    assert status["available"] is True
    assert status["pending_reboot"] is False
    assert status["pending_confirm"] is False
    assert "volatile RAM-backed" in status["last_error"]


def test_installed_thinclient_ab_update_path_keeps_two_slots_and_pending_manifest() -> None:
    script = UPDATE_CLIENT.read_text(encoding="utf-8")

    assert 'slot_a = live_dir / "a"' in script
    assert 'slot_b = live_dir / "b"' in script
    assert 'atomic_symlink(current_slot, current_link)' in script
    assert 'target_slot = inactive_slot(current_slot)' in script
    assert 'write_pending_install_manifest(medium, manifest)' in script
    assert 'atomic_symlink(target_slot, medium / "live" / "current")' in script
    assert 'clear_pending_install_manifest(medium)' in script


def test_management_timers_run_after_prepare_network_and_health() -> None:
    prepare = PREPARE_RUNTIME.read_text(encoding="utf-8")

    assert prepare.index('run_optional_runtime_hook "/usr/local/sbin/beagle-egress-apply"') < prepare.index("ensure_beagle_management_units")
    for unit in SYSTEMD_UNITS:
        text = unit.read_text(encoding="utf-8")
        assert "beagle-thin-client-prepare.service" in text
        assert "network-online.target" in text
        for line in text.splitlines():
            if line.startswith("Wants="):
                assert "beagle-thin-client-prepare.service" not in line

    scan_service = (ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-update-scan.service").read_text(encoding="utf-8")
    boot_scan_service = (ROOT / "beagle-os" / "overlay" / "etc" / "systemd" / "system" / "beagle-update-boot-scan.service").read_text(encoding="utf-8")
    assert "TimeoutStartSec=20min" in scan_service
    assert "TimeoutStartSec=20min" in boot_scan_service
    # A throttled transfer can take longer. Once exec succeeds, it must neither
    # block boot nor be killed by the unit's startup timeout.
    assert "Type=exec" in scan_service
    assert "Type=exec" in boot_scan_service


def test_healthcheck_marks_update_status_for_repair_reporting() -> None:
    script = HEALTHCHECK.read_text(encoding="utf-8")

    assert "health_failure_reasons" in script
    assert "beagle-update-client mark-health-failed" in script
    assert "beagle-update-client clear-health-failed" in script
    assert "rollback_recommended" not in script  # owned by update-client status payload
    assert "beagle-stream-client target unreachable" in script
    assert "secure egress not ready" in script


def test_healthcheck_uses_runtime_selected_stream_api_url() -> None:
    script = HEALTHCHECK.read_text(encoding="utf-8")

    assert "beagle_stream_client_targeting.sh" in script
    assert "beagle_stream_client_api_url.sh" in script
    assert "selected_beagle_stream_server_api_url" in script
    assert 'resolved_beagle_stream_server_api_url="$(selected_beagle_stream_server_api_url' in script


def test_egress_apply_can_mark_runtime_managed_wireguard_before_route_setup() -> None:
    script = EGRESS_APPLY.read_text(encoding="utf-8")

    assert script.index("write_status()") < script.index('write_status "managed-by-thinclient-runtime"')
    assert '"$mode" != "direct"' in script
    assert '"$egress_type" == "wireguard"' in script
    assert '"$interface_name" == "wg-beagle"' in script
    assert 'ip link show "$interface_name"' in script
    assert 'write_status "pending-thinclient-runtime"' in script


def test_healthcheck_reads_the_bound_session_without_allocating_or_logging_tokens() -> None:
    script = HEALTHCHECK.read_text(encoding="utf-8")

    assert "broker_allocation_reachable" in script
    assert "fetch_beagle_stream_client_current_session_via_manager" in script
    assert "load_beagle_stream_client_session_route" in script
    assert "/streams/allocate" not in script
    assert "retarget_beagle_stream_client_host_from_runtime_config" not in script
    assert "socket.create_connection((host, port), timeout=3)" in script
    assert 'beagle_stream_client_target_reachable="1"' in script
    assert '"$broker_allocation_reachable" != "1"' in script
    assert "enrollment_token" not in script


def test_update_client_can_clear_health_failure_state() -> None:
    script = UPDATE_CLIENT.read_text(encoding="utf-8")

    assert "def clear_health_failure() -> dict:" in script
    assert 'subparsers.add_parser("clear-health-failed")' in script
    assert 'elif args.command == "clear-health-failed":' in script
    assert "health_failure=False" in script
    assert "rollback_recommended=False" in script
    assert 'state="current"' in script


def test_desktop_guest_updater_prompts_before_required_reboot() -> None:
    script = GUEST_UPDATER.read_text(encoding="utf-8")
    firstboot = UBUNTU_FIRSTBOOT.read_text(encoding="utf-8")

    assert "Beagle OS Update abgeschlossen" in script
    assert "Jetzt neu starten" in script
    assert "Spaeter manuell neu starten" in script
    assert "prompt_reboot_on_desktop(config)" in script
    assert "Authorization: Bearer" in script
    assert "url.split('?', 1)[0]" in script
    assert '["apt-get", "upgrade", "-y", "--with-new-pkgs"]' in script
    assert "dist-upgrade" not in script
    assert "zenity" in firstboot
    assert "beagle-guest-updater-actions.timer" in firstboot
    assert "beagle-guest-updater scan --auto-apply-if-idle" in firstboot
    assert "desktop_profile_available" in script
    assert "desktop-profile-refresh" in script
    assert "beagle-desktop-profile-refresh" in firstboot


def test_desktop_guest_updater_reports_desktop_profile_drift_as_available(tmp_path: Path, monkeypatch) -> None:
    module = _load_guest_updater_module()

    monkeypatch.setattr(module, "STATE_DIR", tmp_path)
    monkeypatch.setattr(module, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(module, "VERSION_FILE", tmp_path / "version")
    monkeypatch.setattr(
        module,
        "update_feed",
        lambda _config: {
            "available": False,
            "latest_version": "",
            "behavior": "prompt",
            "channel": "stable",
            "self_update_supported": False,
        },
    )
    monkeypatch.setattr(
        module,
        "desktop_profile_status",
        lambda: {
            "current": False,
            "available": True,
            "profile_version": "2026-06-14-cyberpunk-standard-apps-v2",
        },
    )
    monkeypatch.setattr(module, "check_in", lambda _config: {})

    status = module.scan({})

    assert status["available"] is True
    assert status["desktop_profile_available"] is True
    assert status["self_update_supported"] is True
    assert status["update_path"] == "desktop_profile_refresh"


def test_desktop_guest_updater_apply_refreshes_profile_without_os_version_change(tmp_path: Path, monkeypatch) -> None:
    module = _load_guest_updater_module()

    monkeypatch.setattr(module, "STATE_DIR", tmp_path)
    monkeypatch.setattr(module, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(module, "VERSION_FILE", tmp_path / "version")
    monkeypatch.setattr(module, "check_in", lambda _config: {})
    monkeypatch.setattr(module, "run_apt_upgrade", lambda: (_ for _ in ()).throw(AssertionError("apt upgrade should not run")))
    statuses = [
        {"current": False, "available": True, "profile_version": "2026-06-14-cyberpunk-standard-apps-v2"},
        {"current": True, "available": False, "profile_version": "2026-06-14-cyberpunk-standard-apps-v2"},
    ]
    monkeypatch.setattr(module, "desktop_profile_status", lambda: statuses.pop(0) if statuses else statuses[-1])
    refresh_calls: list[bool] = []
    monkeypatch.setattr(module, "apply_desktop_profile_refresh", lambda *, force=False: refresh_calls.append(bool(force)) or {"changed": True})

    status = module.apply_update({}, feed={"available": False, "latest_version": "", "self_update_supported": False})

    assert refresh_calls == [True]
    assert status["state"] == "current"
    assert status["desktop_profile_available"] is False


def test_desktop_guest_updater_supports_manual_desktop_profile_refresh_action(monkeypatch) -> None:
    module = _load_guest_updater_module()

    calls: list[tuple[bool, str]] = []
    monkeypatch.setattr(module, "apply_desktop_profile_refresh", lambda *, force=False: {"changed": force})
    monkeypatch.setattr(module, "desktop_profile_status", lambda: {"current": True, "available": False})
    monkeypatch.setattr(module, "status_payload", lambda _config, **updates: updates)
    monkeypatch.setattr(module, "check_in", lambda _config: {})
    monkeypatch.setattr(
        module,
        "post_action_result",
        lambda _config, _action, ok, message, _status=None: calls.append((bool(ok), str(message))),
    )

    module.handle_action({}, {"action": "desktop-profile-refresh", "action_id": "refresh-1", "params": {"force": True}})

    assert calls == [(True, "desktop profile refreshed")]


def test_desktop_guest_updater_supports_launcher_reboot_shutdown_actions(monkeypatch) -> None:
    module = _load_guest_updater_module()

    calls: list[tuple[str, bool, str]] = []
    reboot_scheduled: list[bool] = []
    shutdown_scheduled: list[bool] = []

    monkeypatch.setattr(module, "post_action_result", lambda _config, action, ok, message, _status=None: calls.append((str(action.get("action", "")), bool(ok), str(message))))
    monkeypatch.setattr(module, "restart_desktop_launcher", lambda: True)
    monkeypatch.setattr(module, "schedule_reboot", lambda: reboot_scheduled.append(True))
    monkeypatch.setattr(module, "schedule_shutdown", lambda: shutdown_scheduled.append(True))

    config: dict[str, str] = {}
    module.handle_action(config, {"action": "restart-session", "action_id": "a-1"})
    module.handle_action(config, {"action": "reboot", "action_id": "a-2"})
    module.handle_action(config, {"action": "shutdown", "action_id": "a-3"})

    assert [item[0] for item in calls] == ["restart-session", "reboot", "shutdown"]
    assert all(item[1] is True for item in calls)
    assert reboot_scheduled == [True]
    assert shutdown_scheduled == [True]


def test_desktop_guest_updater_exposes_direct_vm_power_cli() -> None:
    script = GUEST_UPDATER.read_text(encoding="utf-8")
    firstboot = UBUNTU_FIRSTBOOT.read_text(encoding="utf-8")

    assert 'subparsers.add_parser("reboot")' in script
    assert 'subparsers.add_parser("shutdown")' in script
    assert 'reboot_target="vm"' in script
    assert "beagle-guest-updater reboot" in firstboot
    assert "beagle-guest-updater shutdown" in firstboot


def test_endpoint_dispatch_supports_launcher_reboot_shutdown_with_fallback_services() -> None:
    script = ENDPOINT_DISPATCH.read_text(encoding="utf-8")

    assert "restart_launcher_session()" in script
    assert "beagle_active_login_unit" in script
    owners = (ROOT / "thin-client-assistant/runtime/runtime_beagle_state.sh").read_text(encoding="utf-8")
    assert "beagle-kiosk.service" in owners
    assert "beagle-autologin.service" in owners
    assert "pve-thin-client-autologin.service" in owners
    assert "getty@tty1.service" in owners
    assert "display-manager.service" in script
    assert "restart-session|restart-launcher" in script
    assert "restart-runtime|restart-thin-client" in script
    assert "reboot|reboot-thin-client" in script
    assert "shutdown|shutdown-thin-client" in script


def test_update_feed_can_require_reinstall_for_old_foundation() -> None:
    status_file = ROOT / "does-not-exist.json"
    service = UpdateFeedService(
        downloads_status_file=status_file,
        load_json_file=lambda _path, _default: {
            "version": "8.0",
            "endpoint_compatibility": {
                "minimum_self_update_version": "8.0",
                "foundation_generation": "2",
            },
        },
        update_payload_metadata=lambda version: {
            "version": version,
            "filename": f"pve-thin-client-usb-payload-v{version}.tar.gz",
            "payload_url": "https://srv1/beagle-downloads/payload.tar.gz",
            "payload_sha256": "abc",
            "sha256sums_url": "https://srv1/beagle-downloads/SHA256SUMS",
            "payload_pinned_pubkey": "",
        },
        public_update_sha256sums_url=lambda: "https://srv1/beagle-downloads/SHA256SUMS",
    )

    feed = service.build_update_feed({}, installed_version="7.9")

    assert feed["reinstall_required"] is True
    assert feed["rebuild_recommended"] is True
    assert feed["available"] is False
    assert feed["update_path"] == "reinstall_required"


def test_update_feed_prefers_server_profile_channel_over_endpoint_query() -> None:
    service = UpdateFeedService(
        downloads_status_file=ROOT / "does-not-exist.json",
        load_json_file=lambda _path, _default: {"version": "8.3.3"},
        update_payload_metadata=lambda version: {
            "version": version,
            "filename": f"pve-thin-client-usb-payload-v{version}.tar.gz",
            "payload_url": "https://srv1/beagle-downloads/payload.tar.gz",
            "payload_sha256": "abc",
            "sha256sums_url": "https://srv1/beagle-downloads/SHA256SUMS",
            "payload_pinned_pubkey": "",
        },
        public_update_sha256sums_url=lambda: "https://srv1/beagle-downloads/SHA256SUMS",
    )

    feed = service.build_update_feed(
        {"update_channel": "rolling", "update_behavior": "auto", "update_enabled": True},
        installed_version="8.3.1",
        channel="stable",
    )

    assert feed["channel"] == "rolling"
    assert feed["behavior"] == "auto"
    assert feed["latest_version"] == "8.3.3"
    assert feed["available"] is True


def test_update_feed_marks_ubuntu_desktops_as_migration_required() -> None:
    service = UpdateFeedService(
        downloads_status_file=ROOT / "does-not-exist.json",
        load_json_file=lambda _path, _default: {"version": "8.3.3"},
        update_payload_metadata=lambda version: {
            "version": version,
            "filename": f"pve-thin-client-usb-payload-v{version}.tar.gz",
            "payload_url": "https://srv1/beagle-downloads/payload.tar.gz",
            "payload_sha256": "abc",
            "sha256sums_url": "https://srv1/beagle-downloads/SHA256SUMS",
            "payload_pinned_pubkey": "",
        },
        public_update_sha256sums_url=lambda: "https://srv1/beagle-downloads/SHA256SUMS",
    )

    feed = service.build_update_feed(
        {"beagle_role": "desktop", "os_family": "ubuntu", "update_channel": "rolling"},
        installed_version="8.3.1",
    )

    assert feed["channel"] == "rolling"
    assert feed["update_path"] == "migration_required"
    assert feed["self_update_supported"] is False
    assert feed["available"] is False
    assert "ubuntu desktop" in feed["migration_reasons"][0]


def test_update_feed_allows_ubuntu_desktop_guest_updater_client() -> None:
    service = UpdateFeedService(
        downloads_status_file=ROOT / "does-not-exist.json",
        load_json_file=lambda _path, _default: {"version": "8.3.3"},
        update_payload_metadata=lambda version: {
            "version": version,
            "filename": f"pve-thin-client-usb-payload-v{version}.tar.gz",
            "payload_url": "https://srv1/beagle-downloads/payload.tar.gz",
            "payload_sha256": "abc",
            "sha256sums_url": "https://srv1/beagle-downloads/SHA256SUMS",
            "payload_pinned_pubkey": "",
        },
        public_update_sha256sums_url=lambda: "https://srv1/beagle-downloads/SHA256SUMS",
    )

    feed = service.build_update_feed(
        {"beagle_role": "desktop", "os_family": "ubuntu", "update_channel": "rolling"},
        installed_version="8.3.1",
        client_type="desktop-guest-updater",
    )

    assert feed["channel"] == "rolling"
    assert feed["update_path"] == "self_update"
    assert feed["self_update_supported"] is True
    assert feed["available"] is True
    assert feed["client_type"] == "desktop-guest-updater"


class _Vm:
    vmid = 100
    node = "beagle-0"
    name = "vm-100"


def test_vm_update_payload_allows_reported_desktop_guest_updater(tmp_path: Path) -> None:
    vm = _Vm()
    surface = VmHttpSurfaceService(
        build_profile=lambda item: {
            "vmid": item.vmid,
            "beagle_role": "desktop",
            "os_family": "ubuntu",
            "update_enabled": True,
            "update_channel": "rolling",
            "update_behavior": "auto",
        },
        build_novnc_access=lambda item: {},
        build_vm_state=lambda item: {"endpoint": {"reported_at": "now"}, "last_action": {}},
        build_vm_usb_state=lambda item, report: {},
        downloads_status_file=tmp_path / "downloads.json",
        ensure_vm_secret=lambda item: {},
        find_vm=lambda vmid: vm if int(vmid) == vm.vmid else None,
        list_support_bundle_metadata=lambda **kwargs: [],
        load_action_queue=lambda node, vmid: [],
        load_endpoint_report=lambda node, vmid: {
            "update": {
                "client": "desktop-guest-updater",
                "client_version": "1",
                "current_version": "8.3.1",
                "latest_version": "8.3.3",
                "available": True,
                "state": "available",
            }
        },
        load_installer_prep_state=lambda node, vmid: {},
        load_json_file=lambda path, default: {"version": "8.3.3", "endpoint_compatibility": {"minimum_self_update_version": "8.0"}},
        public_manager_url="https://srv1/beagle-api",
        public_server_name="srv1",
        render_vm_installer_script=lambda item: (b"", "installer.sh"),
        render_vm_live_usb_script=lambda item: (b"", "live.sh"),
        render_vm_windows_installer_script=lambda item: (b"", "installer.ps1"),
        render_vm_windows_live_usb_script=lambda item: (b"", "live.ps1"),
        service_name="beagle",
        summarize_endpoint_report=lambda report: {
            "reported_at": "now",
            "update_client": report["update"]["client"],
            "update_client_version": report["update"]["client_version"],
            "update_current_version": report["update"]["current_version"],
            "update_latest_version": report["update"]["latest_version"],
            "update_available": report["update"]["available"],
            "update_state": report["update"]["state"],
        },
        summarize_installer_prep_state=lambda item, state: {},
        usb_tunnel_ssh_user="beagle-usb",
        utcnow=lambda: "now",
        version="8.3.3",
    )

    update = surface.route_get("/api/v1/vms/100/update")["payload"]["update"]

    assert update["endpoint"]["client"] == "desktop-guest-updater"
    assert update["compatibility"]["update_path"] == "self_update"
    assert update["compatibility"]["self_update_supported"] is True
    assert update["compatibility"]["migration_required"] is False


def test_vm_update_payload_exposes_rebuild_and_health_failure(tmp_path: Path, monkeypatch) -> None:
    vm = _Vm()
    downloads_file = tmp_path / "downloads.json"
    repo_status_file = tmp_path / "repo-auto-update-status.json"
    report_age = 10

    def load_update_json(path: Path, default):
        if Path(path) == repo_status_file:
            return {
                "repo_url": "https://github.com/meinzeug/beagle-os.git",
                "branch": "main",
                "state": "healthy",
                "current_commit": "1111111111111111111111111111111111111111",
                "target_commit": "1111111111111111111111111111111111111111",
                "channel_position": "behind_target",
                "stable_ref": "v8.0.0",
                "stable_version": "8.0.0",
                "stable_commit": "3333333333333333333333333333333333333333",
                "rolling_commit": "4444444444444444444444444444444444444444",
                "rolling_version": "8.0.1",
            }
        return {
            "version": "8.0",
            "generated_at": "2026-05-27T12:00:00Z",
            "payload_filename": "pve-thin-client-usb-payload-v8.0.tar.gz",
            "payload_url": "https://srv1/beagle-downloads/payload.tar.gz",
            "payload_sha256": "abc123",
            "payload_size": 1024,
            "sha256sums_url": "https://srv1/beagle-downloads/SHA256SUMS",
            "status_url": "https://srv1/beagle-downloads/beagle-downloads-status.json",
            "endpoint_compatibility": {"minimum_self_update_version": "8.0"},
        }

    import vm_http_surface

    monkeypatch.setattr(vm_http_surface, "REPO_AUTO_UPDATE_STATUS_FILE", repo_status_file)
    surface = VmHttpSurfaceService(
        build_profile=lambda item: {"vmid": item.vmid, "update_enabled": True, "update_behavior": "auto"},
        build_novnc_access=lambda item: {},
        build_vm_state=lambda item: {"endpoint": {"reported_at": "now"}, "last_action": {}},
        build_vm_usb_state=lambda item, report: {},
        downloads_status_file=downloads_file,
        ensure_vm_secret=lambda item: {},
        find_vm=lambda vmid: vm if int(vmid) == vm.vmid else None,
        list_support_bundle_metadata=lambda **kwargs: [],
        load_action_queue=lambda node, vmid: [],
        load_endpoint_report=lambda node, vmid: {"update": {"current_version": "7.9", "health_failure": True, "rollback_recommended": True}},
        load_installer_prep_state=lambda node, vmid: {},
        load_json_file=load_update_json,
        public_manager_url="https://srv1/beagle-api",
        public_server_name="srv1",
        render_vm_installer_script=lambda item: (b"", "installer.sh"),
        render_vm_live_usb_script=lambda item: (b"", "live.sh"),
        render_vm_windows_installer_script=lambda item: (b"", "installer.ps1"),
        render_vm_windows_live_usb_script=lambda item: (b"", "live.ps1"),
        service_name="beagle",
        summarize_endpoint_report=lambda report: {
            "reported_at": "now",
            "update_current_version": report["update"]["current_version"],
            "update_health_failure": report["update"]["health_failure"],
            "update_rollback_recommended": report["update"]["rollback_recommended"],
            "update_health_error": "beagle-stream-client binary missing",
            "update_last_error": "corrupt payload",
            "connectivity_issues": ["secure egress not ready"],
            "report_age_seconds": report_age,
        },
        summarize_installer_prep_state=lambda item, state: {},
        usb_tunnel_ssh_user="beagle-usb",
        utcnow=lambda: "now",
        version="8.0",
    )

    response = surface.route_get("/api/v1/vms/100/update")

    update = response["payload"]["update"]
    assert update["compatibility"]["reinstall_required"] is True
    assert update["compatibility"]["rebuild_recommended"] is True
    assert update["endpoint"]["health_failure"] is True
    assert update["endpoint"]["rollback_recommended"] is True
    assert update["endpoint"]["health_error"] == "beagle-stream-client binary missing"
    assert update["endpoint"]["last_error"] == "corrupt payload"
    assert update["endpoint"]["connectivity_issues"] == ["secure egress not ready"]
    report_age = 10**8
    stale = surface.route_get("/api/v1/vms/100/update")["payload"]["update"]["endpoint"]
    assert stale["report_stale"] and stale["state"] == "stale-report"
    assert not stale["rollback_recommended"] and not stale["health_failure"]
    assert not stale["health_error"] and not stale["last_error"] and not stale["connectivity_issues"]
    assert update["source"]["repo_url"] == "https://github.com/meinzeug/beagle-os.git"
    assert update["source"]["payload_filename"] == "pve-thin-client-usb-payload-v8.0.tar.gz"
    assert update["source"]["stable_ref"] == "v8.0.0"
    assert update["source"]["channel_position"] == "at_target"


def test_webui_update_panel_warns_when_endpoint_rebuild_is_recommended() -> None:
    script = MAIN_JS.read_text(encoding="utf-8")

    assert "Thinclient/Live-USB neu bauen empfohlen" in script
    assert "compatibility.rebuild_recommended" in script
    assert "Runtime-Health fehlgeschlagen" in script
    assert "<h3>Release-Quelle</h3>" in script
    assert "source.repo_url" in script
    assert "Stable Release" in script
    assert "Rolling Head" in script


def test_update_client_refuses_payload_download_into_ram_backed_cache() -> None:
    """The Live thin client froze when a USB-full fallback wrote the update
    payload into the tmpfs overlay (RAM). The client must defer instead."""
    script = UPDATE_CLIENT.read_text(encoding="utf-8")

    assert "def guard_volatile_download(" in script
    assert "def path_is_ram_backed(" in script
    assert "def mem_available_bytes(" in script
    assert "max_filesize = guard_volatile_download(payload_size)" in script
    assert "--max-filesize" in script
    # extraction must also avoid the RAM-backed /tmp tmpfs
    assert "if path_is_ram_backed(live_dir):" in script


def test_guard_volatile_download_defers_on_ram_backed_cache() -> None:
    module = _load_update_client_module()
    module.CACHE_ROOT = Path("/run/live/overlay/rw/var/cache/beagle-os/update")

    # RAM-backed + not explicitly allowed -> defer regardless of (unknown) size
    module.path_is_ram_backed = lambda path, _depth=0: True
    import os as _os
    _os.environ.pop("BEAGLE_UPDATE_ALLOW_VOLATILE_CACHE", None)
    raised = False
    try:
        module.guard_volatile_download(0)
    except RuntimeError as exc:
        raised = "volatile" in str(exc).lower()
    assert raised, "must defer when cache is RAM-backed"

    # explicitly allowed + ample RAM -> returns a positive --max-filesize budget
    _os.environ["BEAGLE_UPDATE_ALLOW_VOLATILE_CACHE"] = "1"
    module.mem_available_bytes = lambda: 3 * 1024 ** 3
    budget = module.guard_volatile_download(0)
    assert isinstance(budget, int) and budget > 0

    # allowed but payload larger than the safe RAM budget -> defer
    try:
        module.guard_volatile_download(3 * 1024 ** 3)
        assert False, "oversized payload must defer"
    except RuntimeError:
        pass

    # allowed but too little RAM -> defer
    module.mem_available_bytes = lambda: 400 * 1024 ** 2
    try:
        module.guard_volatile_download(0)
        assert False, "low RAM must defer"
    except RuntimeError:
        pass

    _os.environ.pop("BEAGLE_UPDATE_ALLOW_VOLATILE_CACHE", None)


def test_guard_volatile_download_allows_non_volatile_cache() -> None:
    module = _load_update_client_module()
    module.path_is_ram_backed = lambda path, _depth=0: False
    # persistent USB medium / real disk -> no RAM cap, download proceeds
    assert module.guard_volatile_download(0) == 0
    assert module.guard_volatile_download(900 * 1024 ** 2) == 0


def test_live_medium_prefers_verified_disk_when_booted_toram(tmp_path, monkeypatch):
    module = _load_update_client_module()
    physical = tmp_path / "physical"
    volatile = tmp_path / "volatile"
    (physical / "live").mkdir(parents=True)
    (volatile / "live").mkdir(parents=True)
    monkeypatch.setattr(module, "PHYSICAL_LIVE_MEDIUM", physical)
    monkeypatch.setattr(module, "LIVE_MEDIUM_CANDIDATES", [volatile])
    original_read_text = module.Path.read_text
    original_resolve = module.Path.resolve
    def read_text(path, *args, **kwargs):
        if str(path) == "/proc/cmdline":
            return "boot=live toram live-media=/dev/disk/by-uuid/abc"
        return original_read_text(path, *args, **kwargs)
    def resolve(path, *args, **kwargs):
        if str(path) in {"/dev/disk/by-uuid/abc", "/dev/testdisk"}:
            return module.Path("/dev/canonical-test")
        return original_resolve(path, *args, **kwargs)
    monkeypatch.setattr(module.Path, "read_text", read_text)
    monkeypatch.setattr(module.Path, "resolve", resolve)
    monkeypatch.setattr(module.subprocess, "check_output", lambda *_a, **_kw: "/dev/testdisk\n")
    assert module.live_medium() == physical


def test_live_medium_rejects_a_different_mounted_disk(tmp_path, monkeypatch):
    module = _load_update_client_module()
    physical = tmp_path / "physical"
    volatile = tmp_path / "volatile"
    (physical / "live").mkdir(parents=True)
    (volatile / "live").mkdir(parents=True)
    monkeypatch.setattr(module, "PHYSICAL_LIVE_MEDIUM", physical)
    monkeypatch.setattr(module, "LIVE_MEDIUM_CANDIDATES", [volatile])
    original_read_text = module.Path.read_text
    def read_text(path, *args, **kwargs):
        if str(path) == "/proc/cmdline":
            return "boot=live toram live-media=/dev/disk/by-uuid/absent"
        return original_read_text(path, *args, **kwargs)
    monkeypatch.setattr(module.Path, "read_text", read_text)
    monkeypatch.setattr(module.subprocess, "check_output", lambda *_a, **_kw: "/dev/unrelated\n")
    assert module.live_medium() == volatile


def test_update_feed_resolves_latest_pin_to_actual_host_version():
    service = UpdateFeedService(
        downloads_status_file=Path('/unused'),
        load_json_file=lambda _p, _d: {'version': '8.3.20'},
        update_payload_metadata=lambda version: {'version': version, 'filename': 'pve-thin-client-usb-payload-latest.tar.gz', 'payload_url': 'https://srv1/beagle-downloads/payload', 'payload_sha256': 'a' * 64},
        public_update_sha256sums_url=lambda: '',
    )
    feed = service.build_update_feed({'update_channel': 'rolling', 'update_version_pin': 'latest'}, installed_version='8.3.19')
    assert feed['channel'] == 'rolling'
    assert feed['latest_version'] == '8.3.20'
    assert feed['version_pin'] == ''


def test_legacy_external_payload_is_rebased_and_version_verified_on_connected_host():
    module = _load_update_client_module()
    checksum = 'a' * 64
    name = 'pve-thin-client-usb-payload-latest.tar.gz'
    config = {'PVE_THIN_CLIENT_BEAGLE_MANAGER_URL': 'https://srv1.beagle-os.com/beagle-api'}
    feed = {'payload_filename': name, 'payload_url': 'https://beagle-os.com/old.tar.gz', 'payload_sha256': checksum, 'latest_version': 'latest', 'available': True}
    status = {'version': '8.3.20', 'payload_filename': name, 'payload_sha256': checksum, 'payload_size': 1432246878}
    normalized = module.normalize_host_feed(feed, config, '8.3.19', status)
    assert normalized['payload_url'] == 'https://srv1.beagle-os.com/beagle-downloads/' + name
    assert normalized['latest_version'] == '8.3.20'
    assert normalized['payload_size'] == 1432246878
    custom = {**feed, 'payload_url': 'https://srv1.beagle-os.com:8443/custom-downloads/' + name}
    assert module.normalize_host_feed(custom, config, '8.3.19', status)['payload_url'] == custom['payload_url']
    assert module.normalize_host_feed(feed, config, '8.3.20', status)['available'] is False
    with pytest.raises(RuntimeError, match='does not match'):
        module.normalize_host_feed(feed, config, '8.3.19', {**status, 'payload_sha256': 'b' * 64})
    with pytest.raises(RuntimeError, match='filename'):
        module.normalize_host_feed({**feed, 'payload_filename': '../bad'}, config, '8.3.19', status)
    with pytest.raises(RuntimeError, match='SHA-256'):
        module.normalize_host_feed({**feed, 'payload_sha256': ''}, config, '8.3.19', status)
    with pytest.raises(RuntimeError, match='HTTPS'):
        module.normalize_host_feed(feed, {'PVE_THIN_CLIENT_BEAGLE_MANAGER_URL': 'http://srv1'}, '8.3.19', status)


def test_rolling_revision_detects_changed_payload_without_overriding_disabled_policy():
    module = _load_update_client_module()
    sha_old, sha_new = 'a' * 64, 'b' * 64
    feed = {'enabled': True, 'channel': 'rolling', 'version_pin': '', 'update_path': 'self_update', 'latest_version': '8.3.20', 'payload_url': 'https://srv1/payload', 'payload_sha256': sha_new, 'available': False}
    assert module.apply_rolling_revision(feed, '8.3.20', {'payload_sha256': sha_old})['available'] is True
    assert module.apply_rolling_revision(feed, '8.3.20', {'payload_sha256': sha_new})['available'] is False
    assert module.apply_rolling_revision({**feed, 'enabled': False}, '8.3.20', {'payload_sha256': sha_old})['available'] is False
    assert module.apply_rolling_revision({**feed, 'channel': 'stable'}, '8.3.20', {'payload_sha256': sha_old})['available'] is False
    assert module.apply_rolling_revision({**feed, 'update_path': 'reinstall_required'}, '8.3.20', {'payload_sha256': sha_old})['available'] is False
    assert module.apply_rolling_revision({**feed, 'version_pin': '8.3.20'}, '8.3.20', {'payload_sha256': sha_old})['available'] is False


def test_stage_update_does_not_override_host_disabled_or_compatibility_policy(monkeypatch, tmp_path):
    module = _load_update_client_module()
    monkeypatch.setattr(module, 'live_medium', lambda: tmp_path)
    monkeypatch.setattr(module, 'current_version', lambda *_: '8.3.19')
    monkeypatch.setattr(module, 'ensure_slot_layout', lambda _c, writable=False: (tmp_path, 'a'))
    monkeypatch.setattr(module, 'load_json', lambda *_: {})
    monkeypatch.setattr(module, 'update_status', lambda **kwargs: kwargs)
    monkeypatch.setattr(module, 'download_payload', lambda *_: pytest.fail('disabled update must not download'))
    for feed in (
        {'available': False, 'enabled': False, 'latest_version': '8.3.20'},
        {'available': True, 'enabled': True, 'update_path': 'reinstall_required', 'latest_version': '8.3.20'},
    ):
        assert module.stage_update(feed, {}, force=True)['state'] == 'idle'


def test_staged_manifest_remembers_verified_payload_hash(tmp_path):
    module = _load_update_client_module()
    for name in ('vmlinuz', 'initrd.img', 'filesystem.squashfs'):
        (tmp_path / name).write_bytes(name.encode())
    result = module.build_manifest(tmp_path, '8.3.20', 'https://srv1/payload', slot='b', previous_version='8.3.19', payload_sha256='a' * 64)
    assert result['payload_sha256'] == 'a' * 64


def test_host_update_policy_overrides_client_channel_and_pin():
    service = UpdateFeedService(
        downloads_status_file=Path('/unused'),
        load_json_file=lambda _p, _d: {'version': '8.3.20'},
        update_payload_metadata=lambda version: {'filename': 'pve-thin-client-usb-payload-latest.tar.gz', 'payload_url': 'https://srv1/payload', 'payload_sha256': 'a' * 64},
        public_update_sha256sums_url=lambda: '',
    )
    feed = service.build_update_feed({'update_channel': 'stable', 'update_version_pin': ''}, installed_version='8.3.19', channel='rolling', version_pin='8.9.99')
    assert feed['channel'] == 'stable'
    assert feed['latest_version'] == '8.3.20'
    assert feed['version_pin'] == ''


def test_client_does_not_send_local_channel_or_pin_to_host():
    from urllib.parse import parse_qs, urlparse
    module = _load_update_client_module()
    config = {
        'PVE_THIN_CLIENT_BEAGLE_MANAGER_URL': 'https://srv1.beagle-os.com/beagle-api',
        'PVE_THIN_CLIENT_BEAGLE_UPDATE_CHANNEL': 'rolling',
        'PVE_THIN_CLIENT_BEAGLE_UPDATE_VERSION_PIN': '8.9.99',
        'PVE_THIN_CLIENT_BEAGLE_UPDATE_FEED_URL': 'https://srv1.beagle-os.com/feed?channel=rolling&version_pin=8.9.99',
    }
    query = parse_qs(urlparse(module.manager_feed_url(config, '8.3.19')).query)
    assert 'channel' not in query
    assert 'version_pin' not in query
    assert query['installed_version'] == ['8.3.19']


def test_download_rejects_external_host_invalid_hash_and_path_traversal(tmp_path, monkeypatch):
    module = _load_update_client_module()
    monkeypatch.setattr(module, 'CACHE_ROOT', tmp_path)
    config = {'PVE_THIN_CLIENT_BEAGLE_MANAGER_URL': 'https://srv1.beagle-os.com/beagle-api'}
    feed = {'latest_version': '8.3.20', 'payload_filename': 'pve-thin-client-usb-payload-latest.tar.gz', 'payload_url': 'https://beagle-os.com/beagle-updates/pve-thin-client-usb-payload-latest.tar.gz', 'payload_sha256': 'a' * 64}
    with pytest.raises(RuntimeError, match='connected host'):
        module.download_payload(feed, config)
    with pytest.raises(RuntimeError, match='SHA-256'):
        module.download_payload({**feed, 'payload_sha256': ''}, config)
    with pytest.raises(RuntimeError, match='invalid payload metadata'):
        module.download_payload({**feed, 'latest_version': '../other'}, config)


def test_host_status_supplies_size_only_when_version_and_hash_match():
    module = _load_update_client_module()
    name = 'pve-thin-client-usb-payload-latest.tar.gz'
    checksum = 'c' * 64
    config = {'PVE_THIN_CLIENT_BEAGLE_MANAGER_URL': 'https://srv1.beagle-os.com/beagle-api'}
    feed = {'latest_version': '8.3.20', 'payload_filename': name, 'payload_url': 'https://srv1.beagle-os.com/beagle-downloads/' + name, 'payload_sha256': checksum, 'available': True}
    status = {'version': '8.3.20', 'payload_filename': name, 'payload_sha256': checksum, 'payload_size': 1432246878}
    assert module.normalize_host_feed(feed, config, '8.3.19', status)['payload_size'] == 1432246878
    with pytest.raises(RuntimeError, match='version does not match'):
        module.normalize_host_feed(feed, config, '8.3.19', {**status, 'version': '8.3.21'})


def test_stable_feed_does_not_automatically_downgrade_newer_endpoint():
    module = _load_update_client_module()
    name = 'pve-thin-client-usb-payload-latest.tar.gz'
    config = {'PVE_THIN_CLIENT_BEAGLE_MANAGER_URL': 'https://srv1.beagle-os.com/beagle-api'}
    feed = {'latest_version': '8.3.20', 'payload_filename': name,
            'payload_url': 'https://srv1.beagle-os.com/beagle-downloads/' + name,
            'payload_sha256': 'c' * 64, 'available': True, 'version_pin': ''}
    assert module.normalize_host_feed(feed, config, '8.3.21')['available'] is False
    assert module.normalize_host_feed(feed, config, '8.3.19')['available'] is True
    assert module.normalize_host_feed({**feed, 'version_pin': '8.3.20'}, config, '8.3.21')['available'] is True
    assert module.normalize_host_feed({**feed, 'latest_version': 'preview-build'}, config, '8.3.21')['available'] is True

@pytest.mark.parametrize("outcome", ["valid", "corrupt", "low_space", "different_boot", "pending_boot"])
def test_real_archive_stage_preserves_existing_boot_slots(tmp_path, monkeypatch, outcome):
    import hashlib
    import io
    import tarfile

    module = _load_update_client_module()
    live_dir = tmp_path / "live"
    for slot in ("a", "b"):
        (live_dir / slot).mkdir(parents=True)
        (live_dir / slot / "vmlinuz").write_bytes(slot.encode())
    (live_dir / "current").symlink_to("a")
    status = {"pending_reboot": outcome == "pending_boot"}
    monkeypatch.setattr(module, "live_medium", lambda: tmp_path)
    monkeypatch.setattr(module, "ensure_slot_layout", lambda *_, **_kw: (tmp_path, "a"))
    monkeypatch.setattr(module, "load_json", lambda *args: status)
    monkeypatch.setattr(module, "STAGED_MANIFEST_FILE", tmp_path / "manifest")
    monkeypatch.setattr(module, "PREVIOUS_MANIFEST_FILE", tmp_path / "previous")
    monkeypatch.setattr(module, "current_version", lambda *args: "1")
    monkeypatch.setattr(module, "running_slot", lambda: "b" if outcome == "different_boot" else "a")
    monkeypatch.setattr(module, "path_is_ram_backed", lambda _: False)
    monkeypatch.setattr(module, "free_bytes", lambda _: 0 if outcome == "low_space" else 10**10)
    monkeypatch.setattr(module, "update_status", lambda **changes: changes)
    images = {name: name.encode() for name in ("vmlinuz", "initrd.img", "filesystem.squashfs")}
    sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in images.items())
    if outcome == "corrupt":
        sums = ("0" * 64) + sums[64:]
    archive = tmp_path / "payload.tar.gz"
    with tarfile.open(archive, "w:gz") as payload:
        for name, data in {**images, "SHA256SUMS": sums.encode(), "unneeded": b"unused"}.items():
            entry = tarfile.TarInfo("dist/pve-thin-client-installer/live/" + name)
            entry.size = len(data)
            payload.addfile(entry, io.BytesIO(data))
    monkeypatch.setattr(module, "download_payload", lambda *_: (archive, "2"))
    feed = {"available": True, "latest_version": "2"}
    if outcome in {"valid", "pending_boot"}:
        result = module.stage_update(feed, {})
        if outcome == "valid":
            assert result["staged_slot"] == "b"
            assert (live_dir / "b" / "vmlinuz").read_bytes() == images["vmlinuz"]
            assert not (live_dir / "b" / "unneeded").exists()
        else:
            assert result == status
    else:
        with pytest.raises(RuntimeError, match={"low_space": "free space", "corrupt": "checksum", "different_boot": "booted slot"}[outcome]):
            module.stage_update(feed, {})
    if outcome != "valid":
        assert (live_dir / "b" / "vmlinuz").read_bytes() == b"b"
    assert (live_dir / "a" / "vmlinuz").read_bytes() == b"a"
    assert (live_dir / "current").readlink() == Path("a")
    assert not (live_dir / ".update-b").exists()


def test_throttled_update_resumes_only_the_same_verified_revision(tmp_path, monkeypatch):
    import hashlib
    module = _load_update_client_module()
    revision = b"new rolling payload"
    sha = hashlib.sha256(revision).hexdigest()
    filename = "pve-thin-client-usb-payload-latest.tar.gz"
    url = "https://srv1/beagle-downloads/" + filename
    version = "8.3.20"
    cache = tmp_path / version
    cache.mkdir()
    (cache / "payload.part").write_bytes(b"old revision")
    (cache / "partial-sha256").write_text("a" * 64)
    events = []
    def fetch(args, **kwargs):
        part = Path(args[args.index("-o") + 1])
        assert args[args.index("--limit-rate") + 1] == "512k"
        data = part.read_bytes() if part.exists() else b""
        events.append(data)
        if len(events) == 1:
            part.write_bytes(revision[:4])
            raise module.subprocess.CalledProcessError(28, ["curl"])
        if len(events) == 2:
            part.write_bytes(revision[:9])
            raise module.subprocess.CalledProcessError(56, ["curl"])
        part.write_bytes(data + revision[len(data):])
    monkeypatch.setattr(module, "CACHE_ROOT", tmp_path)
    monkeypatch.setattr(module, "is_idle_for_reboot", lambda: False)
    monkeypatch.setattr(module, "guard_volatile_download", lambda _: 0)
    monkeypatch.setattr(module.subprocess, "run", fetch)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    monkeypatch.setattr(module, "log", lambda *_: None)
    feed = {"latest_version": version, "payload_sha256": sha, "payload_url": url,
            "payload_filename": filename, "payload_size": len(revision)}
    config = {"PVE_THIN_CLIENT_BEAGLE_MANAGER_URL": "https://srv1/beagle-api"}
    path, _ = module.download_payload(feed, config)
    assert events == [b"", revision[:4], revision[:9]]
    assert path.read_bytes() == revision
    assert not (cache / "payload.part").exists()


@pytest.mark.parametrize("process", ["beagle-stream", "beagle-stream-c", "launch-session.sh"])
def test_endpoint_update_detects_active_session_even_without_launcher(monkeypatch, process):
    module = _load_update_client_module()

    def probe(args, **kwargs):
        assert args[0] == "pgrep"
        # Linux comm, as used by pgrep -x, holds at most 15 visible bytes.
        found = (args[1] == "-x" and args[2] == process and len(process) <= 15) or (
            args[1] == "-f" and process == "launch-session.sh"
        )
        return module.subprocess.CompletedProcess(args, 0 if found else 1)

    monkeypatch.setattr(module.subprocess, "run", probe)
    assert not module.is_idle_for_reboot()


@pytest.mark.parametrize(("exit_code", "idle"), [(1, True), (2, False), (3, False)])
def test_endpoint_update_requires_conclusive_idle_probe(monkeypatch, exit_code, idle):
    module = _load_update_client_module()
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda args, **kwargs: module.subprocess.CompletedProcess(args, exit_code),
    )
    assert module.is_idle_for_reboot() is idle


def test_endpoint_update_defers_reboot_when_probe_is_unavailable(monkeypatch):
    module = _load_update_client_module()

    def missing(*args, **kwargs):
        raise FileNotFoundError("pgrep")

    monkeypatch.setattr(module.subprocess, "run", missing)
    assert not module.is_idle_for_reboot()


def test_vfat_full_device_preserves_last_slot_pointer(tmp_path, monkeypatch):
    import errno

    module = _load_update_client_module()
    pointer = tmp_path / "current"
    pointer.write_text("a")
    real_write = Path.write_text

    def fat(*_args):
        raise OSError(errno.EPERM, "symlinks unsupported")

    def full(*_args, **_kw):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(module.os, "symlink", fat)
    monkeypatch.setattr(Path, "write_text", full)
    with pytest.raises(OSError, match="disk full"):
        module.atomic_symlink("b", pointer)
    assert module.linked_slot(pointer) == "a"
    monkeypatch.setattr(Path, "write_text", real_write)
    module.atomic_symlink("b", pointer)
    assert module.linked_slot(pointer) == "b"


@pytest.mark.parametrize("operation", ["apply", "rollback"])
@pytest.mark.parametrize("failure", ["slot", "menu"])
def test_failed_slot_switch_restores_previous_selection(tmp_path, monkeypatch, operation, failure):
    import json

    module = _load_update_client_module()
    pending = {"installed_slot": "a", "project_version": "1.1"} if operation == "rollback" else {}
    status = {"state": "staged", "staged_slot": "b", "previous_slot": "b"}
    pointer = tmp_path / "live/current"
    folder = pointer.parent / "b"
    folder.mkdir(parents=True)
    for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
        (folder / name).write_bytes(name.encode())
    new_manifest = module.build_manifest(folder, "1.2", "", slot="b", previous_version="1.1")
    module.atomic_symlink("a", pointer)
    if pending:
        module.write_pending_install_manifest(tmp_path, pending)
    monkeypatch.setattr(module, "boot_mode", lambda: "runtime")
    monkeypatch.setattr(module, "ensure_slot_layout", lambda *a, **kw: (tmp_path, "a"))
    monkeypatch.setattr(module, "running_slot", lambda: "a")
    monkeypatch.setattr(module, "read_install_manifest", lambda _: new_manifest if pending else {"installed_slot": "a"})
    monkeypatch.setattr(module, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(module, "STAGED_MANIFEST_FILE", tmp_path / "staged.json")
    module.STATUS_FILE.write_text(json.dumps(status))
    module.STAGED_MANIFEST_FILE.write_text(json.dumps(new_manifest))
    switch = module.atomic_symlink

    def select(target, link):
        if failure == "slot" and target == "b":
            raise OSError("slot write failed")
        switch(target, link)

    def fail_menu(*_a, **_kw):
        raise OSError("menu write failed")

    monkeypatch.setattr(module, "atomic_symlink", select)
    monkeypatch.setattr(module, "write_grub_cfg", fail_menu)
    with pytest.raises(OSError, match=f"{failure} write failed"):
        getattr(module, operation + "_update")({})
    assert module.linked_slot(pointer) == "a"
    assert module.read_pending_install_manifest(tmp_path) == pending
    assert module.load_json(module.STATUS_FILE, {}) == status


def test_real_curl_resumes_timed_out_download_from_disk(tmp_path, monkeypatch):
    """curl's internal --retry rewinds output to the offset at process start."""
    import hashlib
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    module = _load_update_client_module()
    data = bytes(range(256)) * 1024
    first = len(data) // 2
    requests = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            header = self.headers.get("Range")
            requests.append(header)
            offset = first if header == f"bytes={first}-" else 0
            self.send_response(206 if offset else 200)
            if offset:
                self.send_header("Content-Range", f"bytes {offset}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(data) - offset))
            self.end_headers()
            if len(requests) == 1:
                self.wfile.write(data[:first])
                self.wfile.flush()
                release.wait(10)
                return
            release.set()
            self.wfile.write(data[offset:])

        def log_message(self, *_args):
            pass

    real_run = module.subprocess.run
    name = "pve-thin-client-usb-payload-latest.tar.gz"
    url = f"https://srv1/beagle-downloads/{name}"
    feed = {"latest_version": "8.3.20", "payload_sha256": hashlib.sha256(data).hexdigest(),
            "payload_url": url, "payload_filename": name, "payload_size": len(data)}
    monkeypatch.setattr(module, "CACHE_ROOT", tmp_path)
    monkeypatch.setattr(module, "is_idle_for_reboot", lambda: True)
    monkeypatch.setattr(module, "guard_volatile_download", lambda _: 0)
    monkeypatch.setattr(module, "PAYLOAD_DOWNLOAD_MAX_TIME_SECONDS", 1)
    monkeypatch.setattr(module, "log", lambda *_: None)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        def loopback(args, **kw):
            assert args[-1] == url
            local = f"http://127.0.0.1:{server.server_port}/{name}"
            return real_run([*args[:-1], "--noproxy", "*", local], **kw)

        monkeypatch.setattr(module.subprocess, "run", loopback)
        monkeypatch.setattr(module.time, "sleep", lambda _: None)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            path, _ = module.download_payload(feed, {"PVE_THIN_CLIENT_BEAGLE_MANAGER_URL": "https://srv1/beagle-api"})
        finally:
            release.set()
            server.shutdown()
            thread.join(5)
    assert path.read_bytes() == data
    assert requests == [None, f"bytes={first}-"]


@pytest.mark.parametrize("code,http,attempts", [(28, "000", 5), (22, "503", 5), (22, "403", 1), (22, "416", 1), (60, "000", 1)])
def test_retry_budget_and_permanent_transfer_errors(tmp_path, monkeypatch, code, http, attempts):
    module = _load_update_client_module()
    filename = "pve-thin-client-usb-payload-latest.tar.gz"
    feed = {"latest_version": "8.3.20", "payload_sha256": "a" * 64, "payload_filename": filename,
            "payload_size": 1024, "payload_url": f"https://srv1/beagle-downloads/{filename}"}
    calls = []

    def interrupted(args, **kw):
        assert "--retry" not in args
        path = Path(args[args.index("-o") + 1])
        calls.append(path)
        path.write_bytes(b"partial")
        raise module.subprocess.CalledProcessError(code, args, output=http)

    monkeypatch.setattr(module, "CACHE_ROOT", tmp_path)
    monkeypatch.setattr(module, "is_idle_for_reboot", lambda: True)
    monkeypatch.setattr(module, "guard_volatile_download", lambda _: 0)
    monkeypatch.setattr(module.subprocess, "run", interrupted)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    monkeypatch.setattr(module, "log", lambda *_: None)
    error = module.UpdateDeferred if http == "416" else RuntimeError if code == 28 else module.subprocess.CalledProcessError
    with pytest.raises(error):
        module.download_payload(feed, {"PVE_THIN_CLIENT_BEAGLE_MANAGER_URL": "https://srv1/beagle-api"})
    assert len(calls) == attempts
    assert calls[-1].exists() == (http != "416")
    assert not calls[-1].with_name("payload.tar.gz").exists()


@pytest.fixture
def ab_medium(tmp_path, monkeypatch):
    client = _load_update_client_module()
    root = client.persistent_state_dir(tmp_path) / "update"
    root.mkdir(parents=True)
    monkeypatch.setattr(client, "boot_mode", lambda: "runtime")
    monkeypatch.setattr(client, "ensure_dirs", lambda: None)
    monkeypatch.setattr(client, "live_medium", lambda: tmp_path)
    monkeypatch.setattr(client, "ensure_medium_writable", lambda *_: None)
    monkeypatch.setattr(client, "root_uuid_for_medium", lambda _: "DEAD-BEEF")
    monkeypatch.setattr(client, "running_slot", lambda: "a")
    monkeypatch.setattr(client, "running_build_version", lambda: "8.3.20")
    monkeypatch.setattr(client, "STATUS_FILE", root / "status.json")
    monkeypatch.setattr(client, "STAGED_MANIFEST_FILE", root / "staged-manifest.json")
    monkeypatch.setattr(client, "PREVIOUS_MANIFEST_FILE", root / "install-manifest.previous.json")
    monkeypatch.setattr(client.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(client, "INSTALL_CONFIG_DIR", tmp_path / "config")
    for slot in ("a", "b"):
        folder = tmp_path / "live" / slot
        folder.mkdir(parents=True)
        for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
            (folder / name).write_bytes((name + slot).encode())
    client.atomic_symlink("a", tmp_path / "live" / "current")
    return client


def test_repair_legacy_windows_rollback_preserves_previous_manifest(ab_medium, tmp_path):
    c = ab_medium
    a = c.build_manifest(tmp_path / "live/a", "unknown", "", slot="a", previous_version="")
    b = c.build_manifest(tmp_path / "live/b", "8.3.21", "", slot="b", previous_version="8.3.20")
    c.write_install_manifest(tmp_path, b)
    c.write_install_manifest(tmp_path, a)
    c.update_status(state="current", current_slot="a", current_version="unknown", previous_slot="a")
    original = c.PREVIOUS_MANIFEST_FILE.read_bytes()
    for _ in range(2):
        result = c.confirm_boot({})
        assert (result["current_version"], result["current_slot"]) == ("8.3.20", "a")
        assert (result["previous_version"], result["previous_slot"]) == ("8.3.21", "b")
        assert c.read_install_manifest(tmp_path)["project_version"] == "8.3.20"
        assert c.PREVIOUS_MANIFEST_FILE.read_bytes() == original
    assert c.rollback_update({})["next_slot"] == "b"


def test_update_then_confirmed_rollback_swaps_slots_and_versions(ab_medium, tmp_path, monkeypatch):
    c = ab_medium
    a = c.build_manifest(tmp_path / "live/a", "8.3.20", "", slot="a", previous_version="")
    b = c.build_manifest(tmp_path / "live/b", "8.3.21", "", slot="b", previous_version="8.3.20")
    c.write_install_manifest(tmp_path, a)
    c.update_status(state="staged", staged_slot="b", staged_version="8.3.21", current_version="8.3.20")
    c.write_json_atomic(c.STAGED_MANIFEST_FILE, b)
    assert c.apply_update({})["next_slot"] == "b"
    with pytest.raises(RuntimeError, match="not booted"):
        c.confirm_boot({})
    assert c.read_install_manifest(tmp_path) == a
    monkeypatch.setattr(c, "running_slot", lambda: "b")
    result = c.confirm_boot({})
    assert (result["current_slot"], result["previous_slot"]) == ("b", "a")
    assert result["current_version"] == "8.3.21"
    assert c.rollback_update({})["next_slot"] == "a"
    monkeypatch.setattr(c, "running_slot", lambda: "a")
    result = c.confirm_boot({})
    assert (result["current_slot"], result["previous_slot"]) == ("a", "b")
    assert (result["current_version"], result["previous_version"]) == ("8.3.20", "8.3.21")
    assert not result["pending_confirm"] and not result["pending_reboot"]
    assert c.read_install_manifest(tmp_path) == a
    assert c.load_json(c.PREVIOUS_MANIFEST_FILE, {}) == b


@pytest.mark.parametrize("operation", ["apply", "rollback"])
@pytest.mark.parametrize("damage", ["vmlinuz", "initrd.img", "filesystem.squashfs", "link", "missing_hash", "missing_image"])
def test_never_select_a_slot_whose_images_changed(ab_medium, tmp_path, operation, damage):
    c = ab_medium
    a = c.build_manifest(tmp_path / "live/a", "1.1", "", slot="a", previous_version="")
    folder = tmp_path / "live/b"
    b = c.build_manifest(folder, "1.2", "", slot="b", previous_version="1.1")
    if damage == "missing_hash":
        del b["initrd_sha256"]
    elif damage == "missing_image":
        (folder / "initrd.img").unlink()
    elif damage == "link":
        original = folder / "vmlinuz"
        original.rename(tmp_path / "kernel")
        original.symlink_to(tmp_path / "kernel")
    else:
        (folder / damage).write_bytes(b"unexpected content")
    c.write_install_manifest(tmp_path, b)
    c.write_install_manifest(tmp_path, a)
    c.write_json_atomic(c.STAGED_MANIFEST_FILE, b)
    status = c.update_status(state="staged" if operation == "apply" else "current", staged_slot="b", previous_slot="b")
    with pytest.raises(RuntimeError, match="checksum|asset"):
        getattr(c, operation + "_update")({})
    assert c.read_install_manifest(tmp_path) == a
    assert c.read_pending_install_manifest(tmp_path) == {}
    assert c.linked_slot(tmp_path / "live/current") == "a"
    assert c.load_json(c.STATUS_FILE, {}) == status
    assert not (tmp_path / "boot/grub/grub.cfg").exists()


@pytest.mark.parametrize("cancel", [True, False])
def test_first_live_update_keeps_a_rollback_target_after_slot_migration(ab_medium, tmp_path, monkeypatch, cancel):
    c = ab_medium
    b = c.build_manifest(tmp_path / "live/b", "8.3.21", "", slot="b", previous_version="8.3.20")
    c.update_status(state="staged", staged_slot="b", current_version="8.3.20")
    c.write_json_atomic(c.STAGED_MANIFEST_FILE, b)
    # First update on a Live stick. The writer has no installed manifest.
    monkeypatch.setattr(c, "running_slot", lambda: "")
    assert c.apply_update({})["next_slot"] == "b"
    a = c.read_install_manifest(tmp_path)
    assert a["project_version"] == "8.3.20" and a["installed_slot"] == "a"
    assert a["vmlinuz_sha256"] == c.sha256sum(tmp_path / "live/a/vmlinuz")
    if not cancel:
        monkeypatch.setattr(c, "running_slot", lambda: "b")
        assert c.confirm_boot({})["previous_slot"] == "a"
    assert c.rollback_update({})["next_slot"] == "a"
    monkeypatch.setattr(c, "running_slot", lambda: "a")
    confirmed = c.confirm_boot({})
    assert confirmed["current_version"] == "8.3.20"
    assert confirmed["previous_slot"] == ("" if cancel else "b")
    assert c.read_install_manifest(tmp_path) == a


def test_reusing_the_inactive_slot_retires_its_old_rollback_manifest(ab_medium, tmp_path, monkeypatch):
    c = ab_medium
    c.write_install_manifest(tmp_path, c.build_manifest(tmp_path / "live/b", "1", "", slot="b", previous_version=""))
    c.write_install_manifest(tmp_path, c.build_manifest(tmp_path / "live/a", "2", "", slot="a", previous_version="1"))
    assert c.confirm_boot({})["previous_slot"] == "b"

    def extract(_archive, path):
        for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
            (path / name).write_bytes(b"new")
        return {p.name: c.sha256sum(p) for p in path.iterdir()}

    monkeypatch.setattr(c, "download_payload", lambda *args: (None, "3"))
    monkeypatch.setattr(c, "path_is_ram_backed", lambda _: False)
    monkeypatch.setattr(c, "unpack_slot_assets", extract)
    staged = c.stage_update({"latest_version": "3", "available": True}, {})
    assert staged["previous_slot"] == staged["previous_version"] == ""
    assert not c.PREVIOUS_MANIFEST_FILE.exists()
    assert not (c.persistent_state_dir(tmp_path) / "install-manifest.previous.json").exists()
    with pytest.raises(RuntimeError, match="no rollback"):
        c.rollback_update({})
    assert c.apply_update({})["next_slot"] == "b"
    assert c.rollback_update({})["next_slot"] == "a"
    assert c.confirm_boot({})["previous_slot"] == ""


def test_manual_boot_cannot_confirm_or_overwrite_a_different_selected_slot(ab_medium, tmp_path, monkeypatch):
    c = ab_medium
    monkeypatch.setattr(c, "running_slot", lambda: "b")
    b = c.build_manifest(tmp_path / "live/b", "2", "", slot="b", previous_version="1")
    c.write_json_atomic(c.STAGED_MANIFEST_FILE, b)
    status = c.update_status(state="staged", staged_slot="b", current_slot="a")
    for action in (c.confirm_boot, c.apply_update):
        with pytest.raises(RuntimeError, match="booted slot"):
            action({})
    assert c.load_json(c.STATUS_FILE, {}) == status
    assert c.linked_slot(tmp_path / "live/current") == "a"


def test_guest_actions_on_a_self_signed_host_require_the_provisioned_pin(tmp_path, monkeypatch):
    import base64
    import hashlib
    import json
    import ssl
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    guest = _load_guest_updater_module()
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
                   check=True, capture_output=True)
    public = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"])
    pin = "sha256//" + base64.b64encode(hashlib.sha256(public).digest()).decode()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.headers.get("Authorization"), json.loads(data)))
            response = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *_):
            pass

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    real_run = subprocess.run

    def inspect_args(argv, **kwargs):
        assert all("test-credential" not in arg for arg in argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(guest.subprocess, "run", inspect_args)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f"https://127.0.0.1:{server.server_port}/check-in"
        config = {"BEAGLE_ENDPOINT_TOKEN": "test-credential", "BEAGLE_MANAGER_ALLOW_INSECURE_TLS": "1"}
        try:
            with pytest.raises(RuntimeError, match="exit 60"):
                guest.curl_json(config, "POST", url)
            config["BEAGLE_MANAGER_PINNED_PUBKEY"] = "sha256//" + base64.b64encode(bytes(32)).decode()
            with pytest.raises(RuntimeError, match="exit 90"):
                guest.curl_json(config, "POST", url)
            config["BEAGLE_MANAGER_PINNED_PUBKEY"] = pin
            with pytest.raises(RuntimeError, match="exit 60"):
                guest.curl_json({**config, "BEAGLE_MANAGER_ALLOW_INSECURE_TLS": "0"}, "POST", url)
            assert requests == []
            assert guest.curl_json(config, "POST", url, {"vmid": 299}) == {"ok": True}
            assert requests == [("Bearer test-credential", {"vmid": 299})]
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_desktop_update_action_poll_does_not_replace_an_os_update_failure(tmp_path, monkeypatch):
    agent = _load_guest_updater_module()
    monkeypatch.setattr(agent, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(agent, "VERSION_FILE", tmp_path / "version")
    monkeypatch.setattr(agent, "load_env", lambda *args: {"BEAGLE_GUEST_VERSION": "8.3.20"})
    monkeypatch.setattr(agent, "check_in", lambda _: {})
    monkeypatch.setattr(sys, "argv", ["guest-updater", "poll-actions"])
    agent.status_payload({}, state="error", last_error="profile failed")
    monkeypatch.setattr(agent, "pull_actions", lambda _: (_ for _ in ()).throw(RuntimeError("connection closed")))
    assert agent.main() == 1
    failure = agent.load_json(agent.STATUS_FILE, {})
    assert failure["last_error"] == "profile failed"
    assert failure["last_action_poll_error"] == "connection closed"
    monkeypatch.setattr(agent, "pull_actions", lambda _: [])
    assert agent.main() == 0
    restored = agent.load_json(agent.STATUS_FILE, {})
    assert restored["state"] == "error" and restored["last_error"] == "profile failed"
    assert restored["last_action_poll_at"] and not restored["last_action_poll_error"]


def test_desktop_update_keeps_concurrent_status_and_poll_writes(tmp_path, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    agent = _load_guest_updater_module()
    monkeypatch.setattr(agent, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(agent, "VERSION_FILE", tmp_path / "version")
    original_load = agent.load_json

    def slow_load(*args):
        data = original_load(*args)
        time.sleep(0.01)
        return data

    monkeypatch.setattr(agent, "load_json", slow_load)
    with ThreadPoolExecutor(max_workers=8) as pool:
        writers = [pool.submit(agent.status_payload, {"BEAGLE_GUEST_VERSION": "8.3.20"}, **{f"field{n}": n})
                   for n in range(12)]
        for writer in writers:
            writer.result(timeout=3)
    status = original_load(agent.STATUS_FILE, {})
    assert all(status.get(f"field{n}") == n for n in range(12))
    assert status["current_version"] == "8.3.20"
    assert not list(tmp_path.glob("*.tmp"))
