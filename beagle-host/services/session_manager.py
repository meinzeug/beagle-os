"""Session Manager — Checkpoint + Live-Transfer für Session-Handover.

GoEnterprise Plan 06, Schritte 1 + 2 + 3
"""
from __future__ import annotations

import ipaddress
import uuid
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from core.persistence.json_state_store import JsonStateStore
from core.repository.session_repository import SessionRepository


@dataclass
class SessionCheckpoint:
    session_id: str
    pool_id: str
    vm_id: int
    user_id: str
    source_node: str
    checkpoint_path: str
    checkpointed_at: str
    status: str = "pending"   # "pending" | "ready" | "restored" | "failed"
    error: str = ""


@dataclass
class SessionTransfer:
    session_id: str
    source_node: str
    target_node: str
    checkpoint_path: str
    started_at: str
    completed_at: str = ""
    status: str = "in_progress"  # "in_progress" | "completed" | "failed"
    error: str = ""
    duration_seconds: float = 0.0


class SessionManagerService:
    """
    Manages session checkpointing and live transfer between nodes.

    Used by Plan 06 (Session Handover) to move running sessions.

    Requires injectable callables for VM operations:
      - save_vm_state(vmid, checkpoint_path) → None
      - restore_vm_state(vmid, checkpoint_path) → None
      - transfer_checkpoint(src_path, target_node, dst_path) → None

    GoEnterprise Plan 06
    """

    STATE_FILE = Path("/var/lib/beagle/session-manager/sessions.json")
    CHECKPOINT_DIR = Path("/var/lib/beagle/session-manager/checkpoints")

    def __init__(
        self,
        state_file: Path | None = None,
        checkpoint_dir: Path | None = None,
        utcnow: Callable[[], str] | None = None,
        monotonic: Callable[[], float] | None = None,
        save_vm_state: Callable[[int, str], None] | None = None,
        restore_vm_state: Callable[[int, str], None] | None = None,
        transfer_checkpoint: Callable[[str, str, str], None] | None = None,
        user_geo_resolver: Callable[[str], dict[str, Any] | None] | None = None,
        audit_event: Callable[[str, str], None] | None = None,
        slow_handover_threshold_seconds: float = 10.0,
        session_repository: SessionRepository | None = None,
    ) -> None:
        self._store = JsonStateStore(
            state_file or self.STATE_FILE,
            default_factory=lambda: {"sessions": {}, "handover_events": [], "handover_alerts": []},
        )
        self._ckpt_dir = checkpoint_dir or self.CHECKPOINT_DIR
        self._ckpt_dir.mkdir(parents=True, exist_ok=True)
        self._utcnow = utcnow or self._default_utcnow
        self._monotonic = monotonic or self._default_monotonic
        self._save_vm_state = save_vm_state
        self._restore_vm_state = restore_vm_state
        self._transfer_checkpoint = transfer_checkpoint
        self._user_geo_resolver = user_geo_resolver
        self._audit_event = audit_event
        self._slow_handover_threshold_seconds = max(0.0, float(slow_handover_threshold_seconds or 0.0))
        self._session_repo: SessionRepository | None = session_repository

    # ------------------------------------------------------------------
    # Session registration
    # ------------------------------------------------------------------

    def register_session(
        self,
        *,
        session_id: str,
        pool_id: str,
        vm_id: int,
        user_id: str,
        node_id: str,
    ) -> dict[str, Any]:
        """Register a new active session so it can be checkpointed/transferred."""
        geo_routing = None
        if self._user_geo_resolver is not None:
            try:
                resolved = self._user_geo_resolver(user_id)
                if isinstance(resolved, dict):
                    geo_routing = resolved
            except Exception:
                geo_routing = None
        entry = {
            "session_id": session_id,
            # A pool reuses its session ID after release, even within a second.
            "lease_id": uuid.uuid4().hex,
            "pool_id": pool_id,
            "vm_id": vm_id,
            "user_id": user_id,
            "current_node": node_id,
            "started_at": self._utcnow(),
            "status": "active",
            "checkpoints": [],
            "transfers": [],
        }
        if geo_routing:
            entry["session_geo_routing"] = geo_routing
        self._update(lambda state: state["sessions"].update({session_id: entry}))
        return entry

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        return self._load()["sessions"].get(session_id)

    def get_current_node(self, session_id: str) -> str:
        """Return current node for a session (for client redirect after transfer)."""
        s = self.get_session(session_id)
        if not s:
            raise KeyError(f"Session {session_id!r} not found")
        return str(s.get("current_node", ""))

    def find_active_session(
        self,
        *,
        session_id: str = "",
        vm_id: int = 0,
        user_id: str = "",
    ) -> dict[str, Any] | None:
        session_key = str(session_id or "").strip()
        user_key = str(user_id or "").strip()
        vmid = int(vm_id or 0)
        sessions = self._load()["sessions"]
        for key, session in sessions.items():
            if session_key and key != session_key:
                continue
            if str(session.get("status") or "") != "active":
                continue
            if vmid > 0 and int(session.get("vm_id") or 0) != vmid:
                continue
            if user_key and str(session.get("user_id") or "").strip() != user_key:
                continue
            return session
        return None

    def confirm_vm_location(
        self, vmid: int, sources: tuple[str, ...], target: str, migration_id: str
    ) -> None:
        """Follow an acknowledged domain move without restoring a checkpoint."""
        if not target or not migration_id or (self._session_repo is None and not self._store.exists()):
            return
        moved = []

        def redirect(state):
            for session in state["sessions"].values():
                if session.get("status") != "active" or int(session.get("vm_id") or 0) != vmid:
                    continue
                source = session.get("current_node") or ""
                if source == target or (source and source not in sources):
                    continue
                history = session.setdefault("transfers", [])
                if any(entry.get("migration_id") == migration_id for entry in history):
                    continue
                session["current_node"] = target
                session.pop("last_checkpoint", None)
                event = {
                    "kind": "vm_migration", "migration_id": migration_id,
                    "session_id": session["session_id"], "vm_id": vmid,
                    "pool_id": session.get("pool_id", ""), "user_id": session.get("user_id", ""),
                    "source_node": source, "target_node": target, "status": "completed",
                    "completed_at": self._utcnow(),
                }
                history.append(event)
                state["handover_events"].append(event)
                moved.append(session["session_id"])

        self._update(redirect)
        for _ in moved:
            self._emit_audit("session_vm_migration_confirmed", "success")

    def set_session_geo_routing(self, session_id: str, geo_routing: dict[str, Any] | None) -> dict[str, Any]:
        key = str(session_id or "").strip()

        def change(state):
            session = state["sessions"].get(key)
            if not isinstance(session, dict):
                raise KeyError(f"Session {session_id!r} not found")
            if isinstance(geo_routing, dict) and geo_routing:
                session["session_geo_routing"] = geo_routing
            else:
                session.pop("session_geo_routing", None)

        return self._update(change)["sessions"][key]

    # ------------------------------------------------------------------
    # Checkpoint (Plan 06, Schritt 1)
    # ------------------------------------------------------------------

    def checkpoint_session(self, session_id: str) -> SessionCheckpoint:
        """
        Save VM state to disk (virsh managedsave equivalent).
        Requires save_vm_state injectable.
        """
        return self._checkpoint(self._active_session(session_id))

    def _active_session(self, session_id: str) -> dict[str, Any]:
        session = self.get_session(session_id)
        if not session:
            raise KeyError(f"Session {session_id!r} not found")
        if session.get("status") != "active":
            raise ValueError(f"Session {session_id!r} is not active")
        return session

    @staticmethod
    def _same_lease(current, expected) -> bool:
        fields = ("lease_id", "started_at", "vm_id", "pool_id", "user_id", "current_node")
        return bool(
            current and current.get("status") == "active"
            and all(current.get(key) == expected.get(key) for key in fields)
        )

    def _checkpoint(self, s: dict[str, Any]) -> SessionCheckpoint:
        session_id = s["session_id"]
        if not session_id or Path(session_id).name != session_id or session_id in (".", ".."):
            raise ValueError("Invalid session ID for checkpoint")
        checkpoint_path = str(self._ckpt_dir / f"{session_id}.checkpoint")
        ckpt = SessionCheckpoint(
            session_id=session_id,
            pool_id=s.get("pool_id", ""),
            vm_id=int(s.get("vm_id", 0)),
            user_id=s.get("user_id", ""),
            source_node=s.get("current_node", ""),
            checkpoint_path=checkpoint_path,
            checkpointed_at=self._utcnow(),
        )

        if self._save_vm_state:
            try:
                self._save_vm_state(ckpt.vm_id, checkpoint_path)
                ckpt = SessionCheckpoint(**{**asdict(ckpt), "status": "ready"})
            except Exception as e:
                ckpt = SessionCheckpoint(**{**asdict(ckpt), "status": "failed", "error": str(e)})  # type: ignore[call-arg]
        else:
            # No provider: mark ready (used in tests / offline mode)
            ckpt = SessionCheckpoint(**{**asdict(ckpt), "status": "ready"})

        def record(state):
            current = state["sessions"].get(session_id)
            if not self._same_lease(current, s):
                raise RuntimeError("Session changed during checkpoint")
            current.setdefault("checkpoints", []).append(asdict(ckpt))
            current["last_checkpoint"] = asdict(ckpt)

        self._update(record)
        return ckpt

    # ------------------------------------------------------------------
    # Transfer (Plan 06, Schritt 2)
    # ------------------------------------------------------------------

    def transfer_session(self, session_id: str, target_node: str) -> SessionTransfer:
        """Transfer a session checkpoint, then publish the new location."""
        session = self._active_session(session_id)
        target_node = str(target_node or "").strip()
        if not target_node:
            raise ValueError("A target node is required")
        started_ts = self._monotonic()
        transfer = SessionTransfer(
            session_id=session_id,
            source_node=str(session.get("current_node") or ""),
            target_node=target_node,
            checkpoint_path="",
            started_at=self._utcnow(),
        )
        event = {
            "session_id": session_id,
            "pool_id": str(session.get("pool_id") or ""),
            "user_id": str(session.get("user_id") or ""),
            "source_node": transfer.source_node,
            "target_node": target_node,
            "started_at": transfer.started_at,
        }

        def start(state):
            if not self._same_lease(state["sessions"].get(session_id), session):
                raise RuntimeError("Session changed before handover")
            state["handover_events"].append({**event, "status": "started"})

        self._update(start)
        self._emit_audit("session_handover_started", "success")

        checkpoint_error = None
        try:
            checkpoint = session.get("last_checkpoint") or {}
            if checkpoint.get("status") != "ready" or checkpoint.get("source_node") != transfer.source_node:
                checkpoint = asdict(self._checkpoint(session))
            if checkpoint["status"] != "ready":
                raise RuntimeError(f"Checkpoint failed for session {session_id!r}")
            transfer.checkpoint_path = checkpoint["checkpoint_path"]
        except Exception as exc:
            checkpoint_error = exc
            transfer.status = "failed"
            transfer.error = str(exc)

        if checkpoint_error is None:
            try:
                path = transfer.checkpoint_path
                if self._transfer_checkpoint:
                    self._transfer_checkpoint(path, target_node, path)
                if self._restore_vm_state:
                    if not self._same_lease(self.get_session(session_id), session):
                        raise RuntimeError("Session changed before restore")
                    self._restore_vm_state(int(session.get("vm_id") or 0), path)
                transfer.status = "completed"
            except Exception as exc:
                transfer.status = "failed"
                transfer.error = str(exc)

        transfer.duration_seconds = max(0.0, self._monotonic() - started_ts)
        transfer.completed_at = self._utcnow()

        def finish(state):
            current = state["sessions"].get(session_id)
            same_lease = self._same_lease(current, session)
            if not same_lease:
                transfer.status = "failed"
                transfer.error = "Session changed during handover"
            else:
                current.pop("last_checkpoint", None)
                current.setdefault("transfers", []).append(asdict(transfer))
                if transfer.status == "completed":
                    current["current_node"] = target_node
            state["handover_events"].append({
                **event, "status": transfer.status, "completed_at": transfer.completed_at,
                "duration_seconds": transfer.duration_seconds, "error": transfer.error,
            })
            threshold = self._slow_handover_threshold_seconds
            if transfer.status == "completed" and 0 < threshold < transfer.duration_seconds:
                state["handover_alerts"].append({
                    "session_id": session_id,
                    "user_id": event["user_id"],
                    "severity": "warning",
                    "metric": "handover_duration_seconds",
                    "threshold": threshold,
                    "current_value": transfer.duration_seconds,
                    "message": f"session {session_id} handover took {transfer.duration_seconds:.2f}s > {threshold:.2f}s",
                    "fired_at": transfer.completed_at,
                })

        self._update(finish)
        self._emit_audit(f"session_handover_{transfer.status}", "success" if transfer.status == "completed" else "error")
        if checkpoint_error is not None:
            raise checkpoint_error
        return transfer

    # ------------------------------------------------------------------
    # Session end
    # ------------------------------------------------------------------

    def end_session(self, session_id: str) -> dict[str, Any]:
        def end(state):
            session = state["sessions"].get(session_id)
            if not session:
                raise KeyError(f"Session {session_id!r} not found")
            session.update(status="ended", ended_at=self._utcnow())
            session.pop("last_checkpoint", None)

        return self._update(end)["sessions"][session_id]

    def list_sessions(self, status: str | None = None) -> list[dict[str, Any]]:
        sessions = list(self._load()["sessions"].values())
        if status:
            sessions = [s for s in sessions if s.get("status") == status]
        return sessions

    def list_handover_events(
        self,
        *,
        session_id: str = "",
        user_id: str = "",
        status: str = "",
        only_alerting: bool = False,
    ) -> list[dict[str, Any]]:
        session_key = str(session_id or "").strip()
        user_key = str(user_id or "").strip()
        status_key = str(status or "").strip().lower()
        items = self._load()["handover_events"]
        result: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if session_key and str(item.get("session_id") or "").strip() != session_key:
                continue
            if user_key and str(item.get("user_id") or "").strip() != user_key:
                continue
            if status_key and str(item.get("status") or "").strip().lower() != status_key:
                continue
            if only_alerting and float(item.get("duration_seconds") or 0.0) <= self._slow_handover_threshold_seconds:
                continue
            result.append(dict(item))
        result.sort(key=lambda item: str(item.get("started_at") or item.get("completed_at") or ""), reverse=True)
        return result

    def list_handover_alerts(self, *, session_id: str = "", user_id: str = "") -> list[dict[str, Any]]:
        session_key = str(session_id or "").strip()
        user_key = str(user_id or "").strip()
        items = self._load()["handover_alerts"]
        result: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if session_key and str(item.get("session_id") or "").strip() != session_key:
                continue
            if user_key and str(item.get("user_id") or "").strip() != user_key:
                continue
            result.append(dict(item))
        result.sort(key=lambda item: str(item.get("fired_at") or ""), reverse=True)
        return result

    def evaluate_geo_handover(self, session_id: str, *, client_ip: str) -> dict[str, Any]:
        session = self.get_session(session_id)
        if session is None:
            raise KeyError(f"Session {session_id!r} not found")
        geo = session.get("session_geo_routing") if isinstance(session.get("session_geo_routing"), dict) else {}
        if not geo or not bool(geo.get("enabled")):
            return {
                "session_id": session_id,
                "matched_site": "",
                "target_node": "",
                "current_node": str(session.get("current_node") or ""),
                "should_handover": False,
            }
        matched_site = ""
        target_node = ""
        ip = ipaddress.ip_address(str(client_ip or "").strip())
        sites = geo.get("sites") if isinstance(geo.get("sites"), dict) else {}
        for site_name, raw_site in sites.items():
            if not isinstance(raw_site, dict):
                continue
            cidrs = raw_site.get("cidrs") if isinstance(raw_site.get("cidrs"), list) else []
            for cidr in cidrs:
                try:
                    if ip in ipaddress.ip_network(str(cidr).strip(), strict=False):
                        matched_site = str(site_name or "").strip()
                        target_node = str(raw_site.get("target_node") or "").strip()
                        break
                except ValueError:
                    continue
            if matched_site:
                break
        current_node = str(session.get("current_node") or "")
        return {
            "session_id": session_id,
            "matched_site": matched_site,
            "target_node": target_node,
            "current_node": current_node,
            "should_handover": bool(matched_site and target_node and current_node and current_node != target_node),
        }

    def apply_geo_handover(self, session_id: str, *, client_ip: str) -> dict[str, Any]:
        decision = self.evaluate_geo_handover(session_id, client_ip=client_ip)
        if not bool(decision.get("should_handover")):
            return {"ok": False, **decision}
        transfer = self.transfer_session(session_id, str(decision.get("target_node") or ""))
        return {"ok": transfer.status == "completed", **decision, "transfer": asdict(transfer)}

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _load(self, state: dict[str, Any] | None = None) -> dict[str, Any]:
        if state is None:
            state = self._store.load()
        sessions = state.setdefault("sessions", {})
        state.setdefault("handover_events", [])
        state.setdefault("handover_alerts", [])
        if self._session_repo is not None:
            for row in self._session_repo.list():
                sid = row.get("session_id")
                if sid and sid not in sessions:
                    row.setdefault("vm_id", row.get("vmid"))
                    row.setdefault("current_node", row.get("node_id", ""))
                    sessions[sid] = row
        return state

    def _update(self, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        # HTTP workers and the migration listener can run in separate
        # processes. Never write back a snapshot taken before a provider call.
        def apply(state):
            self._load(state)
            before = deepcopy(state["sessions"]) if self._session_repo is not None else {}
            change(state)
            if self._session_repo is not None:
                for sid, session in state["sessions"].items():
                    if before.get(sid) == session:
                        continue
                    self._session_repo.save({
                        **session, "node_id": session.get("current_node"), "vmid": session.get("vm_id")
                    })

        return self._store.update(apply)

    def _emit_audit(self, event_type: str, outcome: str) -> None:
        if self._audit_event is None:
            return
        try:
            self._audit_event(event_type, outcome)
        except Exception:
            return

    @staticmethod
    def _default_utcnow() -> str:
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _default_monotonic() -> float:
        import time
        return time.monotonic()
