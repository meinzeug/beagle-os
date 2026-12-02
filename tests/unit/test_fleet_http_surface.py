from __future__ import annotations

import sys
from http import HTTPStatus
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SERVICES_DIR = ROOT_DIR / "beagle-host" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from device_registry import DeviceRegistryService
from device_log_service import DeviceLogService
from fleet_http_surface import FleetHttpSurfaceService
from fleet_telemetry_service import DeviceTelemetry, FleetTelemetryService
from mdm_policy_service import MDMPolicy, MDMPolicyService
from alert_service import AlertRule, AlertService
from core.persistence.sqlite_db import BeagleDb
from core.repository.device_log_repository import DeviceLogRepository


HW = {
    "cpu_model": "Intel Core i5-8500T",
    "cpu_cores": 6,
    "ram_gb": 16,
    "gpu_model": "Intel UHD 630",
    "network_interfaces": ["eth0"],
    "disk_gb": 256,
}


def make_services(
    tmp_path: Path,
    *,
    endpoint_reports: list[dict[str, object]] | None = None,
    find_vm=None,
    queue_vm_action=None,
) -> tuple[DeviceRegistryService, MDMPolicyService, FleetTelemetryService, AlertService, FleetHttpSurfaceService]:
    audit_events: list[tuple[str, str, dict[str, object]]] = []
    db = BeagleDb(tmp_path / "state.db")
    db.migrate(ROOT_DIR / "core" / "persistence" / "migrations")
    registry = DeviceRegistryService(
        state_file=tmp_path / "device-registry.json",
        utcnow=lambda: "2026-04-28T06:00:00Z",
    )
    mdm = MDMPolicyService(state_file=tmp_path / "mdm.json")
    telemetry = FleetTelemetryService(state_dir=tmp_path / "fleet-telemetry", utcnow=lambda: "2026-04-28T06:00:00Z")
    alerts = AlertService(state_file=tmp_path / "alerts.json", utcnow=lambda: "2026-04-28T06:00:00Z")
    alerts.ensure_default_rules()
    logs = DeviceLogService(repository=DeviceLogRepository(db), utcnow=lambda: "2026-04-28T06:00:00Z")
    service = FleetHttpSurfaceService(
        device_registry_service=registry,
        device_log_service=logs,
        find_vm=find_vm,
        mdm_policy_service=mdm,
        fleet_telemetry_service=telemetry,
        alert_service=alerts,
        list_endpoint_reports=lambda: list(endpoint_reports or []),
        queue_vm_action=queue_vm_action,
        audit_event=lambda event_type, outcome, **details: audit_events.append((event_type, outcome, details)),
        requester_identity=lambda: "admin",
        remediation_state_file=tmp_path / "fleet-remediation.json",
        utcnow=lambda: "2026-04-28T06:00:00Z",
        version="test",
    )
    return registry, mdm, telemetry, alerts, service


def test_list_devices_prefers_current_endpoint_update_report_over_stale_registry_status(tmp_path: Path) -> None:
    endpoint_report = {
        "endpoint_id": "ubuntu-beagle-100-100",
        "hostname": "ubuntu-beagle-100",
        "reported_at": "2026-04-28T06:05:00Z",
        "update": {
            "state": "current",
            "current_version": "8.3.4",
            "latest_version": "8.3.4",
            "available": False,
            "pending_reboot": False,
        },
    }
    registry, _, _, _, service = make_services(tmp_path, endpoint_reports=[endpoint_report])
    registry.register_device("ubuntu-beagle-100-100", "ubuntu-beagle-100", HW)
    registry.set_update_settings("ubuntu-beagle-100-100", target_os_version="latest", update_status="installing")

    listing = service.route_get("/api/v1/fleet/devices")

    assert listing is not None
    assert listing["status"] == HTTPStatus.OK
    device = listing["payload"]["devices"][0]
    assert device["registry_update_status"] == "installing"
    assert device["update_status"] == "idle"
    assert device["target_os_version"] == ""
    assert device["endpoint_update_report"]["state"] == "current"


def test_register_device_and_fetch_detail(tmp_path: Path) -> None:
    _, _, _, _, service = make_services(tmp_path)

    created = service.route_post(
        "/api/v1/fleet/devices/register",
        json_payload={
            "device_id": "dev-001",
            "hostname": "tc-001",
            "hardware": HW,
            "os_version": "8.0.0",
            "wg_public_key": "pubkey",
            "wg_assigned_ip": "10.99.0.10/32",
        },
    )

    assert created is not None
    assert created["status"] == HTTPStatus.CREATED
    assert created["payload"]["device"]["device_id"] == "dev-001"

    detail = service.route_get("/api/v1/fleet/devices/dev-001")
    assert detail is not None
    assert detail["status"] == HTTPStatus.OK
    assert detail["payload"]["device"]["hostname"] == "tc-001"
    assert detail["payload"]["device"]["hardware"]["gpu_model"] == "Intel UHD 630"
    assert detail["payload"]["device"]["wipe_requested_at"] == ""
    assert detail["payload"]["device"]["wipe_confirmed_at"] == ""
    assert detail["payload"]["device"]["last_wipe_report"] == {}
    assert detail["payload"]["device"]["last_runtime_report"] == {}


def test_device_log_route_returns_recent_entries(tmp_path: Path) -> None:
    db = BeagleDb(tmp_path / "state.db")
    db.migrate(ROOT_DIR / "core" / "persistence" / "migrations")
    registry = DeviceRegistryService(
        state_file=tmp_path / "device-registry.json",
        utcnow=lambda: "2026-04-28T06:00:00Z",
    )
    logs = DeviceLogService(repository=DeviceLogRepository(db), utcnow=lambda: "2026-04-28T06:00:00Z")
    service = FleetHttpSurfaceService(
        device_registry_service=registry,
        device_log_service=logs,
        utcnow=lambda: "2026-04-28T06:00:00Z",
        version="test",
    )

    registry.register_device("dev-001", "tc-001", HW)
    logs.ingest(
        "dev-001",
        {
            "captured_at": "2026-04-28T06:05:00Z",
            "entries": [
                {
                    "source": "runtime-trace.log",
                    "level": "info",
                    "content": "[2026-04-28T06:05:00Z] phase=heartbeat streaming=0",
                }
            ],
        },
    )

    response = service.route_get("/api/v1/fleet/devices/dev-001/logs", query={"limit": ["10"]})

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["count"] == 1
    assert response["payload"]["total_count"] == 1
    assert response["payload"]["logs"][0]["source"] == "runtime-trace.log"
    assert "heartbeat" in response["payload"]["logs"][0]["content"]


def test_list_devices_returns_groups_and_filters(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.register_device("dev-002", "tc-002", HW)
    registry.set_group("dev-001", "berlin")
    registry.set_group("dev-002", "munich")
    registry.update_heartbeat("dev-001")

    listing = service.route_get(
        "/api/v1/fleet/devices",
        query={"group": ["berlin"], "status": ["online"]},
    )

    assert listing is not None
    assert listing["status"] == HTTPStatus.OK
    assert listing["payload"]["count"] == 1
    assert listing["payload"]["devices"][0]["device_id"] == "dev-001"
    assert "berlin" in listing["payload"]["groups"]
    assert "munich" in listing["payload"]["groups"]
    assert {item["name"] for item in listing["payload"]["group_records"]} >= {"berlin", "munich"}


def test_fleet_group_api_creates_persistent_reusable_groups(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)

    created = service.route_post("/api/v1/fleet/devices/groups", json_payload={"name": "reception"})
    listing = service.route_get("/api/v1/fleet/devices/groups")

    assert created is not None
    assert created["status"] == HTTPStatus.CREATED
    assert created["payload"]["group"]["name"] == "reception"
    assert listing is not None
    assert "reception" in listing["payload"]["groups"]
    assert "reception" in registry.list_groups()


def test_put_updates_location_group_and_notes(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)

    response = service.route_put(
        "/api/v1/fleet/devices/dev-001",
        json_payload={
            "location": "Berlin-Office-1",
            "group": "reception",
            "notes": "Kiosk am Empfang",
        },
    )

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    device = response["payload"]["device"]
    assert device["location"] == "Berlin-Office-1"
    assert device["group"] == "reception"
    assert device["notes"] == "Kiosk am Empfang"


def test_post_actions_change_state(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)

    heartbeat = service.route_post(
        "/api/v1/fleet/devices/dev-001/heartbeat",
        json_payload={"metrics": {"temp_c": 41}},
    )
    assert heartbeat is not None
    assert heartbeat["status"] == HTTPStatus.OK
    assert heartbeat["payload"]["action"] == "heartbeat"
    assert heartbeat["payload"]["device"]["status"] == "online"

    locked = service.route_post("/api/v1/fleet/devices/dev-001/lock", json_payload={})
    assert locked is not None
    assert locked["payload"]["device"]["status"] == "locked"

    wipe = service.route_post("/api/v1/fleet/devices/dev-001/wipe", json_payload={})
    assert wipe is not None
    assert wipe["payload"]["device"]["status"] == "wipe_pending"

    wiped = service.route_post("/api/v1/fleet/devices/dev-001/confirm-wiped", json_payload={})
    assert wiped is not None
    assert wiped["payload"]["device"]["status"] == "wiped"


def test_post_endpoint_actions_queue_runtime_commands(tmp_path: Path) -> None:
    queued: list[dict[str, object]] = []

    class VmStub:
        vmid = 101
        node = "beagle-0"

    def queue_runtime_action(vm, action_name: str, requested_by: str, params=None, device_id="") -> dict[str, object]:
        payload = {
            "action_id": f"{vm.node}-{vm.vmid}-1",
            "action": action_name,
            "vmid": vm.vmid,
            "node": vm.node,
            "requested_by": requested_by,
        }
        queued.append(payload)
        return payload

    registry, _, _, _, service = make_services(
        tmp_path,
        endpoint_reports=[
            {
                "endpoint_id": "dev-001",
                "hostname": "tc-001",
                "reported_at": "2026-04-28T06:05:00Z",
                "vmid": 101,
                "node": "beagle-0",
            }
        ],
        find_vm=lambda vmid: VmStub() if int(vmid) == 101 else None,
        queue_vm_action=queue_runtime_action,
    )
    registry.register_device("dev-001", "tc-001", HW)

    response = service.route_post("/api/v1/fleet/devices/dev-001/restart-launcher", json_payload={}, requester="operator")

    assert response is not None
    assert response["status"] == HTTPStatus.ACCEPTED
    assert response["payload"]["queued_action"]["action"] == "restart-session"
    assert response["payload"]["queued_action"]["vmid"] == 101
    assert queued[0]["requested_by"] == "operator"


def test_get_device_usb_inventory_from_endpoint_report(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(
        tmp_path,
        endpoint_reports=[
            {
                "endpoint_id": "dev-001",
                "hostname": "tc-001",
                "reported_at": "2026-04-28T06:05:00Z",
                "usb": {
                    "tunnel_state": "up",
                    "tunnel_port": "43100",
                    "device_count": 2,
                    "bound_count": 1,
                    "devices": [
                        {"busid": "1-1", "name": "Brother HL-L2350DW", "bound": True},
                        {"busid": "2-2", "name": "Logitech Webcam C920", "bound": False},
                    ],
                },
            }
        ],
    )
    registry.register_device("dev-001", "tc-001", HW)

    response = service.route_get("/api/v1/fleet/devices/dev-001/usb")

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["usb"]["tunnel_state"] == "up"
    assert response["payload"]["usb"]["device_count"] == 2
    assert response["payload"]["usb"]["bound_count"] == 1
    assert response["payload"]["usb"]["devices"][0]["busid"] == "1-1"


def test_post_device_usb_actions_queue_runtime_commands(tmp_path: Path) -> None:
    queued: list[dict[str, object]] = []

    class VmStub:
        vmid = 101
        node = "beagle-0"

    def queue_runtime_action(vm, action_name: str, requested_by: str, params=None, device_id="") -> dict[str, object]:
        payload = {
            "action_id": f"{vm.node}-{vm.vmid}-{len(queued) + 1}",
            "action": action_name,
            "vmid": vm.vmid,
            "node": vm.node,
            "requested_by": requested_by,
            "params": params or {},
        }
        queued.append(payload)
        return payload

    registry, _, _, _, service = make_services(
        tmp_path,
        endpoint_reports=[
            {
                "endpoint_id": "dev-001",
                "hostname": "tc-001",
                "reported_at": "2026-04-28T06:05:00Z",
                "vmid": 101,
                "node": "beagle-0",
            }
        ],
        find_vm=lambda vmid: VmStub() if int(vmid) == 101 else None,
        queue_vm_action=queue_runtime_action,
    )
    registry.register_device("dev-001", "tc-001", HW)

    refresh = service.route_post("/api/v1/fleet/devices/dev-001/usb/refresh", json_payload={}, requester="operator")
    bind = service.route_post("/api/v1/fleet/devices/dev-001/usb/bind", json_payload={"busid": "1-1"}, requester="operator")
    unbind = service.route_post("/api/v1/fleet/devices/dev-001/usb/unbind", json_payload={"busid": "1-1"}, requester="operator")

    assert refresh is not None
    assert bind is not None
    assert unbind is not None
    assert refresh["status"] == HTTPStatus.ACCEPTED
    assert bind["status"] == HTTPStatus.ACCEPTED
    assert unbind["status"] == HTTPStatus.ACCEPTED
    assert queued[0]["action"] == "usb-refresh"
    assert queued[1]["action"] == "usb-bind"
    assert queued[1]["params"]["busid"] == "1-1"
    assert queued[2]["action"] == "usb-unbind"
    assert queued[2]["params"]["busid"] == "1-1"


def test_post_device_usb_bind_requires_busid(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)

    response = service.route_post("/api/v1/fleet/devices/dev-001/usb/bind", json_payload={})

    assert response is not None
    assert response["status"] == HTTPStatus.BAD_REQUEST
    assert response["payload"]["error"] == "busid required"


def test_post_endpoint_actions_require_endpoint_mapping(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)

    response = service.route_post("/api/v1/fleet/devices/dev-001/reboot", json_payload={})

    assert response is not None
    assert response["status"] == HTTPStatus.CONFLICT
    assert response["payload"]["error"] == "device endpoint is not currently mapped to a VM"


def test_put_and_actions_emit_audit_events(tmp_path: Path) -> None:
    audit_events: list[tuple[str, str, dict[str, object]]] = []
    registry = DeviceRegistryService(
        state_file=tmp_path / "device-registry.json",
        utcnow=lambda: "2026-04-28T06:00:00Z",
    )
    service = FleetHttpSurfaceService(
        device_registry_service=registry,
        audit_event=lambda event_type, outcome, **details: audit_events.append((event_type, outcome, details)),
        requester_identity=lambda: "admin",
        utcnow=lambda: "2026-04-28T06:00:00Z",
        version="test",
    )
    registry.register_device("dev-001", "tc-001", HW)

    service.route_put(
        "/api/v1/fleet/devices/dev-001",
        json_payload={"location": "Berlin", "notes": "Frontdesk"},
    )
    service.route_post("/api/v1/fleet/devices/dev-001/lock", json_payload={})

    assert audit_events[0][0] == "fleet.device.update"
    assert audit_events[0][1] == "success"
    assert audit_events[0][2]["username"] == "admin"
    assert audit_events[1][0] == "fleet.device.lock"
    assert audit_events[1][2]["device_id"] == "dev-001"


def test_register_requires_device_payload(tmp_path: Path) -> None:
    _, _, _, _, service = make_services(tmp_path)

    response = service.route_post(
        "/api/v1/fleet/devices/register",
        json_payload={"device_id": "dev-001"},
    )

    assert response is not None
    assert response["status"] == HTTPStatus.BAD_REQUEST


def test_missing_device_returns_not_found(tmp_path: Path) -> None:
    _, _, _, _, service = make_services(tmp_path)

    detail = service.route_get("/api/v1/fleet/devices/missing")
    assert detail is not None
    assert detail["status"] == HTTPStatus.NOT_FOUND

    action = service.route_post("/api/v1/fleet/devices/missing/lock", json_payload={})
    assert action is not None
    assert action["status"] == HTTPStatus.NOT_FOUND


def test_effective_policy_route_returns_group_resolved_policy(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="corp", name="Corporate", allowed_pools=["pool-a"]))
    mdm.assign_to_group("berlin", "corp")

    response = service.route_get("/api/v1/fleet/devices/dev-001/effective-policy")

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["source_type"] == "group"
    assert response["payload"]["source_id"] == "berlin"
    assert response["payload"]["policy"]["policy_id"] == "corp"


def test_effective_policy_route_reports_assignment_conflicts(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="group-policy", name="Group", allowed_pools=["pool-a"]))
    mdm.create_policy(MDMPolicy(policy_id="device-policy", name="Device", allowed_pools=["pool-b"]))
    mdm.assign_to_group("berlin", "group-policy")
    mdm.assign_to_device("dev-001", "device-policy")

    response = service.route_get("/api/v1/fleet/devices/dev-001/effective-policy")

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["policy"]["policy_id"] == "device-policy"
    assert response["payload"]["conflicts"] == ["device assignment overrides group policy group-policy"]
    assert response["payload"]["policy"]["validation"]["ok"] is True
    assert response["payload"]["diagnostics"]["effective_source_type"] == "device"
    assert response["payload"]["diagnostics"]["group_policy"]["policy_id"] == "group-policy"
    assert response["payload"]["diagnostics"]["device_policy"]["policy_id"] == "device-policy"
    assert any(entry["field"] == "allowed_pools" for entry in response["payload"]["diagnostics"]["diffs"]["device_vs_group"])
    assert response["payload"]["remediation_hints"]
    assert response["payload"]["remediation_actions"]


def test_bulk_device_action_route_updates_multiple_devices(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.register_device("dev-002", "tc-002", HW)

    response = service.route_post(
        "/api/v1/fleet/devices/actions/bulk",
        json_payload={"action": "set-group", "target_ids": ["dev-001", "dev-002"], "value": "berlin"},
    )

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert len(response["payload"]["affected"]) == 2
    assert registry.get_device("dev-001").group == "berlin"
    assert registry.get_device("dev-002").group == "berlin"


def test_bulk_device_action_route_reports_missing_devices(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)

    response = service.route_post(
        "/api/v1/fleet/devices/actions/bulk",
        json_payload={"action": "lock", "target_ids": ["dev-001", "missing"]},
    )

    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert len(response["payload"]["affected"]) == 1
    assert response["payload"]["failed"] == [{"device_id": "missing", "error": "device not found"}]


def test_remediation_execute_route_updates_assignments_and_device_state(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.lock_device("dev-001")
    mdm.create_policy(MDMPolicy(policy_id="corp", name="Corporate", allowed_pools=["pool-a"]))
    mdm.assign_to_device("dev-001", "corp")

    clear_response = service.route_post(
        "/api/v1/fleet/devices/dev-001/remediation/execute",
        json_payload={"action": "clear-device-policy-assignment"},
    )
    assert clear_response is not None
    assert clear_response["status"] == HTTPStatus.OK
    assert mdm.resolve_policy("dev-001").policy_id == "__default__"

    unlock_response = service.route_post(
        "/api/v1/fleet/devices/dev-001/remediation/execute",
        json_payload={"action": "unlock-device"},
    )
    assert unlock_response is not None
    assert unlock_response["status"] == HTTPStatus.OK
    assert unlock_response["payload"]["device"]["status"] == "offline"


def test_remediation_execute_route_can_restrict_policy_fields(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    mdm.create_policy(MDMPolicy(policy_id="corp", name="Corporate"))

    response = service.route_post(
        "/api/v1/fleet/devices/dev-001/remediation/execute",
        json_payload={"action": "restrict-allowed-pools", "policy_id": "corp", "allowed_pools": "pool-a, pool-b"},
    )
    assert response is not None
    assert response["status"] == HTTPStatus.OK
    policy = mdm.get_policy("corp")
    assert policy is not None
    assert policy.allowed_pools == ["pool-a", "pool-b"]


def test_remediation_drift_route_reports_safe_candidates(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="group-policy", name="Group", allowed_pools=["pool-a"]))
    mdm.create_policy(MDMPolicy(policy_id="device-policy", name="Device", allowed_pools=["pool-b"]))
    mdm.assign_to_group("berlin", "group-policy")
    mdm.assign_to_device("dev-001", "device-policy")

    response = service.route_get("/api/v1/fleet/remediation/drift")
    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["drifted_count"] == 1
    assert response["payload"]["safe_candidate_count"] == 1
    entry = response["payload"]["devices"][0]
    assert entry["safe_actions"][0]["action"] == "clear-device-policy-assignment"


def test_remediation_run_applies_safe_actions(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="group-policy", name="Group", allowed_pools=["pool-a"]))
    mdm.create_policy(MDMPolicy(policy_id="device-policy", name="Device", allowed_pools=["pool-b"]))
    mdm.assign_to_group("berlin", "group-policy")
    mdm.assign_to_device("dev-001", "device-policy")

    response = service.route_post("/api/v1/fleet/remediation/run", json_payload={"dry_run": False})
    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["applied"][0]["action"] == "clear-device-policy-assignment"
    assert mdm.resolve_policy("dev-001", "berlin").policy_id == "group-policy"


def test_remediation_config_and_history_routes_persist_state(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="group-policy", name="Group", allowed_pools=["pool-a"]))
    mdm.create_policy(MDMPolicy(policy_id="device-policy", name="Device", allowed_pools=["pool-b"]))
    mdm.assign_to_group("berlin", "group-policy")
    mdm.assign_to_device("dev-001", "device-policy")

    config_response = service.route_put(
        "/api/v1/fleet/remediation/config",
        json_payload={"enabled": True, "safe_actions": ["clear-device-policy-assignment"], "excluded_device_ids": ["dev-999"]},
    )
    assert config_response is not None
    assert config_response["status"] == HTTPStatus.OK
    assert config_response["payload"]["config"]["enabled"] is True

    run_response = service.route_post("/api/v1/fleet/remediation/run", json_payload={"dry_run": True})
    assert run_response is not None
    assert run_response["status"] == HTTPStatus.OK
    assert run_response["payload"]["last_run"]["dry_run"] is True

    history_response = service.route_get("/api/v1/fleet/remediation/history")
    assert history_response is not None
    assert history_response["status"] == HTTPStatus.OK
    assert history_response["payload"]["history"][0]["dry_run"] is True


def test_remediation_run_skips_excluded_devices(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="group-policy", name="Group"))
    mdm.create_policy(MDMPolicy(policy_id="device-policy", name="Device"))
    mdm.assign_to_group("berlin", "group-policy")
    mdm.assign_to_device("dev-001", "device-policy")
    service.route_put(
        "/api/v1/fleet/remediation/config",
        json_payload={"excluded_device_ids": ["dev-001"]},
    )

    response = service.route_post("/api/v1/fleet/remediation/run", json_payload={"dry_run": False})
    assert response is not None
    assert response["status"] == HTTPStatus.OK
    assert response["payload"]["applied"] == []
    assert response["payload"]["skipped"][0]["reason"] == "excluded"


def test_safe_auto_remediation_requires_enabled_flag_for_worker_runs(tmp_path: Path) -> None:
    registry, mdm, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    registry.set_group("dev-001", "berlin")
    mdm.create_policy(MDMPolicy(policy_id="group-policy", name="Group"))
    mdm.create_policy(MDMPolicy(policy_id="device-policy", name="Device"))
    mdm.assign_to_group("berlin", "group-policy")
    mdm.assign_to_device("dev-001", "device-policy")

    disabled = service.run_safe_auto_remediation(require_enabled=True, requester="worker")
    assert disabled["applied"] == []
    assert disabled["skipped"] == [{"reason": "disabled"}]
    assert service.route_get("/api/v1/fleet/remediation/history")["payload"]["history"] == []

    service.route_put(
        "/api/v1/fleet/remediation/config",
        json_payload={"enabled": True, "safe_actions": ["clear-device-policy-assignment"]},
    )
    enabled = service.run_safe_auto_remediation(require_enabled=True, requester="worker")
    assert enabled["applied"][0]["action"] == "clear-device-policy-assignment"
    assert mdm.resolve_policy("dev-001", "berlin").policy_id == "group-policy"


def test_fleet_anomalies_and_maintenance_routes_return_telemetry_data(tmp_path: Path) -> None:
    registry, _, telemetry, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)
    for idx in range(10):
        telemetry.ingest(
            DeviceTelemetry(
                device_id="dev-001",
                timestamp=f"2026-04-28T06:{idx:02}:00Z",
                device_type="thin_client",
                disk_reallocated_sectors=1,
                uptime_hours=float(idx),
            )
        )
    telemetry.ingest(
        DeviceTelemetry(
            device_id="dev-001",
            timestamp="2026-04-28T06:15:00Z",
            device_type="thin_client",
            disk_reallocated_sectors=5000,
            uptime_hours=9.0,
        )
    )
    telemetry.schedule_maintenance("dev-001", "cpu temperature anomaly", "2026-05-01T08:00:00Z")

    anomalies = service.route_get("/api/v1/fleet/anomalies")
    maintenance = service.route_get("/api/v1/fleet/maintenance")

    assert anomalies is not None
    assert anomalies["status"] == HTTPStatus.OK
    assert anomalies["payload"]["count"] >= 1
    assert anomalies["payload"]["anomalies"][0]["device_id"] == "dev-001"
    assert maintenance is not None
    assert maintenance["status"] == HTTPStatus.OK
    assert maintenance["payload"]["maintenance"][0]["device_id"] == "dev-001"


def test_fleet_system_updates_and_auto_updates(tmp_path: Path) -> None:
    registry, _, _, _, service = make_services(tmp_path)
    registry.register_device("dev-001", "tc-001", HW)

    # 1. Test Single update settings PUT endpoint
    response = service.route_put(
        "/api/v1/fleet/devices/dev-001",
        json_payload={
            "auto_sys_update": True,
            "sys_update_status": "checking",
            "target_sys_update": "security",
            "auto_update": False,
            "target_os_version": "v1.2.3",
            "log_capture_enabled": False,
            "log_retention_seconds": 43200,
        }
    )
    assert response is not None
    assert response["status"] == HTTPStatus.OK
    dev = response["payload"]["device"]
    assert dev["auto_sys_update"] is True
    assert dev["sys_update_status"] == "checking"
    assert dev["target_sys_update"] == "security"
    assert dev["auto_update"] is False
    assert dev["target_os_version"] == "v1.2.3"
    assert dev["log_capture_enabled"] is False
    assert dev["log_retention_seconds"] == 43200

    # 2. Test Bulk action endpoint for installing both system updates (apt) & os engine updates
    bulk_resp = service.route_post(
        "/api/v1/fleet/devices/actions/bulk",
        json_payload={
            "action": "install-sys-update",
            "target_ids": ["dev-001"],
            "value": "security-only"
        }
    )
    assert bulk_resp is not None
    assert bulk_resp["status"] == HTTPStatus.OK
    updated_bulk_dev = bulk_resp["payload"]["affected"][0]
    assert updated_bulk_dev["sys_update_status"] == "installing"
    assert updated_bulk_dev["target_sys_update"] == "security-only"

    bulk_engine_resp = service.route_post(
        "/api/v1/fleet/devices/actions/bulk",
        json_payload={
            "action": "install-update",
            "target_ids": ["dev-001"],
            "value": "v1.2.9"
        }
    )
    assert bulk_engine_resp is not None
    assert bulk_engine_resp["status"] == HTTPStatus.OK
    updated_engine_dev = bulk_engine_resp["payload"]["affected"][0]
    assert updated_engine_dev["update_status"] == "installing"
    assert updated_engine_dev["target_os_version"] == "v1.2.9"


def test_fleet_alert_routes_create_list_update_and_resolve_rules(tmp_path: Path) -> None:
    _, _, _, alerts, service = make_services(tmp_path)
    create_response = service.route_post(
        "/api/v1/fleet/alerts/rules",
        json_payload={
            "rule_id": "custom-temp",
            "name": "Custom Temp",
            "metric": "cpu_temp_c",
            "threshold": 80,
            "severity": "warning",
            "channels": ["console", "webhook"],
            "enabled": True,
        },
    )
    assert create_response is not None
    assert create_response["status"] == HTTPStatus.CREATED

    rules_response = service.route_get("/api/v1/fleet/alerts/rules")
    assert rules_response is not None
    assert rules_response["status"] == HTTPStatus.OK
    assert any(item["rule_id"] == "custom-temp" for item in rules_response["payload"]["rules"])

    update_response = service.route_put(
        "/api/v1/fleet/alerts/rules/custom-temp",
        json_payload={"threshold": 85, "enabled": False},
    )
    assert update_response is not None
    assert update_response["status"] == HTTPStatus.OK
    assert update_response["payload"]["rule"]["threshold"] == 85.0
    assert update_response["payload"]["rule"]["enabled"] is False

    fired = alerts.fire_alert(rule_id="custom-temp", device_id="dev-001", metric="cpu_temp_c", current_value=99.0, message="too hot")
    alerts_response = service.route_get("/api/v1/fleet/alerts")
    assert alerts_response is not None
    assert alerts_response["status"] == HTTPStatus.OK
    assert alerts_response["payload"]["count"] >= 1

    resolve_response = service.route_post(f"/api/v1/fleet/alerts/{fired.alert_id}/resolve", json_payload={})
    assert resolve_response is not None
    assert resolve_response["status"] == HTTPStatus.OK
    assert resolve_response["payload"]["alert"]["resolved"] is True
