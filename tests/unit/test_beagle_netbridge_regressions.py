from __future__ import annotations

import json
import sys
import tempfile
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
NETBRIDGE_DIR = ROOT / "beagle-host" / "netbridge"
AGENT = NETBRIDGE_DIR / "beagle-netbridge-agent"
CLIENT = NETBRIDGE_DIR / "beagle-netbridge-client"
TRAY = NETBRIDGE_DIR / "beagle-netbridge-tray"
TRAY_DESKTOP = NETBRIDGE_DIR / "beagle-netbridge-tray.desktop"
TRAY_ICON = NETBRIDGE_DIR / "beagle-netbridge-tray.png"
THINCLIENT_ADMIN = NETBRIDGE_DIR / "beagle-thinclient-admin"
THINCLIENT_ADMIN_DESKTOP = NETBRIDGE_DIR / "beagle-thinclient-admin.desktop"
AGENT_UNIT = NETBRIDGE_DIR / "beagle-netbridge-agent.service"
CLIENT_UNIT = NETBRIDGE_DIR / "beagle-netbridge-client.service"
FIRSTBOOT_TEMPLATE = ROOT / "beagle-host" / "templates" / "ubuntu-beagle" / "firstboot-provision.sh.tpl"
TC_AGENT = (
    ROOT
    / "thin-client-assistant"
    / "live-build"
    / "config"
    / "includes.chroot"
    / "usr"
    / "local"
    / "bin"
    / "beagle-netbridge-agent"
)
TC_AGENT_UNIT = (
    ROOT
    / "thin-client-assistant"
    / "live-build"
    / "config"
    / "includes.chroot"
    / "etc"
    / "systemd"
    / "system"
    / "beagle-netbridge-agent.service"
)
TC_ENABLE_HOOK = (
    ROOT
    / "thin-client-assistant"
    / "live-build"
    / "config"
    / "hooks"
    / "live"
    / "010-enable-services.hook.chroot"
)


def test_netbridge_assets_exist() -> None:
    for path in (AGENT, CLIENT, AGENT_UNIT, CLIENT_UNIT, THINCLIENT_ADMIN, THINCLIENT_ADMIN_DESKTOP):
        assert path.is_file(), f"missing {path}"


def test_agent_discovers_printer_services_and_serves_catalog() -> None:
    script = AGENT.read_text(encoding="utf-8")

    # Printer service types we bridge.
    for service in ("_ipp._tcp.local.", "_ipps._tcp.local.",
                    "_pdl-datastream._tcp.local.", "_printer._tcp.local."):
        assert service in script

    # DNS record parsing must carry absolute offsets so compressed PTR/SRV
    # target names resolve correctly.
    assert "for name, rtype, rdata, rdata_offset in _parse_records(data):" in script
    assert "_read_name(data, rdata_offset)" in script
    assert "_read_name(data, rdata_offset + 6)" in script

    # Catalog control port and proxy behaviour.
    assert "CONTROL_PORT = int(os.environ.get(\"BEAGLE_NETBRIDGE_CONTROL_PORT\", \"47100\"))" in script
    assert "def serve_catalog(self)" in script
    assert "def detect_bind_host()" in script
    assert "10.88." in script  # binds to the WireGuard mesh address


def test_client_wires_printers_into_cups_over_tunnel() -> None:
    script = CLIENT.read_text(encoding="utf-8")

    assert "10.88.1.1:47100" not in script
    assert 'MANAGED_PREFIX = "beagle-net-"' in script
    # Prefer driverless IPP Everywhere, fall back to a raw JetDirect socket.
    assert '"-m", "everywhere"' in script
    assert 'f"socket://{agent_host}:{raw[\'proxy_port\']}"' in script
    assert "def reconcile_printers(" in script
    assert "def remove_stale_queues(" in script


def test_firstboot_installs_netbridge_client_by_default() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")

    assert "install_beagle_netbridge_client() {" in script
    # Called in the main provisioning flow alongside the other bridges.
    assert "install_thinclient_microphone_bridge\n  install_beagle_netbridge_client" in script
    # CUPS tooling is pulled in so lpadmin/lpstat exist.
    assert "cups cups-client cups-ipp-utils" in script
    # Default agent endpoint config is written.
    assert "BEAGLE_NETBRIDGE_MANAGED=1\nBEAGLE_NETBRIDGE_AGENTS=\n" in script
    assert "/usr/local/bin/beagle-netbridge-client" in script
    assert "systemctl enable --now beagle-netbridge-client.service" in script


def test_thin_client_image_ships_and_enables_agent() -> None:
    assert TC_AGENT.is_file()
    assert TC_AGENT_UNIT.is_file()
    hook = TC_ENABLE_HOOK.read_text(encoding="utf-8")
    assert "enable_if_present beagle-netbridge-agent.service" in hook


def _load(path: Path, name: str) -> ModuleType:
    # The scripts have no .py suffix; load them explicitly for functional tests.
    loader = SourceFileLoader(name, str(path))
    spec = spec_from_loader(name, loader)
    assert spec is not None
    module = module_from_spec(spec)
    with patch.dict(sys.modules, {name: module}):
        loader.exec_module(module)
    return module


def test_agent_control_protocol_supports_manage_ops() -> None:
    script = AGENT.read_text(encoding="utf-8")

    # The control port understands the manager verbs in addition to "catalog".
    for op in (
        "rescan",
        "add_static",
        "remove_static",
        "list_static",
        "status",
        "set_stream_profile",
        "service_action",
        "usb_bind",
        "usb_unbind",
        "thinclient_update",
        "thinclient_power",
        "restart",
    ):
        assert f'op == "{op}"' in script
    assert "def _dispatch(self, request: dict)" in script
    # Manual devices are persisted so they survive an agent restart.
    assert "static-devices.json" in script
    assert "def _load_static_devices(self)" in script
    assert "def _save_static_devices(self)" in script
    # The manual flag must survive reconcile so the manager can offer removal.
    assert '"manual": bool(device.get("manual", False))' in script
    # On-demand rescans wake the discovery loop instead of waiting the interval.
    assert "self._rescan = threading.Event()" in script
    assert "self._rescan.wait(DISCOVERY_INTERVAL)" in script


def test_agent_exposes_thinclient_inventory_and_stream_profiles() -> None:
    script = AGENT.read_text(encoding="utf-8")

    for snippet in (
        "def _thinclient_status()",
        "def _list_usb_devices()",
        "def _list_video_devices()",
        "def _list_audio_capture_devices()",
        "def _list_network_interfaces()",
        "def _thinclient_update_status()",
        "def thinclient_update_action(self",
        "def power_action(self",
        "THINCLIENT_UPDATE_CLIENT",
        "STREAM_PRESETS",
        "lan-ultra",
        "survival",
        "BEAGLE_NETBRIDGE_STREAM_PROFILE",
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET",
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE",
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_CODEC",
        "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG",
    ):
        assert snippet in script
        assert snippet in TC_AGENT.read_text(encoding="utf-8")


def test_agent_writes_stream_profile_override_safely() -> None:
    agent = _load(AGENT, "beagle_netbridge_agent_stream_profile")
    with tempfile.TemporaryDirectory() as tmp:
        agent.STREAM_PROFILE_FILE = str(Path(tmp) / "stream-profile.env")
        result = agent._write_stream_profile({"profile": "economy"})
        assert result["ok"] is True
        written = Path(agent.STREAM_PROFILE_FILE).read_text(encoding="utf-8")
        status = agent._stream_profile_status()

    assert "export BEAGLE_NETBRIDGE_STREAM_PROFILE=economy" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET=economy" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION=1280x720" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=30" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=10000" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_CODEC=H.264" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_DECODER=software" in written
    assert "export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG=stereo" in written
    assert status["profile"] == "economy"
    assert agent._write_stream_profile({"profile": "unknown"})["ok"] is False
    assert agent._write_stream_profile({"profile": "custom", "fps": "60\nbad"})["ok"] is False


def test_agent_validates_manual_device_input() -> None:
    agent = _load(AGENT, "beagle_netbridge_agent")

    good = agent.Agent._make_static_device(
        {"address": "192.168.50.20", "port": 9100, "name": "Test"})
    assert good is not None
    assert good["manual"] is True
    assert good["id"] == "static-192-168-50-20-9100"
    assert good["services"] == {"raw": {"device_port": 9100}}

    ipp = agent.Agent._make_static_device(
        {"address": "printer.local", "port": 631, "rp": "/ipp/print"})
    assert ipp is not None
    assert ipp["services"]["ipp"]["rp"] == "ipp/print"

    # Reject hostile / malformed input (command-injection style addresses, bad ports).
    assert agent.Agent._make_static_device({"address": "bad addr; rm -rf /"}) is None
    assert agent.Agent._make_static_device({"address": ""}) is None
    assert agent.Agent._make_static_device({"address": "1.2.3.4", "port": 0}) is None
    assert agent.Agent._make_static_device({"address": "1.2.3.4", "port": 70000}) is None


def test_agent_persists_static_devices_round_trip() -> None:
    agent = _load(AGENT, "beagle_netbridge_agent_persist")
    with tempfile.TemporaryDirectory() as tmp:
        agent.STATE_DIR = tmp
        agent.STATIC_FILE = str(Path(tmp) / "static-devices.json")
        inst = agent.Agent.__new__(agent.Agent)
        import threading
        inst.lock = threading.Lock()
        inst.static_devices = [agent.Agent._make_static_device(
            {"address": "10.0.0.9", "port": 9100, "name": "Saved"})]
        inst._save_static_devices()
        restored = inst._load_static_devices()
    assert len(restored) == 1
    assert restored[0]["address"] == "10.0.0.9"
    assert restored[0]["manual"] is True


def test_tray_assets_exist_and_compile() -> None:
    assert TRAY.is_file()
    assert TRAY_DESKTOP.is_file()
    assert TRAY_ICON.is_file()
    import py_compile
    py_compile.compile(str(TRAY), doraise=True)


def test_tray_control_client_and_queue_naming() -> None:
    tray = _load(TRAY, "beagle_netbridge_tray")
    client = _load(CLIENT, "beagle_netbridge_client")

    device = {"name": "HP DeskJet 2700 series [0FC280]", "id": "192-168-178-35"}
    # The tray must compute identical CUPS queue names to the client so it can
    # tell which discovered device maps onto which queue.
    assert tray.queue_name(device) == client._queue_name(device)
    assert tray.queue_name(device) == "beagle-net-hp-deskjet-2700-series-0fc280"

    # Endpoint parsing honours the env override and falls back to the mesh agent.
    assert tray.agent_endpoints({}) == []
    assert tray.agent_endpoints({"BEAGLE_NETBRIDGE_AGENTS": ""}) == []
    assert tray.agent_endpoints({"BEAGLE_NETBRIDGE_AGENTS": "host:5000"}) == [("host", 5000)]

    # NetBridgeControl issues the right verbs without touching the network.
    control = tray.NetBridgeControl([("127.0.0.1", 1)])
    captured: list[dict] = []
    control.request = lambda op="catalog", **kw: captured.append({"op": op, **kw}) or {"ok": True}
    control.rescan()
    control.add_static(address="1.2.3.4", port=9100, name="x")
    control.remove_static("static-1-2-3-4-9100")
    control.restart_agent()
    control.status()
    control.set_stream_profile("balanced")
    control.service_action("stream", "restart")
    control.set_custom_stream_profile({"fps": "60", "bitrate": "32000"})
    control.thinclient_update("scan")
    control.thinclient_power("reboot")
    control.usb_bind("1-2")
    control.usb_unbind("1-2")
    ops = [c["op"] for c in captured]
    assert ops == [
        "rescan",
        "add_static",
        "remove_static",
        "restart",
        "status",
        "set_stream_profile",
        "service_action",
        "set_stream_profile",
        "thinclient_update",
        "thinclient_power",
        "usb_bind",
        "usb_unbind",
    ]
    assert captured[1]["address"] == "1.2.3.4"
    assert captured[2]["id"] == "static-1-2-3-4-9100"
    assert captured[5]["profile"] == "balanced"
    assert captured[6]["service"] == "stream"
    assert captured[7]["profile"] == "custom"
    assert captured[7]["fps"] == "60"
    assert captured[8]["action"] == "scan"
    assert captured[9]["action"] == "reboot"
    assert captured[10]["busid"] == "1-2"


def test_microphone_bridge_is_reserved_only_for_local_capture_devices() -> None:
    admin = _load(THINCLIENT_ADMIN, "beagle_admin_audio")
    mic = {"busid": "1-2.1.2", "reserved_for": "microphone_bridge"}
    assert admin.uses_microphone_bridge(mic)
    assert admin.usb_status(mic) == "Mikrofon · Audiotunnel"
    assert admin.usb_status({"busid": "1-2.1.2"}) == "frei"
    for field in ("bound", "exported"):
        exported = {**mic, field: True}
        assert not admin.uses_microphone_bridge(exported)
        assert admin.usb_status(exported) == "freigegeben"


def test_tray_uses_system_tray_and_manager_actions() -> None:
    script = TRAY.read_text(encoding="utf-8")
    assert "QSystemTrayIcon" in script
    assert "def action_add(self)" in script
    assert "def action_remove(self" in script
    assert "def action_rescan(self)" in script
    assert "def action_restart_agent(self)" in script
    assert "Agent neu starten" in script
    assert "Update Center" in script
    assert "Nach Updates suchen" in script
    assert "Updates installieren" in script
    assert "Desktop-Profil erneuern" in script
    assert "def guest_update_snapshot()" in script
    assert "def run_guest_updater(" in script
    assert "CONTROL_STATUS_TIMEOUT" in script
    assert "CONTROL_LONG_ACTION_TIMEOUT" in script
    assert "def action_update_scan(self)" in script
    assert "def action_update_apply(self)" in script
    assert "def action_desktop_profile_refresh(self)" in script
    assert "Thinclient verwalten" in script
    assert "Streamqualität" in script
    assert "def action_set_stream_profile(self" in script
    assert "def action_service(self" in script
    assert "def action_usb(self" in script
    assert "USB Geräte" in script
    assert "Mikrofon & Webcam" in script
    assert "Netzwerk" in script
    assert "ICON_PATHS = (" in script
    assert "WALLPAPER_ICON_SOURCES = (" in script
    assert "beagle-cyberpunk-wallpaper.png" in script
    assert "Crop the Beagle head/visor" in script
    assert script.index("WALLPAPER_ICON_SOURCES") < script.index('QtGui.QIcon.fromTheme("printer")')
    assert "Icon=beagle-netbridge-tray" in TRAY_DESKTOP.read_text(encoding="utf-8")
    assert "def action_test_print(self" in script
    # Headless verification entrypoint for provisioning checks.
    assert "def selftest()" in script
    assert "--selftest" in script
    # Keep a strong Python reference to the manager; otherwise PyQt action
    # slots can be garbage-collected while the visible DBus menu remains stale.
    assert "manager = TrayManager(app)" in script
    assert "app.setProperty(\"beagleNetBridgeTrayManager\", manager)" in script
    # Menu updates must not race user clicks; defer rebuild while menu is open.
    assert "self.menu.aboutToShow.connect(self._on_menu_show)" in script
    assert "self.menu.aboutToHide.connect(self._on_menu_hide)" in script
    assert "self._menu_open = True" in script
    assert "if self._menu_open:" in script
    assert "self._pending_data" in script
    assert "Thinclient Verwaltung öffnen" in script
    assert "def action_open_admin(self)" in script
    assert "TRAY_WAIT_TIMEOUT_SECONDS" in script
    assert "def wait_for_system_tray(app, tray_class)" in script
    assert "beagle-netbridge-tray: waiting for system tray" in script
    assert "no system tray available after wait" in script


def test_thinclient_admin_app_exists_and_covers_full_management_center() -> None:
    assert THINCLIENT_ADMIN.is_file()
    import py_compile
    py_compile.compile(str(THINCLIENT_ADMIN), doraise=True)
    script = THINCLIENT_ADMIN.read_text(encoding="utf-8")
    for snippet in (
        "Updates",
        "Manuelles LAN-Gerät",
        "Für VM freigeben",
        "VM neu starten",
        "Thinclient neu starten",
        "Streamprofil setzen",
        "Custom-Profil",
        "Custom-Profil anwenden",
        "InfoCard",
        "StatusPill",
        "agent_status: ok",
        "USB/AV",
        "Geräte",
        "Diagnose",
        "def thinclient_update_action(self",
        "def vm_power_action(self",
        "def thinclient_power_action(self",
        "def set_selected_stream_profile(self",
        "reboot_target_label",
    ):
        assert snippet in script
    desktop = THINCLIENT_ADMIN_DESKTOP.read_text(encoding="utf-8")
    assert "Exec=/usr/local/bin/beagle-thinclient-admin" in desktop


def test_agent_service_grants_state_directory() -> None:
    # The agent persists manual devices under /var/lib/beagle/netbridge, which
    # ProtectSystem=strict would otherwise make read-only.
    for unit in (AGENT_UNIT, TC_AGENT_UNIT):
        text = unit.read_text(encoding="utf-8")
        assert "StateDirectory=beagle/netbridge beagle-os" in text
        assert "CacheDirectory=beagle-os" in text
        assert "LogsDirectory=beagle-os" in text
        assert "ConditionKernelCommandLine=!pve_thin_client.mode=installer" in text
        assert "ProtectSystem=strict" in text
        assert "ReadWritePaths=/var/lib/beagle-os /var/cache/beagle-os /var/log/beagle-os" in text
        assert "RuntimeDirectory=beagle-os" in text
        assert "RuntimeDirectoryPreserve=yes" in text
        assert "/run/beagle-os" in next(line for line in text.splitlines() if line.startswith("ReadWritePaths="))
        assert "-/run/live/medium" in text
        assert "-/lib/live/mount/medium" in text


def test_firstboot_installs_tray_manager() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")
    # PyQt5 powers the tray; it is installed alongside the CUPS tooling.
    assert "python3-pyqt5" in script
    assert "python3-cups" in script
    assert "BEAGLE_NETBRIDGE_TRAY_B64" in script
    assert "BEAGLE_THINCLIENT_ADMIN_B64" in script
    assert "BEAGLE_THINCLIENT_ADMIN_DESKTOP_B64" in script
    assert 'base64 -d > /usr/local/bin/beagle-netbridge-tray' in script
    assert 'base64 -d > /usr/local/bin/beagle-thinclient-admin' in script
    assert 'base64 -d > /usr/local/share/applications/beagle-thinclient-admin.desktop' in script
    assert "/usr/local/bin/beagle-netbridge-tray" in script
    assert "/usr/local/bin/beagle-thinclient-admin" in script
    assert "/etc/sudoers.d/beagle-guest-updater" in script
    assert "beagle-guest-updater apply --reboot" in script
    assert "beagle-guest-updater desktop-profile-refresh --force" in script
    assert "beagle-guest-updater reboot" in script
    assert "beagle-guest-updater shutdown" in script
    # Autostart entry so the manager appears in the user's Plasma session.
    assert "/etc/xdg/autostart/beagle-netbridge-tray.desktop" in script
    assert "Exec=/usr/local/bin/beagle-netbridge-tray" in script
    # The drop-in must match the escaped name of the generated XDG user unit.
    unit_id = TRAY_DESKTOP.stem.replace("-", r"\x2d")
    assert f"tray_dropin='/etc/systemd/user/app-{unit_id}@autostart.service.d'" in script
    policy = script.split('cat > "$tray_dropin/50-beagle-recovery.conf"', 1)[1].split("\nEOF\n", 1)[0]
    assert "[Service]\nRestart=on-failure\n" in policy


def test_firstboot_embedded_tray_is_non_blocking() -> None:
    script = FIRSTBOOT_TEMPLATE.read_text(encoding="utf-8")
    # The embedded tray copy must match the non-blocking design: no blocking
    # refresh from menu.aboutToShow; network/CUPS I/O runs on worker threads.
    assert "import threading" in script
    assert "dataReady = QtCore.pyqtSignal(object, object)" in script
    assert "threading.Thread(target=self._refresh_worker, daemon=True).start()" in script
    assert "def _run_action(self, op) -> None:" in script
    assert "self.menu.aboutToShow.connect(self.refresh)" not in script
    assert "self.menu.aboutToShow.connect(self._on_menu_show)" in script
    assert "self.menu.aboutToHide.connect(self._on_menu_hide)" in script
    assert "if self._menu_open:" in script
    assert "manager = TrayManager(app)" in script
    assert "app.setProperty(\"beagleNetBridgeTrayManager\", manager)" in script
    assert "Thinclient verwalten" in script
    assert "Streamqualität" in script
    assert "def action_set_stream_profile(self" in script
    assert "WALLPAPER_ICON_SOURCES = (" in script
    assert "QImage()" in script
    assert "beagle-netbridge-tray.png" in script
    assert "gtk-update-icon-cache" in script
    assert "Icon=beagle-netbridge-tray" in script
    assert "TRAY_WAIT_TIMEOUT_SECONDS" in script
    assert "def wait_for_system_tray(app, tray_class)" in script
    assert "no system tray available after wait" in script


def test_vm_restores_printer_only_on_its_configured_agent(tmp_path, monkeypatch) -> None:
    client = _load(CLIENT, "netbridge_pinned_printer_client")
    config = tmp_path / "printers.json"
    device = {"address": "192.168.1.5", "name": "Office"}
    config.write_text(json.dumps({"10.88.1.1:47100": [device]}))
    monkeypatch.setattr(client, "PINNED_PRINTERS_FILE", str(config))
    calls = []
    restored = {"ok": True, "devices": [{**device, "manual": True,
                                         "services": {"ipp": {"rp": "ipp/print"}}}]}

    def send(host, port, request):
        calls.append((host, port, request))
        return restored

    monkeypatch.setattr(client, "fetch_catalog", send)
    empty = {"devices": []}
    assert client.restore_pinned_printers("10.88.1.2", 47100, empty) == empty
    assert client.restore_pinned_printers("10.88.1.1", 47100, empty) == restored
    assert client.restore_pinned_printers("10.88.1.1", 47100, restored) == restored
    assert calls == [("10.88.1.1", 47100, {**device, "op": "add_static", "port": 631, "rp": "ipp/print"})]

def test_local_quality_survives_managed_profile_refresh(tmp_path) -> None:
    agent = _load(AGENT, "beagle_netbridge_local_profile")
    managed = tmp_path / "stream-profile.env"
    agent.MANAGED_STREAM_PROFILE = str(managed)
    agent.STREAM_PROFILE_FILE = str(tmp_path / "stream-local-profile.env")
    assert agent._write_stream_profile({"profile": "smooth"})["ok"]
    managed.write_text("export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=30\n")
    assert agent._stream_profile_status()["values"]["fps"] == "60"
    assert Path(agent.STREAM_PROFILE_FILE).stat().st_mode & 0o777 == 0o644


def test_console_autologin_stream_reconnect_keeps_graphical_session(tmp_path, monkeypatch):
    agent = _load(AGENT, "beagle_netbridge_agent_reconnect")
    marker = tmp_path / "reconnect"
    monkeypatch.setattr(agent, "STREAM_RECONNECT_FILE", str(marker))
    monkeypatch.setattr(agent, "_native_stream_launcher_running", lambda: True)

    def unexpected_unit_action(*args, **kwargs):
        raise AssertionError("a stream reconnect must preserve the graphical console")

    monkeypatch.setattr(agent, "_run", unexpected_unit_action)
    control = agent.Agent.__new__(agent.Agent)
    request = {"service": "stream", "action": "restart"}
    assert control.service_action(request)["reconnect"] == "scheduled"
    first = marker.read_text()
    assert first.strip().isdigit() and marker.stat().st_mode & 0o777 == 0o644
    assert control.service_action(request)["ok"]
    assert marker.read_text() != first


def test_unavailable_printer_keeps_existing_driverless_queue_and_jobs(monkeypatch) -> None:
    from subprocess import CompletedProcess

    client = _load(CLIENT, "netbridge_offline_queue")
    device = {"kind": "printer", "name": "Office", "services": {
        "ipp": {"proxy_port": 47101}, "raw": {"proxy_port": 47102}}}
    calls = []

    def cups(args):
        calls.append(args)
        if args == ["lpstat", "-v"]:
            return CompletedProcess(args, 0, "device for beagle-net-office: ipp://tc:47101/ipp/print\n", "")
        if args == ["lpstat", "-d"]:
            return CompletedProcess(args, 0, "system default destination: beagle-net-office\n", "")
        return CompletedProcess(args, 1, "", "Printer unreachable")

    monkeypatch.setattr(client, "_run", cups)
    assert client.reconcile_printers("tc", [device]) == {"beagle-net-office"}
    assert calls == [["lpstat", "-v"], ["lpstat", "-d"]]
    device["services"]["ipp"]["proxy_port"] = 47103
    calls.clear()
    assert client.reconcile_printers("tc", [device]) == {"beagle-net-office"}
    writes = [args for args in calls if args[0] == "lpadmin"]
    assert len(writes) == 1
    assert "ipp://tc:47103/ipp/print" in writes[0]


def test_ipps_proxy_retains_tls_for_a_secure_only_printer() -> None:
    agent = _load(AGENT, "netbridge_ipps_agent")
    client = _load(CLIENT, "netbridge_ipps_client")
    assert agent.PRINTER_SERVICES["_ipps._tcp.local."] == "ipps"
    assert client._device_uri("tc", {"services": {"ipps": {"proxy_port": 47109, "rp": "/ipp/print"}}}) == (
        "ipps://tc:47109/ipp/print", "everywhere")


def test_printer_can_reply_after_client_finishes_sending() -> None:
    import socket

    agent = _load(AGENT, "netbridge_half_closed_connection")
    with socket.socket() as printer:
        printer.bind(("127.0.0.1", 0))
        printer.listen(1)
        proxy = agent.Proxy("127.0.0.1", 0, "127.0.0.1", printer.getsockname()[1])
        proxy.start()
        try:
            with socket.create_connection(proxy.listener.getsockname(), timeout=3) as client:
                backend, _ = printer.accept()
                with backend:
                    backend.settimeout(3)
                    client.sendall(b"print request")
                    client.shutdown(socket.SHUT_WR)
                    assert backend.makefile("rb").read() == b"print request"
                    backend.sendall(b"printer response")
                    backend.shutdown(socket.SHUT_WR)
                    assert client.makefile("rb").read() == b"printer response"
        finally:
            proxy.shutdown()
            proxy.thread.join(3)


def test_agent_waits_for_configured_tunnel_before_serving(monkeypatch) -> None:
    assert TC_AGENT.read_bytes() == AGENT.read_bytes()
    module = _load(TC_AGENT, "netbridge_wait_for_tunnel")
    seen = []
    addresses = iter([None, None, "10.88.1.1"])
    monkeypatch.delenv("BEAGLE_NETBRIDGE_BIND", raising=False)
    monkeypatch.setenv("BEAGLE_NETBRIDGE_WG_IFACE", "wg-test0")

    def get_address(name):
        assert name == "wg-test0"
        return next(addresses)

    monkeypatch.setattr(module, "_iface_ipv4", get_address)
    monkeypatch.setattr(module, "STATE_DIR", "/does-not-exist")
    monkeypatch.setattr(module.Agent, "_load_static_devices", lambda self: [])
    monkeypatch.setattr(module.time, "sleep", lambda delay: seen.append("wait"))
    monkeypatch.setattr(module.threading.Thread, "start", lambda self: seen.append("discover"))
    monkeypatch.setattr(module.Agent, "serve_catalog", lambda self: seen.append(self.bind_host))
    module.Agent().run()
    assert seen == ["wait", "wait", "discover", "10.88.1.1"]


def test_agent_explicit_test_address_and_no_wildcard(monkeypatch) -> None:
    module = _load(TC_AGENT, "netbridge_explicit_address")
    monkeypatch.setenv("BEAGLE_NETBRIDGE_BIND", "127.0.0.1")
    assert module.detect_bind_host() == "127.0.0.1"
    monkeypatch.setenv("BEAGLE_NETBRIDGE_BIND", "0.0.0.0")
    try:
        module.detect_bind_host()
    except ValueError:
        pass
    else:
        raise AssertionError("wildcard listener accepted")
