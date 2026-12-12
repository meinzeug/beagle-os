from __future__ import annotations

import sys
from pathlib import Path


SERVICES_DIR = Path(__file__).resolve().parents[2] / "beagle-host" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from vm_mutation_surface import VmMutationSurfaceService


class _Vm:
    def __init__(self, vmid: int, node: str) -> None:
        self.vmid = vmid
        self.node = node


def _service() -> tuple[VmMutationSurfaceService, list[tuple[int, str, bool, bool, str]]]:
    vm = _Vm(100, "node-a")
    calls: list[tuple[int, str, bool, bool, str]] = []
    service = VmMutationSurfaceService(
        attach_usb_to_guest=lambda vm, busid: {},
        build_vm_usb_state=lambda vm: {},
        find_vm=lambda vmid: vm if int(vmid) == 100 else None,
        invalidate_vm_cache=lambda vmid, node: None,
        issue_beagle_stream_server_access_token=lambda vm: ("", {}),
        rotate_beagle_stream_server_token=lambda vm: {},
        migrate_vm=lambda vmid, target_node, live, copy_storage, requester_identity: calls.append((vmid, target_node, live, copy_storage, requester_identity)) or {
            "service": "beagle-control-plane",
            "version": "test",
            "generated_at": "2026-04-23T10:00:00Z",
            "migration": {"vmid": vmid, "target_node": target_node},
        },
        queue_vm_action=lambda vm, action, requester_identity, params=None: {},
        reboot_vm=lambda vmid: "",
        service_name="beagle-control-plane",
        start_vm=lambda vmid: "",
        start_installer_prep=lambda vm: {},
        stop_vm=lambda vmid: "",
        summarize_action_result=lambda payload: payload or {},
        beagle_stream_server_proxy_ticket_url=lambda token: token,
        usb_action_wait_seconds=0,
        utcnow=lambda: "2026-04-23T10:00:00Z",
        version="test",
        wait_for_action_result=lambda node, vmid, action_id: None,
        detach_usb_from_guest=lambda vm, port, busid: {},
        delete_vm_snapshot=lambda vmid, snapshot_name: f"deleted {vmid} snapshot {snapshot_name}",
        reset_vm_to_snapshot=lambda vmid, snapshot_name: f"reset {vmid} to {snapshot_name}",
        clone_vm=lambda source_vmid, target_vmid, name="": f"cloned {source_vmid} to {target_vmid} as {name}",
    )
    return service, calls


def test_handles_migrate_path() -> None:
    assert VmMutationSurfaceService.handles_path("/api/v1/vms/100/migrate") is True
    assert VmMutationSurfaceService.requires_json_body("/api/v1/vms/100/migrate") is True


def test_handles_snapshot_path() -> None:
    assert VmMutationSurfaceService.handles_path("/api/v1/vms/100/snapshot") is True
    assert VmMutationSurfaceService.handles_path("/api/v1/vms/100/snapshot/revert") is True
    assert VmMutationSurfaceService.handles_path("/api/v1/vms/100/clone") is True
    assert VmMutationSurfaceService.handles_path("/api/v1/vms/999/snapshot") is True
    assert VmMutationSurfaceService.handles_path("/api/v1/vms/100/migrate") is True
    assert VmMutationSurfaceService.handles_delete("/api/v1/vms/100/snapshot") is True


def test_handles_vm_config_put_path() -> None:
    assert VmMutationSurfaceService.handles_put("/api/v1/virtualization/vms/100/config") is True
    assert VmMutationSurfaceService.handles_put("/api/v1/vms/100/update-channel") is True
    assert VmMutationSurfaceService.handles_put("/api/v1/vms/100/update-policy") is True
    assert VmMutationSurfaceService.handles_put("/api/v1/virtualization/vms/100/power") is False


def test_vm_config_put_delegates_to_editor() -> None:
    vm = _Vm(100, "node-a")
    calls: list[tuple[int, dict]] = []
    service = VmMutationSurfaceService(
        attach_usb_to_guest=lambda vm, busid: {},
        build_vm_usb_state=lambda vm: {},
        find_vm=lambda vmid: vm if int(vmid) == 100 else None,
        invalidate_vm_cache=lambda vmid, node: None,
        issue_beagle_stream_server_access_token=lambda vm: ("", {}),
        rotate_beagle_stream_server_token=lambda vm: {},
        migrate_vm=lambda vmid, target_node, live, copy_storage, requester_identity: {},
        queue_vm_action=lambda vm, action, requester_identity, params=None: {},
        reboot_vm=lambda vmid: "",
        service_name="beagle-control-plane",
        start_vm=lambda vmid: "",
        start_installer_prep=lambda vm: {},
        stop_vm=lambda vmid: "",
        summarize_action_result=lambda payload: payload or {},
        beagle_stream_server_proxy_ticket_url=lambda token: token,
        usb_action_wait_seconds=0,
        utcnow=lambda: "2026-04-23T10:00:00Z",
        version="test",
        wait_for_action_result=lambda node, vmid, action_id: None,
        detach_usb_from_guest=lambda vm, port, busid: {},
        update_vm_config=lambda vm, payload: calls.append((int(vm.vmid), dict(payload))) or {"ok": True, "config": payload.get("updates", {})},
    )

    response = service.route_put(
        "/api/v1/virtualization/vms/100/config",
        json_payload={"updates": {"name": "demo"}},
        requester_identity="admin",
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert calls == [(100, {"updates": {"name": "demo"}})]


def test_update_channel_put_writes_beagle_override() -> None:
    vm = _Vm(100, "node-a")
    calls: list[tuple[int, dict]] = []
    service = VmMutationSurfaceService(
        attach_usb_to_guest=lambda vm, busid: {},
        build_vm_usb_state=lambda vm: {},
        find_vm=lambda vmid: vm if int(vmid) == 100 else None,
        invalidate_vm_cache=lambda vmid, node: None,
        issue_beagle_stream_server_access_token=lambda vm: ("", {}),
        rotate_beagle_stream_server_token=lambda vm: {},
        migrate_vm=lambda vmid, target_node, live, copy_storage, requester_identity: {},
        queue_vm_action=lambda vm, action, requester_identity, params=None: {},
        reboot_vm=lambda vmid: "",
        service_name="beagle-control-plane",
        start_vm=lambda vmid: "",
        start_installer_prep=lambda vm: {},
        stop_vm=lambda vmid: "",
        summarize_action_result=lambda payload: payload or {},
        beagle_stream_server_proxy_ticket_url=lambda token: token,
        usb_action_wait_seconds=0,
        utcnow=lambda: "2026-04-23T10:00:00Z",
        version="test",
        wait_for_action_result=lambda node, vmid, action_id: None,
        detach_usb_from_guest=lambda vm, port, busid: {},
        update_vm_config=lambda vm, payload: calls.append((int(vm.vmid), dict(payload))) or {"ok": True},
    )

    response = service.route_put(
        "/api/v1/vms/100/update-channel",
        json_payload={"channel": "rolling"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["update_policy"]["channel"] == "rolling"
    assert calls == [(100, {"set": {"beagle-update-channel-override": "rolling"}})]


def test_update_policy_put_writes_enabled_and_behavior_overrides() -> None:
    vm = _Vm(100, "node-a")
    calls: list[tuple[int, dict]] = []
    service = VmMutationSurfaceService(
        attach_usb_to_guest=lambda vm, busid: {},
        build_vm_usb_state=lambda vm: {},
        find_vm=lambda vmid: vm if int(vmid) == 100 else None,
        invalidate_vm_cache=lambda vmid, node: None,
        issue_beagle_stream_server_access_token=lambda vm: ("", {}),
        rotate_beagle_stream_server_token=lambda vm: {},
        migrate_vm=lambda vmid, target_node, live, copy_storage, requester_identity: {},
        queue_vm_action=lambda vm, action, requester_identity, params=None: {},
        reboot_vm=lambda vmid: "",
        service_name="beagle-control-plane",
        start_vm=lambda vmid: "",
        start_installer_prep=lambda vm: {},
        stop_vm=lambda vmid: "",
        summarize_action_result=lambda payload: payload or {},
        beagle_stream_server_proxy_ticket_url=lambda token: token,
        usb_action_wait_seconds=0,
        utcnow=lambda: "2026-04-23T10:00:00Z",
        version="test",
        wait_for_action_result=lambda node, vmid, action_id: None,
        detach_usb_from_guest=lambda vm, port, busid: {},
        update_vm_config=lambda vm, payload: calls.append((int(vm.vmid), dict(payload))) or {"ok": True},
    )

    response = service.route_put(
        "/api/v1/vms/100/update-policy",
        json_payload={"enabled": True, "behavior": "auto"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["update_policy"]["enabled"] is True
    assert response["payload"]["update_policy"]["behavior"] == "auto"
    assert calls == [(100, {"set": {
        "beagle-update-enabled-override": "1",
        "beagle-update-behavior-override": "auto",
    }})]


def test_update_channel_put_rejects_invalid_channel() -> None:
    service, _ = _service()

    response = service.route_put(
        "/api/v1/vms/100/update-policy",
        json_payload={"channel": "nightly"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 400
    assert response["payload"]["ok"] is False


def _service_with_enqueue() -> tuple[VmMutationSurfaceService, list[tuple], list[tuple]]:
    vm = _Vm(100, "node-a")
    migrate_calls: list[tuple] = []
    enqueue_calls: list[tuple] = []

    def _enqueue(name, payload, *, idempotency_key="", owner=""):
        enqueue_calls.append((name, payload, idempotency_key, owner))

        class _Job:
            job_id = "deadbeef1234"
        return _Job()

    service = VmMutationSurfaceService(
        attach_usb_to_guest=lambda vm, busid: {},
        build_vm_usb_state=lambda vm: {},
        find_vm=lambda vmid: vm if int(vmid) == 100 else None,
        invalidate_vm_cache=lambda vmid, node: None,
        issue_beagle_stream_server_access_token=lambda vm: ("", {}),
        rotate_beagle_stream_server_token=lambda vm: {},
        migrate_vm=lambda vmid, target_node, live, copy_storage, requester_identity: migrate_calls.append((vmid, target_node)) or {
            "migration": {"vmid": vmid}
        },
        queue_vm_action=lambda vm, action, requester_identity, params=None: {},
        reboot_vm=lambda vmid: "",
        service_name="beagle-control-plane",
        start_vm=lambda vmid: "",
        start_installer_prep=lambda vm: {},
        stop_vm=lambda vmid: "",
        summarize_action_result=lambda payload: payload or {},
        beagle_stream_server_proxy_ticket_url=lambda token: token,
        usb_action_wait_seconds=0,
        utcnow=lambda: "2026-04-23T10:00:00Z",
        version="test",
        wait_for_action_result=lambda node, vmid, action_id: None,
        detach_usb_from_guest=lambda vm, port, busid: {},
        enqueue_job=_enqueue,
    )
    return service, migrate_calls, enqueue_calls


def test_snapshot_route_reads_the_optional_name_before_choosing_an_idempotency_key() -> None:
    service, _, calls = _service_with_enqueue()
    path = "/api/v1/vms/100/snapshot"
    assert service.handles_path(path)
    assert not service.requires_json_body(path)
    assert service.accepts_optional_json_body(path)
    for label in ("before", "after"):
        response = service.route_post(path, json_payload={"name": label}, requester_identity="admin")
        assert response["payload"]["name"] == label
    assert [call[2] for call in calls] == ["vm.snapshot.100.before", "vm.snapshot.100.after"]
    assert not service.accepts_optional_json_body("/api/v1/vms/100/snapshot/revert")


def test_snapshot_rejects_unsafe_names_before_scheduling() -> None:
    service, _, calls = _service_with_enqueue()
    for label in ("--disk-only", ".", "..", "snap/b", "invalid\\path", "line\nbreak", 17):
        response = service.route_post(
            "/api/v1/vms/100/snapshot", json_payload={"name": label}, requester_identity="admin",
        )
        assert int(response["status"]) == 400
    assert not calls


def test_snapshot_enqueues_job_and_returns_202() -> None:
    service, _, enqueue_calls = _service_with_enqueue()

    response = service.route_post(
        "/api/v1/vms/100/snapshot",
        json_payload={"name": "mysnap"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 202
    assert response["payload"]["ok"] is True
    assert response["payload"]["job_id"] == "deadbeef1234"
    assert response["payload"]["vmid"] == 100
    assert response["payload"]["name"] == "mysnap"
    assert len(enqueue_calls) == 1
    name, payload, ikey, owner = enqueue_calls[0]
    assert name == "vm.snapshot"
    assert payload["vmid"] == 100
    assert payload["node"] == "node-a"
    assert payload["name"] == "mysnap"
    assert ikey == "vm.snapshot.100.mysnap"
    assert owner == "admin"


def test_snapshot_uses_default_name_when_not_supplied() -> None:
    service, _, enqueue_calls = _service_with_enqueue()

    response = service.route_post(
        "/api/v1/vms/100/snapshot",
        json_payload={},
        requester_identity="ops",
    )

    assert int(response["status"]) == 202
    assert response["payload"]["name"].startswith("snap-")
    _, payload, ikey, _ = enqueue_calls[0]
    assert payload["name"].startswith("snap-")
    assert ikey.startswith("vm.snapshot.100.snap-")


def test_snapshot_vm_not_found_returns_404() -> None:
    service, _, enqueue_calls = _service_with_enqueue()

    response = service.route_post(
        "/api/v1/vms/999/snapshot",
        json_payload={"name": "s1"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 404
    assert response["payload"]["ok"] is False
    assert len(enqueue_calls) == 0


def test_snapshot_invalid_vmid_returns_400() -> None:
    service, _, enqueue_calls = _service_with_enqueue()

    response = service.route_post(
        "/api/v1/vms/notanid/snapshot",
        json_payload={"name": "s1"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 400
    assert response["payload"]["ok"] is False
    assert len(enqueue_calls) == 0


def test_snapshot_enqueue_failure_returns_500() -> None:
    vm = _Vm(100, "node-a")

    def _enqueue_fail(name, payload, *, idempotency_key="", owner=""):
        raise RuntimeError("queue unavailable")

    service = VmMutationSurfaceService(
        attach_usb_to_guest=lambda vm, busid: {},
        build_vm_usb_state=lambda vm: {},
        find_vm=lambda vmid: vm if int(vmid) == 100 else None,
        invalidate_vm_cache=lambda vmid, node: None,
        issue_beagle_stream_server_access_token=lambda vm: ("", {}),
        rotate_beagle_stream_server_token=lambda vm: {},
        migrate_vm=lambda vmid, target_node, live, copy_storage, requester_identity: {},
        queue_vm_action=lambda vm, action, requester_identity, params=None: {},
        reboot_vm=lambda vmid: "",
        service_name="beagle-control-plane",
        start_vm=lambda vmid: "",
        start_installer_prep=lambda vm: {},
        stop_vm=lambda vmid: "",
        summarize_action_result=lambda payload: payload or {},
        beagle_stream_server_proxy_ticket_url=lambda token: token,
        usb_action_wait_seconds=0,
        utcnow=lambda: "2026-04-23T10:00:00Z",
        version="test",
        wait_for_action_result=lambda node, vmid, action_id: None,
        detach_usb_from_guest=lambda vm, port, busid: {},
        enqueue_job=_enqueue_fail,
        delete_vm_snapshot=lambda vmid, snapshot_name: f"deleted {vmid} snapshot {snapshot_name}",
        reset_vm_to_snapshot=lambda vmid, snapshot_name: f"reset {vmid} to {snapshot_name}",
        clone_vm=lambda source_vmid, target_vmid, name="": f"cloned {source_vmid} to {target_vmid} as {name}",
    )

    response = service.route_post(
        "/api/v1/vms/100/snapshot",
        json_payload={"name": "s1"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 500
    assert response["payload"]["ok"] is False
    assert "queue unavailable" in response["payload"]["error"]


def test_snapshot_no_enqueue_job_returns_503() -> None:
    service, _ = _service()  # no enqueue_job

    response = service.route_post(
        "/api/v1/vms/100/snapshot",
        json_payload={"name": "s1"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 503
    assert response["payload"]["ok"] is False
    assert "job queue not available" in response["payload"]["error"]


def test_snapshot_revert_returns_200() -> None:
    service, _ = _service()

    response = service.route_post(
        "/api/v1/vms/100/snapshot/revert",
        json_payload={"snapshot_name": "sealed"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["snapshot_revert"]["snapshot_name"] == "sealed"
    assert response["payload"]["snapshot_revert"]["provider_result"] == "reset 100 to sealed"


def test_snapshot_revert_missing_name_returns_400() -> None:
    service, _ = _service()

    response = service.route_post(
        "/api/v1/vms/100/snapshot/revert",
        json_payload={},
        requester_identity="admin",
    )

    assert int(response["status"]) == 400
    assert response["payload"]["ok"] is False


def test_snapshot_revert_vm_not_found_returns_404() -> None:
    service, _ = _service()

    response = service.route_post(
        "/api/v1/vms/999/snapshot/revert",
        json_payload={"snapshot_name": "sealed"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 404
    assert response["payload"]["ok"] is False


def test_snapshot_delete_and_revert_reject_option_names() -> None:
    service, _ = _service()
    path = "/api/v1/vms/100/snapshot"
    for label in ("--metadata", "../second", "snap\nsecond"):
        response = service.route_delete(path, query={"name": [label]}, requester_identity="admin")
        assert int(response["status"]) == 400
        response = service.route_post(
            path + "/revert", json_payload={"snapshot_name": label}, requester_identity="admin",
        )
        assert int(response["status"]) == 400


def test_snapshot_delete_returns_200() -> None:
    service, _ = _service()

    response = service.route_delete(
        "/api/v1/vms/100/snapshot",
        query={"name": ["sealed"]},
        requester_identity="admin",
    )

    assert int(response["status"]) == 200
    assert response["payload"]["ok"] is True
    assert response["payload"]["snapshot_delete"]["snapshot_name"] == "sealed"
    assert response["payload"]["snapshot_delete"]["provider_result"] == "deleted 100 snapshot sealed"


def test_snapshot_delete_missing_name_returns_400() -> None:
    service, _ = _service()

    response = service.route_delete(
        "/api/v1/vms/100/snapshot",
        query={},
        requester_identity="admin",
    )

    assert int(response["status"]) == 400
    assert response["payload"]["ok"] is False


def test_clone_vm_returns_202() -> None:
    service, _ = _service()

    response = service.route_post(
        "/api/v1/vms/100/clone",
        json_payload={"target_vmid": 200, "name": "vm-200-clone"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 202
    assert response["payload"]["ok"] is True
    assert response["payload"]["vm_clone"]["source_vmid"] == 100
    assert response["payload"]["vm_clone"]["target_vmid"] == 200
    assert response["payload"]["vm_clone"]["name"] == "vm-200-clone"


def test_clone_vm_missing_target_returns_400() -> None:
    service, _ = _service()

    response = service.route_post(
        "/api/v1/vms/100/clone",
        json_payload={},
        requester_identity="admin",
    )

    assert int(response["status"]) == 400
    assert response["payload"]["ok"] is False


def test_migrate_route_dispatches_to_service() -> None:
    service, calls = _service()
    response = service.route_post(
        "/api/v1/vms/100/migrate",
        json_payload={"target_node": "node-b"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 202
    assert response["payload"]["ok"] is True
    assert calls == [(100, "node-b", True, False, "admin")]


def test_power_route_includes_vm_power_for_not_found() -> None:
    service, _ = _service()
    response = service.route_post(
        "/api/v1/virtualization/vms/999999/power",
        json_payload={"action": "start"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 404
    assert response["payload"]["ok"] is False
    vm_power = response["payload"]["vm_power"]
    assert vm_power["vmid"] == 999999
    assert vm_power["action"] == "start"


def test_power_route_rejects_invalid_action() -> None:
    service, _ = _service()
    response = service.route_post(
        "/api/v1/virtualization/vms/100/power",
        json_payload={"action": "hibernate"},
        requester_identity="admin",
    )

    assert int(response["status"]) == 400
    assert response["payload"]["ok"] is False


def test_migration_registration_route_and_former_owner_power_conflict():
    from core.virtualization.errors import VmLocationConflict
    from authz_policy import AuthzPolicyService

    service, _ = _service()
    path = "/api/v1/vms/100/migration-registration"
    assert service.handles_path(path)
    assert AuthzPolicyService.required_permission("POST", path) == "cluster:write"
    calls = []
    service._repair_migration = lambda *args: calls.append(args) or {"registered": True}
    response = service.route_post(path, json_payload={"target_node": "b", "domain_uuid": "test"},
                                  requester_identity="admin")
    assert int(response["status"]) == 200 and calls == [(100, "b", "test")]

    def former_owner(_vmid):
        raise VmLocationConflict("VM is managed by b")

    service._start_vm = former_owner
    response = service.route_post("/api/v1/virtualization/vms/100/power", json_payload={"action": "start"},
                                  requester_identity="admin")
    assert int(response["status"]) == 409
