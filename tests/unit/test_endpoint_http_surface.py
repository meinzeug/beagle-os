from __future__ import annotations

import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SERVICES_DIR = ROOT_DIR / "beagle-host" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from endpoint_http_surface import EndpointHttpSurfaceService
from core.virtualization.desktop_pool import DesktopPoolInfo, DesktopPoolMode, DesktopPoolType, SessionRecordingPolicy
from core.virtualization.streaming_profile import StreamingNetworkMode, StreamingProfile


class _Vm:
    def __init__(self, vmid: int, node: str) -> None:
        self.vmid = vmid
        self.node = node


def _service(
    *,
    prepare_ok: bool = True,
    network_mode: str = "vpn_preferred",
    store_action_result=None,
    usb_key_sync_hook=None,
    device_log_service=None,
    runtime_config_hook=None,
) -> EndpointHttpSurfaceService:
    vm = _Vm(100, "beagle-0")
    profiles = {
        100: {
            "stream_host": "srv2.beagle-os.com",
            "beagle_stream_client_local_host": "192.168.123.116",
            "beagle_stream_client_port": "47984",
        }
    }
    sessions = {
        "pool-a:100": {
            "session_id": "pool-a:100",
            "pool_id": "pool-a",
            "vm_id": 100,
            "current_node": "beagle-2",
            "status": "active",
        }
    }

    def _find(vmid: int):
        return vm if int(vmid) == vm.vmid else None

    def _prepare(_vm, resolution: str):
        return {
            "ok": bool(prepare_ok),
            "resolution": resolution,
            "exitcode": 0 if prepare_ok else 4,
            "stdout": "APPLIED" if prepare_ok else "",
            "stderr": "" if prepare_ok else "failed",
        }

    class _DeviceRegistry:
        def __init__(self) -> None:
            self.devices = {}

        def register_or_update_device(self, device_id, hostname, hardware_info, **kwargs):
            self.devices[device_id] = {
                "device_id": device_id,
                "hostname": hostname,
                "hardware": hardware_info,
                "os_version": kwargs.get("os_version", ""),
                "group": self.devices.get(device_id, {}).get("group", ""),
                "location": self.devices.get(device_id, {}).get("location", ""),
                "status": self.devices.get(device_id, {}).get("status", "offline"),
                "vpn_active": bool(kwargs.get("vpn_active", self.devices.get(device_id, {}).get("vpn_active", False))),
                "vpn_interface": kwargs.get("vpn_interface", self.devices.get(device_id, {}).get("vpn_interface", "")),
                "wg_assigned_ip": kwargs.get("wg_assigned_ip", self.devices.get(device_id, {}).get("wg_assigned_ip", "")),
                "last_seen": "",
                "last_wipe_report": self.devices.get(device_id, {}).get("last_wipe_report", {}),
                "last_runtime_report": self.devices.get(device_id, {}).get("last_runtime_report", {}),
                "pending_stream_profile": self.devices.get(device_id, {}).get("pending_stream_profile", {}),
                "stream_profile_updated_at": self.devices.get(device_id, {}).get("stream_profile_updated_at", ""),
                "auto_update": self.devices.get(device_id, {}).get("auto_update", True),
                "update_channel": self.devices.get(device_id, {}).get("update_channel", "stable"),
                "target_os_version": self.devices.get(device_id, {}).get("target_os_version", ""),
                "update_status": self.devices.get(device_id, {}).get("update_status", "idle"),
                "auto_sys_update": self.devices.get(device_id, {}).get("auto_sys_update", False),
                "sys_update_status": self.devices.get(device_id, {}).get("sys_update_status", "idle"),
                "target_sys_update": self.devices.get(device_id, {}).get("target_sys_update", ""),
                "log_capture_enabled": self.devices.get(device_id, {}).get("log_capture_enabled", True),
                "log_retention_seconds": self.devices.get(device_id, {}).get("log_retention_seconds", 86400),
            }
            return type("Device", (), self.devices[device_id])()

        def set_update_settings(self, device_id, **kwargs):
            self.devices.setdefault(device_id, {"device_id": device_id, "hostname": device_id})
            for key, value in kwargs.items():
                if value is not None:
                    self.devices[device_id][key] = value
            return type("Device", (), self.devices[device_id])()

        def update_heartbeat(self, device_id, metrics=None):
            self.devices[device_id]["last_seen"] = "2026-04-22T00:00:00Z"
            return type("Device", (), self.devices[device_id])()

        def get_device(self, device_id):
            payload = self.devices.get(device_id)
            if payload is None:
                return None
            return type("Device", (), payload)()

        def confirm_wiped(self, device_id):
            self.devices[device_id]["status"] = "wiped"
            self.devices[device_id]["vpn_active"] = False
            self.devices[device_id]["vpn_interface"] = ""
            self.devices[device_id]["wg_assigned_ip"] = ""
            return type("Device", (), self.devices[device_id])()

        def update_wipe_report(self, device_id, report):
            self.devices[device_id]["last_wipe_report"] = dict(report or {})
            return type("Device", (), self.devices[device_id])()

        def update_runtime_report(self, device_id, report):
            self.devices[device_id]["last_runtime_report"] = dict(report or {})
            return type("Device", (), self.devices[device_id])()

        def update_stream_profile(self, device_id, profile):
            self.devices.setdefault(device_id, {"device_id": device_id, "hostname": device_id})
            self.devices[device_id]["pending_stream_profile"] = dict(profile or {})
            self.devices[device_id]["stream_profile_updated_at"] = "2026-04-22T00:01:00Z"
            return type("Device", (), self.devices[device_id])()

    class _PoolManager:
        @staticmethod
        def get_pool(pool_id):
            if pool_id != "pool-a":
                return None
            return DesktopPoolInfo(
                pool_id="pool-a",
                template_id="tpl-a",
                mode=DesktopPoolMode.FLOATING_NON_PERSISTENT,
                min_pool_size=1,
                max_pool_size=2,
                warm_pool_size=0,
                gpu_class="",
                session_recording=SessionRecordingPolicy.DISABLED,
                recording_retention_days=30,
                free_desktops=0,
                in_use_desktops=1,
                recycling_desktops=0,
                error_desktops=0,
                enabled=True,
                streaming_profile=StreamingProfile(network_mode=StreamingNetworkMode(network_mode)),
                tenant_id="",
                pool_type=DesktopPoolType.DESKTOP,
            )

    class _Policy:
        policy_id = "corp"
        name = "Corp"
        allowed_networks = ["wg"]
        allowed_pools = ["pool-a"]
        max_resolution = "1920x1080"
        allowed_codecs = ["h264"]
        auto_update = True
        update_window_start_hour = 2
        update_window_end_hour = 4
        screen_lock_timeout_seconds = 300

    class _AttestationRecord:
        status = "attested"
        last_checked = "2026-04-22T00:00:00Z"

    class _AttestationService:
        @staticmethod
        def get_record(device_id):
            return _AttestationRecord()

        @staticmethod
        def is_session_allowed(device_id):
            return True, "status=attested"

    class _FleetTelemetry:
        def __init__(self) -> None:
            self.records = []

        def ingest(self, telemetry):
            self.records.append(telemetry)

        def detect_anomalies(self, device_id):
            if device_id != "endpoint-hot":
                return []
            return [type("Anomaly", (), {"metric": "cpu_temp_c", "current_value": 95.0, "baseline_mean": 55.0, "baseline_std": 3.0, "trend_slope": 2.5, "estimated_failure_days": 2, "severity": "critical"})()]

    class _AlertService:
        def __init__(self) -> None:
            self.events = []

        def check_anomalies(self, device_id, reports):
            self.events.extend(reports)
            return [type("Alert", (), {"alert_id": f"{device_id}:cpu", "resolved": False})()]

        def get_open_alerts(self, device_id=None):
            return self.events

    return EndpointHttpSurfaceService(
        build_vm_profile=lambda found_vm: profiles.get(int(found_vm.vmid), {}),
        dequeue_vm_actions=lambda node, vmid, role, endpoint_id: [],
        device_registry_service=_DeviceRegistry(),
        device_log_service=device_log_service,
        mdm_policy_service=type("Mdm", (), {"resolve_policy": staticmethod(lambda device_id, group="": _Policy())})(),
        attestation_service=_AttestationService(),
        fleet_telemetry_service=_FleetTelemetry(),
        alert_service=_AlertService(),
        exchange_beagle_stream_client_pairing_token=lambda vm, endpoint_identity, pairing_token: {"ok": pairing_token == "valid-token"},
        fetch_beagle_stream_server_identity=lambda vm, guest_user: {},
        find_vm=_find,
        issue_beagle_stream_client_pairing_token=lambda vm, endpoint_identity, device_name: {
            "ok": True,
            "token": "valid-token",
            "expires_at": "2026-04-22T00:10:00Z",
        },
        sync_usb_tunnel_authorized_key_for_endpoint=usb_key_sync_hook
        or (lambda endpoint_identity, public_key: False),
        pool_manager_service=_PoolManager(),
        prepare_virtual_display_on_vm=_prepare,
        register_beagle_stream_client_certificate_on_vm=lambda vm, cert, device_name: {"ok": True},
        service_name="beagle-control-plane",
        session_manager_service=type(
            "SessionManagerStub",
            (),
            {
                "find_active_session": staticmethod(
                    lambda **kwargs: sessions.get(str(kwargs.get("session_id") or "").strip())
                    or next(
                        (
                            value
                            for value in sessions.values()
                            if int(value.get("vm_id") or 0) == int(kwargs.get("vm_id") or 0)
                            and str(value.get("status") or "") == "active"
                        ),
                        None,
                    )
                )
            },
        )(),
        store_action_result=store_action_result or (lambda node, vmid, payload: None),
        store_support_bundle=lambda node, vmid, action_id, filename, payload: {},
        summarize_action_result=lambda payload: payload or {},
        utcnow=lambda: "2026-04-22T00:00:00Z",
        version="test",
        build_endpoint_runtime_config=runtime_config_hook,
    )


def test_handles_prepare_stream_path() -> None:
    assert EndpointHttpSurfaceService.handles_path("/api/v1/endpoints/beagle-stream-client/prepare-stream") is True
    assert EndpointHttpSurfaceService.requires_json_body("/api/v1/endpoints/beagle-stream-client/prepare-stream") is True
    assert EndpointHttpSurfaceService.handles_path("/api/v1/endpoints/beagle-stream-client/pair-token") is True
    assert EndpointHttpSurfaceService.handles_path("/api/v1/endpoints/beagle-stream-client/pair-exchange") is True
    assert EndpointHttpSurfaceService.handles_path("/api/v1/endpoints/device/sync") is True
    assert EndpointHttpSurfaceService.handles_path("/api/v1/endpoints/device/confirm-wiped") is True
    assert EndpointHttpSurfaceService.handles_path("/api/v1/session/current") is True


def test_prepare_stream_route_success() -> None:
    service = _service(prepare_ok=True)
    response = service.route_post(
        "/api/v1/endpoints/beagle-stream-client/prepare-stream",
        endpoint_identity={"vmid": 100, "node": "beagle-0"},
        query={},
        json_payload={"resolution": "1920x1080"},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["resolution"] == "1920x1080"


def test_action_result_normalizes_failed_os_update_completed_message() -> None:
    stored: list[dict] = []
    service = _service(store_action_result=lambda node, vmid, payload: stored.append(dict(payload)))

    response = service.route_post(
        "/api/v1/endpoints/actions/result",
        endpoint_identity={"vmid": 100, "node": "beagle-0"},
        query={},
        json_payload={
            "vmid": 100,
            "node": "beagle-0",
            "action": "os-update-scan",
            "action_id": "action-1",
            "ok": False,
            "message": "os update scan completed",
        },
    )

    assert int(response["status"]) == 200
    assert stored[0]["message"] == "os-update-scan failed on endpoint; update client is missing or returned an error"


def test_prepare_stream_route_failure_propagates_gateway_status() -> None:
    service = _service(prepare_ok=False)
    response = service.route_post(
        "/api/v1/endpoints/beagle-stream-client/prepare-stream",
        endpoint_identity={"vmid": 100, "node": "beagle-0"},
        query={},
        json_payload={"resolution": "3840x2160"},
    )

    assert int(response["status"]) == 502
    assert response["payload"]["ok"] is False


def test_prepare_stream_route_requires_resolution() -> None:
    service = _service(prepare_ok=True)
    response = service.route_post(
        "/api/v1/endpoints/beagle-stream-client/prepare-stream",
        endpoint_identity={"vmid": 100, "node": "beagle-0"},
        query={},
        json_payload={},
    )

    assert int(response["status"]) == 400
    assert "missing resolution" in response["payload"]["error"]


def test_pair_token_route_success() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/beagle-stream-client/pair-token",
        endpoint_identity={"vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={"device_name": "endpoint-a"},
    )

    assert int(response["status"]) == 201
    assert response["payload"]["ok"] is True
    assert response["payload"]["pairing"]["token"] == "valid-token"
    assert "pin" not in response["payload"]["pairing"]


def test_pair_exchange_requires_token() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/beagle-stream-client/pair-exchange",
        endpoint_identity={"vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={},
    )

    assert int(response["status"]) == 400
    assert "missing pairing_token" in response["payload"]["error"]


def test_pair_exchange_success() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/beagle-stream-client/pair-exchange",
        endpoint_identity={"vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={"pairing_token": "valid-token"},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["pairing"] == {"mode": "token"}


def test_session_current_route_uses_vmid_from_endpoint_identity() -> None:
    service = _service()
    service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={"vpn": {"active": True, "interface": "wg-beagle", "assigned_ip": "10.88.0.10/32"}},
    )
    response = service.route_get(
        "/api/v1/session/current",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["current_node"] == "beagle-2"
    assert response["payload"]["stream_host"] == "srv2.beagle-os.com"
    assert response["payload"]["beagle_stream_client_local_host"] == "192.168.123.116"
    assert response["payload"]["beagle_stream_client_port"] == "47984"
    assert response["payload"]["reconnect_required"] is True
    assert response["payload"]["network_mode"] == "vpn_preferred"
    assert response["payload"]["wireguard_active"] is True


def test_session_current_blocks_direct_access_when_pool_requires_vpn() -> None:
    service = _service(network_mode="vpn_required")
    response = service.route_get(
        "/api/v1/session/current",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
    )

    assert int(response["status"]) == 403
    assert response["payload"]["ok"] is False
    assert "vpn_required" in response["payload"]["error"]


def test_session_current_only_accepts_the_bound_vm() -> None:
    service = _service()
    for identity, query in [
        ({"vmid": 101}, {"vmid": ["100"]}),
        ({"vmid": 101}, {"session_id": ["pool-a:100"]}),
        ({}, {"vmid": ["100"]}),
        ({"vmid": "invalid"}, {"session_id": ["pool-a:100"]}),
    ]:
        response = service.route_get("/api/v1/session/current", endpoint_identity=identity, query=query)
        assert int(response["status"]) in (403, 404)
        assert "stream_host" not in response["payload"]


def test_session_current_does_not_replace_an_unknown_lease_with_direct_access(tmp_path) -> None:
    from session_manager import SessionManagerService

    service = _service(network_mode="vpn_required")
    manager = SessionManagerService(state_file=tmp_path / "sessions", checkpoint_dir=tmp_path / "checkpoints")
    service._session_manager = manager
    identity = {"vmid": 100, "node": "beagle-0"}
    path = "/api/v1/session/current"
    direct = service.route_get(path, endpoint_identity=identity, query={})
    assert direct["payload"]["session_id"] == "vm:100"
    manager.register_session(session_id="pool-a:100", pool_id="pool-a", vm_id=100, user_id="alice", node_id="beagle-0")
    for sid, expected in [("expired", 404), ("vm:100", 403), ("pool-a:100", 403)]:
        response = service.route_get(path, endpoint_identity=identity, query={"session_id": [sid]})
        assert int(response["status"]) == expected
        assert "stream_host" not in response["payload"]


def test_session_current_allows_when_pool_requires_vpn_and_wireguard_is_active() -> None:
    service = _service(network_mode="vpn_required")
    service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={"vpn": {"active": True, "interface": "wg-beagle", "assigned_ip": "10.88.0.10/32"}},
    )
    response = service.route_get(
        "/api/v1/session/current",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True


def test_device_sync_route_persists_wipe_report() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={
            "reports": {
                "wipe": {
                    "status": "completed",
                    "artifacts_removed": 3,
                }
            }
        },
    )

    assert int(response["status"]) == 200
    assert response["payload"]["device"]["last_wipe_report"]["status"] == "completed"
    assert response["payload"]["device"]["last_wipe_report"]["artifacts_removed"] == 3


def test_device_sync_route_persists_runtime_report() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={
            "reports": {
                "runtime": {
                    "lock_active": True,
                    "lock_screen_backend": "zenity",
                    "session_type": "x11",
                    "x11_displays": [":0", ":1"],
                }
            }
        },
    )

    assert int(response["status"]) == 200
    assert response["payload"]["device"]["last_runtime_report"]["lock_active"] is True
    assert response["payload"]["device"]["last_runtime_report"]["lock_screen_backend"] == "zenity"


def test_device_sync_route_persists_device_logs(tmp_path: Path) -> None:
    from core.persistence.sqlite_db import BeagleDb
    from core.repository.device_log_repository import DeviceLogRepository
    from device_log_service import DeviceLogService

    db = BeagleDb(tmp_path / "state.db")
    db.migrate(Path(__file__).resolve().parents[2] / "core" / "persistence" / "migrations")
    logs = DeviceLogService(repository=DeviceLogRepository(db), utcnow=lambda: "2026-04-22T00:00:00Z")
    service = _service(device_log_service=logs)

    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={
            "logs": {
                "captured_at": "2026-04-22T00:00:00Z",
                "entries": [
                    {
                        "source": "runtime-trace.log",
                        "level": "info",
                        "content": "[2026-04-22T00:00:00Z] phase=device.sync.ok status=200",
                    }
                ],
            }
        },
    )

    assert int(response["status"]) == 200
    assert logs.count("endpoint-a") == 1
    persisted = logs.list_recent("endpoint-a", limit=5)
    assert persisted[0]["source"] == "runtime-trace.log"
    assert "device.sync.ok" in persisted[0]["content"]


def test_device_sync_route_calls_usb_tunnel_key_sync_hook() -> None:
    calls: list[tuple[dict[str, object], str]] = []

    def _hook(identity, public_key):
        calls.append((dict(identity), str(public_key)))
        return True

    service = _service(usb_key_sync_hook=_hook)
    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "endpoint-a"},
        query={},
        json_payload={"usb_tunnel_public_key": "ssh-ed25519 AAAATEST endpoint-a"},
    )

    assert int(response["status"]) == 200
    assert len(calls) == 1
    assert calls[0][0]["vmid"] == 100
    assert calls[0][1].startswith("ssh-ed25519 ")


def test_device_sync_route_returns_policy_and_commands() -> None:
    service = _service()
    service._device_registry.update_stream_profile(
        "endpoint-a",
        {
            "preset": "economy",
            "resolution": "1280x720",
            "fps": 30,
            "bitrate": 10000,
            "video_codec": "H.264",
        },
    )
    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "thin-01"},
        query={},
        json_payload={
            "hardware": {"cpu_model": "Intel", "cpu_cores": 4, "ram_gb": 8, "gpu_model": "", "network_interfaces": ["eth0"], "disk_gb": 64},
            "vpn": {"active": True, "interface": "wg-beagle", "assigned_ip": "10.88.0.10/32"},
        },
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["device"]["device_id"] == "endpoint-a"
    assert response["payload"]["policy"]["policy_id"] == "corp"
    assert response["payload"]["attestation"]["allowed"] is True
    assert response["payload"]["vpn"]["active"] is True
    assert response["payload"]["device"]["last_runtime_report"] == {}
    assert response["payload"]["health"]["anomaly_count"] == 0
    assert response["payload"]["policy"]["stream_profile"]["preset"] == "economy"
    assert response["payload"]["commands"]["restart_stream"] is True


def test_device_sync_route_promotes_local_netbridge_stream_profile_to_policy() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "thin-01"},
        query={},
        json_payload={
            "hardware": {"cpu_model": "Intel", "cpu_cores": 4, "ram_gb": 8, "gpu_model": "", "network_interfaces": ["eth0"], "disk_gb": 64},
            "reports": {
                "runtime": {
                    "stream": {
                        "profile": {
                            "source": "thinclient_netbridge",
                            "local_override": True,
                            "updated_by": "thinclient-netbridge",
                            "preset": "fast",
                            "resolution": "1920x1080",
                            "fps": 60,
                            "bitrate": 32000,
                            "packet_size": 1360,
                            "video_codec": "H.264",
                            "video_decoder": "auto",
                            "audio_config": "stereo",
                            "frame_pacing": False,
                            "vsync": False,
                        }
                    }
                }
            },
        },
    )

    assert int(response["status"]) == 200
    stream_profile = response["payload"]["policy"]["stream_profile"]
    assert stream_profile["preset"] == "smooth"
    assert stream_profile["bitrate"] == 32000
    assert stream_profile["updated_by"] == "thinclient-netbridge"
    assert service._device_registry.devices["endpoint-a"]["pending_stream_profile"]["preset"] == "smooth"


def test_device_sync_route_returns_persisted_offline_update_targets() -> None:
    service = _service()
    service._device_registry.set_update_settings(
        "endpoint-a",
        auto_update=False,
        update_channel="rolling",
        target_os_version="v8.4.0",
        update_status="installing",
        auto_sys_update=True,
        target_sys_update="security",
        sys_update_status="installing",
        log_capture_enabled=False,
        log_retention_seconds=604800,
    )

    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "thin-01"},
        query={},
        json_payload={"hardware": {"cpu_model": "Intel"}},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["device"]["target_os_version"] == "v8.4.0"
    assert response["payload"]["updates"]["beagle_os"] == {
        "auto_update": False,
        "channel": "rolling",
        "target_version": "v8.4.0",
        "status": "installing",
        "install_requested": True,
    }
    assert response["payload"]["updates"]["system"] == {
        "auto_update": True,
        "target": "security",
        "status": "installing",
        "install_requested": True,
    }
    assert response["payload"]["updates"]["logging"] == {
        "enabled": False,
        "retention_seconds": 604800,
    }
    assert response["payload"]["commands"]["install_update"] is True
    assert response["payload"]["commands"]["install_sys_update"] is True


def test_device_sync_route_returns_current_runtime_config() -> None:
    service = _service(
        runtime_config_hook=lambda identity: {
            "usb_tunnel_host": "srv1.beagle-os.com",
            "usb_tunnel_port": 43100,
            "endpoint": identity["endpoint_id"],
        }
    )

    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "thin-01"},
        query={},
        json_payload={"hardware": {"cpu_model": "Intel"}},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["runtime_config"] == {
        "usb_tunnel_host": "srv1.beagle-os.com",
        "usb_tunnel_port": 43100,
        "endpoint": "endpoint-a",
    }


def test_device_sync_route_ingests_metrics_and_emits_alert_counts() -> None:
    service = _service()
    response = service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-hot", "vmid": 100, "node": "beagle-0", "hostname": "thin-02"},
        query={},
        json_payload={
            "metrics": {
                "cpu_temp_c": 95.0,
                "uptime_hours": 4.5,
                "reboot_count_7d": 6,
                "network_errors": 3,
            }
        },
    )

    assert int(response["status"]) == 200
    assert response["payload"]["health"]["anomaly_count"] == 1
    assert response["payload"]["health"]["new_alert_count"] == 1


def test_device_confirm_wiped_route_marks_device_wiped() -> None:
    service = _service()
    service.route_post(
        "/api/v1/endpoints/device/sync",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "thin-01"},
        query={},
        json_payload={"hardware": {"cpu_model": "Intel", "cpu_cores": 4, "ram_gb": 8, "gpu_model": "", "network_interfaces": ["eth0"], "disk_gb": 64}},
    )
    response = service.route_post(
        "/api/v1/endpoints/device/confirm-wiped",
        endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0", "hostname": "thin-01"},
        query={},
        json_payload={},
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["device"]["status"] == "wiped"


def test_device_routes_require_the_enrolled_device_id():
    service = _service()
    for path in ["/api/v1/endpoints/device/sync", "/api/v1/endpoints/device/confirm-wiped"]:
        response = service.route_post(path, endpoint_identity={"endpoint_id": "tc-1", "vmid": 100}, query={}, json_payload={"device_id": "tc-2"})
        assert response["status"] == 403


def test_session_route_unavailable_reports_retry_after_vpn_check():
    from migration_registration import StreamRouteUnavailable

    def offline(_):
        raise StreamRouteUnavailable("private failure detail")

    for mode, status in (("vpn_required", 403), ("vpn_preferred", 503)):
        service = _service(network_mode=mode)
        service._build_vm_profile = offline
        response = service.route_get(
            "/api/v1/session/current",
            endpoint_identity={"endpoint_id": "endpoint-a", "vmid": 100, "node": "beagle-0"},
            query={},
        )
        assert response["status"] == status
        assert "private failure detail" not in repr(response) and "stream_host" not in response["payload"]
