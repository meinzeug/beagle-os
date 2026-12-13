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


def _route_vm(host):
    return SimpleNamespace(vmid=VMID, node=host.repo.get(VMID)["node"])


def _install_route(host, address="10.8.0.5"):
    host.provider._libvirt_guest_ipv4 = Mock(return_value=address)
    host.service.stream_route = Mock(return_value={
        "stream_host": f"{host.name}.example.org",
        "beagle_stream_client_local_host": address,
        "beagle_stream_client_port": 50123,
        "ignore_secret": "local-only",
    })


def test_stream_route_follows_acknowledged_migration_and_reverse_without_full_profiles(hosts):
    a, b = hosts
    _install_route(a, "10.1.0.6")
    _install_route(b)
    local = Mock(return_value={"stream_host": "initial"})
    assert a.service.stream_profile(_route_vm(a), local) == {"stream_host": "initial"}
    local.reset_mock()
    with a.migration():
        pass
    a.service.request = Mock(wraps=a.request)
    first = a.service.stream_profile(_route_vm(a), local)
    assert first == {
        "stream_host": "node-b.example.org", "beagle_stream_client_local_host": "10.8.0.5",
        "beagle_stream_client_port": "50123",
    }
    args = a.service.request.call_args.kwargs
    assert args["params"]["operation"] == "stream-route"
    assert set(args["params"]) == {"operation", "target", "vmid", "migration_id", "domain_uuid"}
    assert args["cert_path"] == "cert" and args["ca_cert_path"] == "ca"
    assert b.service.stream_profile(_route_vm(b), local) == first
    with b.migration():
        pass
    assert a.service.stream_profile(_route_vm(a), local)["stream_host"] == "node-a.example.org"
    assert b.service.stream_profile(_route_vm(b), local)["beagle_stream_client_local_host"] == "10.1.0.6"
    local.assert_not_called()


@pytest.mark.parametrize("reason", [
    "offline", "unconfirmed", "wrong-domain", "wrong-receipt", "wrong-member", "wrong-target",
    "stopped", "transient", "no-address", "another-move", "reply-changed", "bad-port", "bad-host",
])
def test_stream_route_never_falls_back_to_departed_host(hosts, reason):
    from migration_registration import StreamRouteUnavailable

    a, b = hosts
    _install_route(b)
    with a.migration():
        pass
    vm = _route_vm(a)
    if reason == "offline":
        b.available = False
    elif reason == "unconfirmed":
        a.provider.departure = Mock(return_value={**a.provider.departure(VMID), "forwarded": False})
    elif reason == "wrong-domain":
        b.guest = str(uuid.uuid4())
    elif reason in {"wrong-receipt", "wrong-member"}:
        config = b.provider.get_vm_config(b.name, VMID)
        field = "source" if reason == "wrong-member" else "migration_id"
        config["beagle-migration-registration"][field] = str(uuid.uuid4())
        b.provider._write_vm_config(b.name, VMID, config)
    elif reason == "wrong-target":
        vm.node = "node-c"
    elif reason == "stopped":
        b.provider._run_virsh = lambda *args: "shut off" if args[0] == "domstate" else b.virsh(*args)
    elif reason == "transient":
        b.persistent = False
    elif reason == "no-address":
        b.provider._libvirt_guest_ipv4.return_value = ""
    elif reason == "another-move":
        with pytest.raises(RuntimeError, match="cancelled"), b.service.transfer(VMID, b.name, a.name):
            with pytest.raises(StreamRouteUnavailable):
                a.service.stream_profile(vm, lambda _: pytest.fail("stale route returned"))
            raise RuntimeError("cancelled")
        return
    elif reason == "reply-changed":
        def return_home(**kwargs):
            result = a.request(**kwargs)
            with b.migration():
                pass
            return result
        a.service.request = return_home
    elif reason == "bad-port":
        b.service.stream_route.return_value["beagle_stream_client_port"] = "65536"
    elif reason == "bad-host":
        b.service.stream_route.return_value["stream_host"] = "stale/host\ninjected"
    with pytest.raises(StreamRouteUnavailable):
        a.service.stream_profile(vm, lambda _: pytest.fail("stale route returned"))


def test_route_rpc_returns_only_current_addresses_to_matching_sender(hosts):
    a, b = hosts
    _install_route(b)
    with a.migration():
        pass
    params = {**a.provider.departure(VMID), "operation": "stream-route"}
    assert set(b.service.receive(params, SimpleNamespace(common_name=a.name))) == {
        "stream_host", "beagle_stream_client_local_host", "beagle_stream_client_port",
    }
    with pytest.raises(ValueError):
        b.service.receive(params, SimpleNamespace(common_name="other"))
    with pytest.raises(RuntimeError):
        b.service.receive({**params, "migration_id": str(uuid.uuid4())}, SimpleNamespace(common_name=a.name))


def test_migration_and_route_over_mutual_tls_with_role_check(hosts, tmp_path):
    from ca_manager import ClusterCaService
    from cluster_rpc import ClusterRpcService
    from migration_registration import StreamRouteUnavailable

    a, b = hosts
    _install_route(b)
    ca = ClusterCaService(data_dir=tmp_path / "ca")
    server_cert = ca.issue_node_certificate(node_name=b.name, subject_alt_names=["IP:127.0.0.1"])

    def client(name):
        cert = ca.issue_node_certificate(node_name=name)
        return tuple(Path(cert[k]) for k in ("cert_path", "key_path", "ca_cert_path"))

    rpc = ClusterRpcService(node_name=b.name, methods={"cluster.vm.migration-registration": b.service.receive})
    server, thread = rpc.serve_in_thread(
        host="127.0.0.1", port=0, ca_cert_path=Path(server_cert["ca_cert_path"]),
        cert_path=Path(server_cert["cert_path"]), key_path=Path(server_cert["key_path"]),
    )
    try:
        url = f"https://127.0.0.1:{server.server_port}/rpc"
        a.members.remote_members = lambda: [{"name": b.name, "rpc_url": url}]
        a.service.request = ClusterRpcService.request_json
        a.service.credentials = Mock(return_value=client(a.name))
        with a.migration():
            pass
        route = a.service.stream_profile(_route_vm(a), None)
        assert route["stream_host"] == "node-b.example.org"
        assert route["beagle_stream_client_local_host"] == "10.8.0.5"
        a.service.credentials.return_value = client("removed-member")
        with pytest.raises(StreamRouteUnavailable):
            a.service.stream_profile(_route_vm(a), None)
        b.service.stream_route.assert_called_once()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_public_stream_port_cannot_collide_after_a_roundtrip(hosts, monkeypatch, tmp_path):
    import importlib.util
    from unittest.mock import patch
    from migration_registration import StreamRouteUnavailable

    a, b = hosts
    # Constructing the real endpoint surface also opens the device registry.
    # Isolate both paths before the registry captures its module-level defaults.
    manager = tmp_path / "manager"
    monkeypatch.setenv("BEAGLE_MANAGER_DATA_DIR", str(manager))
    monkeypatch.setenv("BEAGLE_STATE_DB_PATH", str(manager / "state.db"))
    monkeypatch.syspath_prepend(str(ROOT / "beagle-host" / "bin"))
    spec = importlib.util.spec_from_file_location(
        "service_registry_migration", ROOT / "beagle-host" / "services" / "service_registry.py",
    )
    registry = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, registry)
    with patch("registry.create_provider", return_value=a.provider):
        spec.loader.exec_module(registry)
    # This runtime class keeps an independent default for its JSON state.
    # Do not let the isolated test create directories under /var/lib.
    monkeypatch.setattr(registry.DeviceRegistryService, "STATE_FILE", manager / "device-registry.json")
    monkeypatch.setattr(registry.AttestationService, "STATE_FILE", manager / "attestation.json")
    monkeypatch.setattr(registry.MDMPolicyService, "STATE_FILE", manager / "mdm-policies.json")
    monkeypatch.setattr(registry.FleetTelemetryService, "STATE_DIR", manager / "fleet-telemetry")

    assert registry.endpoint_http_surface_service()._build_vm_profile is registry._desktop_stream_profile
    assert registry.stream_http_surface_service()._build_vm_profile is registry._desktop_stream_profile
    assert (manager / "state.db").is_file()
    monkeypatch.setattr(registry, "MIGRATION_REGISTRATION", a.service)
    monkeypatch.setattr(registry, "current_public_stream_host", lambda: "node-a.example.org")
    monkeypatch.setattr(registry, "resolve_public_stream_host", lambda host: host)
    monkeypatch.setattr(registry, "list_vms", lambda **kwargs: [_route_vm(a)])
    monkeypatch.setattr(registry, "VM_PROFILE_SERVICE", None)
    mapping = {"beagle-0:297": 50030}
    monkeypatch.setattr(registry, "load_public_streams", lambda: dict(mapping))
    a.provider._libvirt_guest_ipv4 = Mock(return_value="10.1.0.6")
    a.service.stream_route = registry._registered_desktop_route
    cfg = a.provider.get_vm_config("beagle-0", VMID)
    cfg["description"] = "beagle-public-beagle-stream-client-port: 50030\nbeagle-public-stream-host: stale.example.org"
    a.provider._write_vm_config("beagle-0", VMID, cfg)
    with a.migration():
        pass
    with b.migration():
        pass
    assert registry._desktop_stream_profile(_route_vm(a))["stream_host"] == "node-a.example.org"
    mapping["node-a:298"] = 50030
    with pytest.raises(StreamRouteUnavailable):
        registry._desktop_stream_profile(_route_vm(a))
    mapping.clear()
    mapping["node-c:297"] = 50030
    with pytest.raises(StreamRouteUnavailable):
        registry._desktop_stream_profile(_route_vm(a))
