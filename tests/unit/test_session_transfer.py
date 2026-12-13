"""Tests for Session Transfer (GoEnterprise Plan 06, Schritt 2)."""
import sys
from pathlib import Path
import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR / "beagle-host" / "services") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "beagle-host" / "services"))

from session_manager import SessionManagerService


def make_svc(tmp_path: Path, **kwargs) -> SessionManagerService:
    return SessionManagerService(
        state_file=tmp_path / "sessions.json",
        checkpoint_dir=tmp_path / "checkpoints",
        utcnow=lambda: "2026-04-25T12:00:00Z",
        **kwargs,
    )


def register(svc: SessionManagerService, session_id: str = "s-001", node_id: str = "node-1"):
    return svc.register_session(
        session_id=session_id,
        pool_id="pool-desktop",
        vm_id=100,
        user_id="alice",
        node_id=node_id,
    )


def test_transfer_updates_current_node(tmp_path):
    svc = make_svc(tmp_path)
    register(svc)
    transfer = svc.transfer_session("s-001", target_node="node-2")
    assert transfer.status == "completed"
    assert svc.get_current_node("s-001") == "node-2"


def test_transfer_calls_transfer_and_restore(tmp_path):
    transferred = []
    restored = []

    svc = make_svc(
        tmp_path,
        transfer_checkpoint=lambda src, tgt, dst: transferred.append((src, tgt, dst)),
        restore_vm_state=lambda vmid, path: restored.append((vmid, path)),
    )
    register(svc)
    transfer = svc.transfer_session("s-001", target_node="node-2")
    assert transfer.status == "completed"
    assert len(transferred) == 1
    assert transferred[0][1] == "node-2"
    assert len(restored) == 1
    assert restored[0][0] == 100


def test_transfer_unknown_session_raises(tmp_path):
    svc = make_svc(tmp_path)
    with pytest.raises(KeyError):
        svc.transfer_session("nonexistent", "node-2")


def test_transfer_stored_in_session(tmp_path):
    svc = make_svc(tmp_path)
    register(svc)
    svc.transfer_session("s-001", "node-2")
    s = svc.get_session("s-001")
    assert len(s["transfers"]) == 1
    assert s["transfers"][0]["target_node"] == "node-2"


def test_transfer_failure_on_restore_error(tmp_path):
    def failing_restore(vmid, path):
        raise RuntimeError("VM restore failed")

    svc = make_svc(tmp_path, restore_vm_state=failing_restore)
    register(svc)
    transfer = svc.transfer_session("s-001", "node-2")
    assert transfer.status == "failed"
    assert "VM restore failed" in transfer.error


def test_transfer_from_original_node(tmp_path):
    svc = make_svc(tmp_path)
    register(svc, node_id="node-1")
    transfer = svc.transfer_session("s-001", "node-3")
    assert transfer.source_node == "node-1"
    assert transfer.target_node == "node-3"


def test_multiple_transfers(tmp_path):
    svc = make_svc(tmp_path)
    register(svc, node_id="node-1")
    svc.transfer_session("s-001", "node-2")
    svc.transfer_session("s-001", "node-3")
    assert svc.get_current_node("s-001") == "node-3"
    s = svc.get_session("s-001")
    assert len(s["transfers"]) == 2
    assert [c["source_node"] for c in s["checkpoints"]] == ["node-1", "node-2"]


def test_checkpoint_failure_records_failed_handover(tmp_path):
    def failing_save(vmid, path):
        raise RuntimeError("disk full")

    audits = []
    svc = make_svc(tmp_path, save_vm_state=failing_save, audit_event=lambda *a: audits.append(a))
    register(svc)
    with pytest.raises(RuntimeError, match="Checkpoint failed"):
        svc.transfer_session("s-001", "node-2")
    assert svc.get_current_node("s-001") == "node-1"
    events = svc.list_handover_events(status="failed")
    assert len(events) == 1 and events[0]["target_node"] == "node-2"
    assert svc.get_session("s-001")["transfers"][-1]["status"] == "failed"
    assert audits[-1] == ("session_handover_failed", "error")


def test_ended_session_cannot_be_transferred(tmp_path):
    svc = make_svc(tmp_path)
    register(svc)
    svc.end_session("s-001")
    with pytest.raises(ValueError, match="active"):
        svc.transfer_session("s-001", "node-2")
    assert svc.get_current_node("s-001") == "node-1"


def test_release_and_reassignment_while_in_flight_do_not_restore_previous_lease(tmp_path):
    worker = make_svc(tmp_path)
    restored = []

    def reassign(*_):
        worker.end_session("s-001")
        # The pool can hand out the same composite ID in the same second.
        register(worker)

    broker = make_svc(tmp_path, transfer_checkpoint=reassign, restore_vm_state=lambda *args: restored.append(args))
    register(broker)
    assert broker.transfer_session("s-001", "node-2").status == "failed"
    assert restored == []
    current = worker.get_session("s-001")
    assert current["current_node"] == "node-1"
    assert current["transfers"] == current["checkpoints"] == []
    assert len(worker.list_handover_events(status="failed")) == 1


def test_unrelated_registration_survives_provider_calls(tmp_path):
    writer = make_svc(tmp_path)
    broker = make_svc(tmp_path, save_vm_state=lambda *_: register(writer, "s-002"),
                      restore_vm_state=lambda *_: register(writer, "s-003"))
    register(broker)
    assert broker.transfer_session("s-001", "node-2").status == "completed"
    assert {s["session_id"] for s in writer.list_sessions()} == {"s-001", "s-002", "s-003"}


def test_checkpoint_only_uses_a_single_filename(tmp_path):
    calls = []
    broker = make_svc(tmp_path, save_vm_state=lambda *a: calls.append(a))
    register(broker, "outside/directory")
    with pytest.raises(ValueError, match="Invalid session ID"):
        broker.checkpoint_session("outside/directory")
    assert not calls
