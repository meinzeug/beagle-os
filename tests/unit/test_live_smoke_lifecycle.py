"""Exercise the live smoke test's resource ownership checks without a host."""

from __future__ import annotations

import pytest

from tests.e2e import helpers


class FakeHost:
    def __init__(self):
        self.vms = [{"name": "production", "vmid": 100}]
        self.deleted = []
        self.timeout = False

    def get(self, path):
        assert path == "/api/v1/vms"
        return 200, {"vms": self.vms}

    def post(self, path, body):
        assert path == "/api/v1/provisioning/vms"
        assert body["start"] is False
        assert body["disk_gb"] == 32
        assert body["name"].startswith("beagle-e2e-smoke-")
        vm = {"vmid": 300, "name": body["name"]}
        self.vms.append(vm)
        if self.timeout:
            raise TimeoutError("Lost provision reply")
        return 201, {"provisioned_vm": {**vm, "started": False}}

    def delete(self, path):
        assert path == "/api/v1/provisioning/vms/300"
        self.deleted.append(self.vms.pop()["vmid"])
        return 200, {"ok": True}


def test_smoke_vm_is_removed_if_snapshot_fails():
    client = FakeHost()
    with pytest.raises(RuntimeError, match="snapshot failed"), helpers.smoke_vm(client) as (vmid, name):
        assert (vmid, name) == (300, client.vms[-1]["name"])
        raise RuntimeError("snapshot failed")
    assert client.deleted == [300]
    assert client.vms == [{"name": "production", "vmid": 100}]


def test_smoke_vm_lost_reply_is_reconciled_by_unique_name():
    client = FakeHost()
    client.timeout = True
    with pytest.raises(TimeoutError), helpers.smoke_vm(client):
        pytest.fail("A failed provision must not run the snapshot")
    assert client.deleted == [300]


def test_smoke_cleanup_never_deletes_a_replacement():
    client = FakeHost()
    with pytest.raises(RuntimeError, match="different VM"), helpers.smoke_vm(client):
        client.vms[-1]["vmid"] = 301
    assert client.deleted == []


def test_smoke_cleanup_never_deletes_an_ambiguous_name():
    client = FakeHost()
    with pytest.raises(RuntimeError, match="Ambiguous"), helpers.smoke_vm(client):
        client.vms.append({**client.vms[-1], "vmid": 301})
    assert client.deleted == []


@pytest.mark.parametrize("value", ["1", "true", "True", "on", "", "unexpected"])
def test_writes_require_explicit_opt_in(monkeypatch, value):
    monkeypatch.setenv("BEAGLE_E2E_SKIP_MUTATING", value)
    assert helpers.skip_mutations()
    monkeypatch.setenv("BEAGLE_E2E_SKIP_MUTATING", "false")
    assert not helpers.skip_mutations()


@pytest.mark.parametrize("invalid", [{}, {"jobs": {}}, {"error": "failed"}, None])
def test_list_checks_cannot_accept_a_missing_collection(invalid):
    with pytest.raises(RuntimeError):
        helpers.require_list(invalid, "jobs")


def test_wait_verifies_the_completed_snapshot(monkeypatch):
    job_id = "0" * 32
    client = FakeHost()
    result = {"ok": True, "vmid": 300, "snapshot": "requested"}
    states = iter(["pending", "running", "completed"])

    def get(path):
        assert path == "/api/v1/jobs/" + job_id
        return 200, {"job_id": job_id, "name": "vm.snapshot", "status": next(states), "result": result}

    monkeypatch.setattr(helpers.time, "sleep", lambda _: None)
    client.get = get
    helpers.wait_for_snapshot(client, job_id, 300, "requested")
    assert next(states, None) is None


@pytest.mark.parametrize("state, result", [
    ("failed", {}),
    ("cancelled", {}),
    ("completed", {"ok": False}),
    ("completed", {"ok": True, "vmid": 100, "snapshot": "requested"}),
    ("completed", {"ok": True, "vmid": 300, "snapshot": "snap-2026-12-12"}),
])
def test_snapshot_must_match_the_requested_vm_and_name(state, result):
    job_id = "a" * 32
    client = FakeHost()
    client.get = lambda _: (200, {"job_id": job_id, "name": "vm.snapshot", "status": state, "result": result})
    with pytest.raises(RuntimeError):
        helpers.wait_for_snapshot(client, job_id, 300, "requested")


def test_first_boot_allocates_disk_and_stops_before_snapshot():
    client = FakeHost()
    actions = []
    with helpers.smoke_vm(client) as (vmid, name):
        def power(path, body):
            assert path == "/api/v1/virtualization/vms/300/power"
            actions.append(body["action"])
            client.vms[-1]["status"] = {"start": "running", "stop": "stopped"}[body["action"]]
            return 200, {"ok": True}

        client.post = power
        helpers.materialize_vm_disk(client, vmid, name)
    assert actions == ["start", "stop"]
    assert client.deleted == [300]


def test_power_action_never_targets_a_different_identity():
    client = FakeHost()
    with pytest.raises(RuntimeError, match="changed before power"):
        helpers.materialize_vm_disk(client, 300, "production")
    assert client.deleted == []


def test_unconfirmed_first_boot_blocks_the_snapshot_but_still_cleans_up():
    client = FakeHost()
    with pytest.raises(RuntimeError, match="did not reach running"), helpers.smoke_vm(client) as (vmid, name):
        client.post = lambda *args: (200, {"ok": True})
        helpers.materialize_vm_disk(client, vmid, name)
    assert client.deleted == [300]
