"""Two provider stores and libvirt ownership changes, with RPC delivery controlled by the test."""
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "beagle-host" / subdir) for subdir in ("providers", "services")]
from beagle_host_provider import BeagleHostProvider
from cluster_rpc import ClusterRpcError
from migration_registration import MigrationRegistrationService
from pool_manager import PoolManagerService
from session_manager import SessionManagerService
from core.persistence.sqlite_db import BeagleDb
from core.repository.vm_repository import VmRepository
from core.virtualization.desktop_pool import DesktopPoolMode, DesktopPoolSpec

VMID = 297
UUID = str(uuid.UUID(int=297))


class Host:
    def __init__(self, path, name, peer_name):
        self.name = name
        self.guest = ""
        self.persistent = True
        self.available = True
        self.drop_finish = False
        path.mkdir()
        db = BeagleDb(path / "state.db")
        db.migrate(ROOT / "core/persistence/migrations")
        self.repo = VmRepository(db)
        self.provider = BeagleHostProvider(state_dir=str(path), vm_repository=self.repo)
        self.provider._run_virsh = self.virsh
        self.broker = SessionManagerService(state_file=path / "sessions.json", checkpoint_dir=path / "checkpoints")
        self.pools = PoolManagerService(state_file=path / "desktop-pools.json", vm_node_of=lambda _: "beagle-0")
        self.members = SimpleNamespace(local_member=lambda: {"name": name},
                                       remote_members=lambda: [{"name": peer_name, "rpc_url": peer_name}])
        self.service = self.new_service()
        self.peer = None

    def new_service(self):
        service = MigrationRegistrationService(
            provider=self.provider, membership=self.members, credentials=lambda: ("cert", "key", "ca"),
            persist_location=self.persist, invalidate=Mock(), request=self.request,
            confirm_location=self.confirm_location,
        )
        service.schedule_recovery = Mock()
        return service

    def confirm_location(self, vmid, sources, target, migration_id):
        self.pools.confirm_vm_location(vmid, sources, target)
        self.broker.confirm_vm_location(vmid, sources, target, migration_id)

    def virsh(self, *args):
        if args == ("list", "--all", "--name"):
            return f"beagle-{VMID}" if self.guest else ""
        if args == ("list", "--all", "--persistent", "--uuid"):
            return self.guest if self.persistent else ""
        if args == ("list", "--inactive", "--uuid"):
            return ""
        if args[:1] == ("domuuid",) and self.guest:
            return self.guest
        if args[:1] == ("domstate",) and self.guest:
            return "running"
        if args[:1] == ("domjobinfo",) and self.guest:
            return "Job type:      None"
        raise RuntimeError(f"No domain for {args}")

    def persist(self, vmid, source, target):
        record = self.provider._find_vm(vmid)
        if record["node"] != target:
            config = self.provider.get_vm_config(source, vmid)
            self.provider._write_vm_config(target, vmid, {**config, "node": target})
            self.provider._replace_vm({**record, "node": target})

    def request(self, **args):
        if not self.peer.available:
            raise ClusterRpcError("Disconnected")
        assert args["url"] == self.peer.name
        assert args["method"] == "cluster.vm.migration-registration"
        result = self.peer.service.receive(args["params"], SimpleNamespace(common_name=self.name))
        if self.drop_finish and args["params"]["operation"] == "finish":
            raise ClusterRpcError("Lost reply")
        return {"result": result}

    @contextmanager
    def migration(self):
        source_node = self.provider._find_vm(VMID)["node"]
        with self.service.transfer(VMID, source_node, self.peer.name):
            yield
            self.guest, self.peer.guest = "", self.guest
            self.persist(VMID, source_node, self.peer.name)


@pytest.fixture
def hosts(tmp_path):
    a = Host(tmp_path / "source", "node-a", "node-b")
    b = Host(tmp_path / "destination", "node-b", "node-a")
    a.peer, b.peer = b, a
    a.guest = UUID
    a.provider.create_vm(VMID, {"node": "beagle-0", "name": "desktop", "tags": "pool-gold",
                                "status": "running", "memory": 1792})
    return a, b


def test_transfer_preserves_config_reserves_id_and_allows_reverse_migration(hosts):
    a, b = hosts
    with a.migration():
        assert b.provider.next_vmid() == VMID + 1
        assert b.provider.list_vms() == []
        with pytest.raises(RuntimeError, match="reserved"):
            b.provider.create_vm(VMID, {})
    assert b.repo.get(VMID)["node"] == "node-b"
    assert b.provider.get_vm_config("node-b", VMID)["memory"] == 1792
    assert b.provider.list_vms()[0]["tags"] == "pool-gold"
    with pytest.raises(RuntimeError, match="node-b"):
        a.provider.start_vm(VMID)
    with pytest.raises(RuntimeError, match="node-b"):
        a.provider.delete_vm(VMID)
    with b.migration():
        pass
    assert a.provider.departure(VMID) == {}
    assert a.repo.get(VMID)["node"] == "node-a"
    assert a.provider.get_vm_config("node-a", VMID)["memory"] == 1792


def test_lost_finish_reply_is_idempotent_after_restart(hosts):
    a, b = hosts
    a.drop_finish = True
    with pytest.raises(RuntimeError, match="confirmation is pending"), a.migration():
        pass
    assert b.repo.get(VMID) is not None
    a.drop_finish = False
    a.new_service()._recover()
    assert a.provider.departure(VMID)["forwarded"]
    assert len(b.provider.list_vms()) == 1


def _session(host, sid="pool:297", node="beagle-0", vmid=VMID):
    return host.broker.register_session(session_id=sid, pool_id="pool", user_id="alice", vm_id=vmid, node_id=node)


def test_confirmed_roundtrip_follows_owner_on_original_broker_and_next_lease(hosts):
    a, b = hosts
    a.pools.create_pool(DesktopPoolSpec("pool", "template", DesktopPoolMode.FLOATING_PERSISTENT,
                                      1, 2, 0, 2, 2048, "default"))
    a.pools.register_vm("pool", VMID)
    a.pools.allocate_desktop("pool", "alice")
    _session(a)
    _session(a, "canonical", a.name)
    _session(a, "ended")
    a.broker.end_session("ended")
    _session(a, "other-vm", vmid=298)
    _session(a, "other-node", "node-c")
    a.broker.checkpoint_session("pool:297")
    with a.migration():
        assert a.broker.get_current_node("pool:297") == "beagle-0"
        assert not a.broker.list_handover_events()
    session = a.broker.find_active_session(vm_id=VMID)
    assert session["current_node"] == b.name
    assert "last_checkpoint" not in session
    assert a.broker.get_current_node("canonical") == b.name
    assert a.broker.get_current_node("ended") == a.broker.get_current_node("other-vm") == "beagle-0"
    assert a.broker.get_current_node("other-node") == "node-c"
    assert a.pools.list_desktops("pool")[0]["node"] == b.name
    assert a.pools.list_active_sessions()[0]["user_id"] == "alice"
    assert not b.broker.list_sessions()
    with b.migration():
        assert a.broker.get_current_node("pool:297") == b.name
    assert a.pools.list_desktops("pool")[0]["node"] == a.name
    assert a.broker.get_current_node("pool:297") == a.name
    events = a.broker.list_handover_events(session_id="pool:297")
    assert len(events) == len({e["migration_id"] for e in events}) == 2
    assert {e["kind"] for e in events} == {"vm_migration"}
    assert {e["target_node"] for e in events} == {a.name, b.name}


def test_session_route_only_changes_after_confirmed_persistent_domain(hosts):
    a, b = hosts
    _session(a)
    with pytest.raises(RuntimeError, match="move failed"), a.migration():
        raise RuntimeError("move failed")
    assert a.broker.get_current_node("pool:297") == "beagle-0"
    b.persistent = False
    with pytest.raises(RuntimeError, match="Waiting for its persistent domain"), a.migration():
        pass
    assert not a.broker.list_handover_events()
    b.persistent = True
    a.new_service()._recover()
    assert a.broker.get_current_node("pool:297") == b.name
    assert len(a.broker.list_handover_events()) == 1


def test_broker_write_failure_retries_without_duplicating_handover(hosts):
    a, b = hosts
    _session(a)
    a.service.confirm_location = Mock(side_effect=OSError("disk full"))
    with pytest.raises(OSError), a.migration():
        pass
    assert not a.provider.departure(VMID)["forwarded"]
    assert a.broker.get_current_node("pool:297") == "beagle-0"
    a.service = a.new_service()
    a.service._recover()
    assert a.provider.departure(VMID)["forwarded"]
    b.drop_finish = True
    with pytest.raises(RuntimeError, match="confirmation is pending"), b.migration():
        pass
    assert a.broker.get_current_node("pool:297") == a.name
    b.drop_finish = False
    b.new_service()._recover()
    assert len(a.broker.list_handover_events()) == 2


def test_recover_after_virsh_finished_before_source_metadata_write(hosts):
    a, b = hosts
    with a.service.transfer(VMID, "beagle-0", "node-b"):
        a.guest, b.guest = "", UUID
        # The destination listener restarts before the caller gets to persist ownership.
        b.new_service()._recover()
        assert b.repo.get(VMID)["node"] == "node-b"
        a.persist(VMID, "beagle-0", "node-b")
    assert a.provider.departure(VMID)["forwarded"]


def test_both_listeners_recover_after_worker_termination(hosts):
    a, b = hosts
    data = a.provider.migration_registration(VMID)
    identity = dict(vmid=VMID, target=b.name, domain_uuid=UUID, migration_id=str(uuid.uuid4()))
    a.provider.record_departure(identity, "beagle-0")
    b.provider.stage_migration(a.name, b.name, {**data, **identity})
    a.guest, b.guest = "", UUID
    a.new_service()._recover()
    assert a.repo.get(VMID)["node"] == b.name
    assert a.provider.departure(VMID)["forwarded"]
    assert b.repo.get(VMID)["node"] == b.name
    b.new_service()._recover()
    assert not list(b.provider.pending_migrations())


def test_failed_migration_releases_reservation_and_source(hosts):
    a, b = hosts
    with pytest.raises(RuntimeError, match="storage"), a.migration():
        raise RuntimeError("storage unavailable")
    assert a.provider.departure(VMID) == {}
    assert not b.provider.has_incoming_migration(VMID)
    assert a.guest == UUID


def test_transient_or_unrelated_domain_is_never_imported(hosts):
    a, b = hosts
    with a.migration():
        b.guest, b.persistent = UUID, False
        b.service._recover()
        assert b.repo.get(VMID) is None
        b.guest, b.persistent = str(uuid.uuid4()), True
        b.service._recover()
        assert b.repo.get(VMID) is None
        b.guest = ""


def test_unreachable_or_conflicting_peer_prevents_virsh_move(hosts):
    a, b = hosts
    b.available = False
    with pytest.raises(ClusterRpcError), a.migration():
        pytest.fail("migration started without its destination")
    b.available = True
    b.provider.create_vm(VMID, {"node": b.name, "name": "existing-guest"})
    with pytest.raises(RuntimeError, match="already exists"), a.migration():
        pytest.fail("migration overwrote a local registration")
    assert not a.provider.departure(VMID)
    assert b.repo.get(VMID)["name"] == "existing-guest"


def test_orphaned_offer_released_only_after_source_confirms_ownership(hosts):
    a, b = hosts
    data = a.provider.migration_registration(VMID)
    b.provider.stage_migration(a.name, b.name, {**data, "migration_id": str(uuid.uuid4())})
    a.available = False
    b.service._recover()
    assert b.provider.has_incoming_migration(VMID)
    a.available = True
    b.service._recover()
    assert not b.provider.has_incoming_migration(VMID)


def test_new_arrival_rejected_when_destination_enters_maintenance(hosts):
    a, b = hosts
    b.service.in_maintenance = lambda node: node == b.name
    with pytest.raises(RuntimeError, match="maintenance"), a.migration():
        pytest.fail("A rejected destination must never receive the domain")
    assert a.guest == UUID
    assert not b.provider.has_incoming_migration(VMID)


def test_rpc_rejects_nonmember_and_wrong_recipient(hosts):
    a, b = hosts
    with pytest.raises(ValueError, match="current remote"):
        b.service.receive({}, SimpleNamespace(common_name="other"))
    with pytest.raises(ValueError, match="different cluster"):
        b.service.receive({"target": "other"}, SimpleNamespace(common_name=a.name))


def test_repair_legacy_migration_requires_both_hosts_and_exact_domain_identity(hosts):
    a, b = hosts
    a.guest, b.guest = "", UUID
    a.persist(VMID, "beagle-0", b.name)
    with pytest.raises(RuntimeError, match="confirmed migration UUID"):
        a.service.repair(VMID, b.name, str(uuid.uuid4()))
    assert not a.provider.departure(VMID)
    assert b.repo.get(VMID) is None
    b.available = False
    with pytest.raises(ClusterRpcError):
        a.service.repair(VMID, b.name, UUID)
    assert not a.provider.departure(VMID)
    b.available = True
    assert a.service.repair(VMID, b.name, UUID)["registered"]
    assert a.service.repair(VMID, b.name, UUID)["registered"]
    assert b.repo.get(VMID)["node"] == b.name
    assert b.provider.get_vm_config(b.name, VMID)["memory"] == 1792
    assert a.provider.departure(VMID)["forwarded"]
    assert b.guest == UUID


def test_repair_rejects_an_independently_registered_destination(hosts):
    a, b = hosts
    a.guest, b.guest = "", UUID
    a.persist(VMID, "beagle-0", b.name)
    b.provider.create_vm(VMID, {"node": b.name, "name": "unrelated"})
    with pytest.raises(RuntimeError, match="separately managed"):
        a.service.repair(VMID, b.name, UUID)
    assert b.repo.get(VMID)["name"] == "unrelated"


def test_migration_waits_for_inflight_source_configuration_change(hosts, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    a, b = hosts
    entered, finish = Event(), Event()
    write = a.provider._write_vm_config

    def slow_write(node, vmid, config):
        entered.set()
        assert finish.wait(5)
        return write(node, vmid, config)

    monkeypatch.setattr(a.provider, "_write_vm_config", slow_write)

    def move():
        with a.migration():
            pass

    with ThreadPoolExecutor(max_workers=2) as workers:
        edit = workers.submit(a.provider.set_vm_options, vmid=VMID, options={"memory": 3008})
        assert entered.wait(5)
        migrating = workers.submit(move)
        try:
            assert not migrating.done()
            assert not b.provider.has_incoming_migration(VMID)
        finally:
            finish.set()
        edit.result(5)
        migrating.result(5)
    assert b.provider.get_vm_config(b.name, VMID)["memory"] == 3008


def test_ha_restart_is_only_requested_on_verified_owner_and_is_idempotent(hosts, monkeypatch):
    a, b = hosts
    calls = []
    real_virsh = b.virsh

    def destination_virsh(*args):
        if args[:1] == ("reboot",):
            calls.append(args)
            return "reboot requested"
        return real_virsh(*args)

    monkeypatch.setattr(b.provider, "_run_virsh", destination_virsh)

    def relocate(*_args):
        with a.migration():
            pass

    for _ in range(2):
        result = a.service.restart_at_destination(VMID, "node-a", "node-b", relocate=relocate)
        assert result["power"] == "reboot_requested"
    assert calls == [("reboot", "beagle-297")]
    assert not a.guest and b.guest == UUID


def test_loss_without_disk_and_ownership_proof_never_starts_local_copy(hosts):
    a, b = hosts
    a.guest = ""
    with pytest.raises(RuntimeError, match="verified destination"):
        a.service.restart_at_destination(VMID, "node-a", "node-b", relocate=Mock(side_effect=AssertionError))
    assert a.repo.get(VMID)["node"] == "beagle-0"
    assert b.repo.get(VMID) is None


def test_drain_selects_writable_local_disks_only(hosts, monkeypatch):
    from subprocess import CompletedProcess

    a, _ = hosts
    xml = """<domain><devices>
      <disk device="disk"><source file="/local/guest.qcow2"/><target dev="vda"/></disk>
      <disk device="disk"><source file="/nfs/guest.qcow2"/><target dev="vdb"/></disk>
      <disk device="disk"><source protocol="rbd"/><target dev="vdc"/></disk>
      <disk device="cdrom"><source file="/local/install.iso"/><target dev="sda"/></disk>
    </devices></domain>"""
    monkeypatch.setattr(a.provider, "_run_virsh", lambda *_args: xml)
    def filesystem(args, **_opts):
        return CompletedProcess(args, 0, "nfs4" if args[-1].startswith("/nfs/") else "ext4", "")
    monkeypatch.setattr("beagle_host_provider.subprocess.run", filesystem)
    assert a.provider.migration_local_disks(VMID) == ["vda"]


def test_stopped_storage_verification_requires_staged_offer_and_same_file(hosts, monkeypatch):
    a, b = hosts
    shared = {"path": "/shared/vm.qcow2", "source": "nfs:/guests", "fstype": "nfs4", "size": 32768, "inode": 701}
    monkeypatch.setattr(a.provider, "offline_shared_files", lambda vmid: [shared])
    monkeypatch.setattr(b.provider, "shared_file_identity", lambda filename: dict(shared, inode=811))
    with pytest.raises(RuntimeError, match="registered destination"):
        a.service.verify_offline_storage(VMID, b.name)
    with pytest.raises(RuntimeError, match="same shared disk files"), a.migration():
        a.service.verify_offline_storage(VMID, b.name)
    assert a.guest == UUID and not b.guest and not b.provider.has_incoming_migration(VMID)
    monkeypatch.setattr(b.provider, "shared_file_identity", lambda filename: shared)
    with a.migration():
        a.service.verify_offline_storage(VMID, b.name)
    assert not a.guest and b.guest == UUID
