from __future__ import annotations

import re
from http import HTTPStatus
from threading import RLock
from typing import Any, Callable


_FIRSTBOOT_STAGES = {
    "indexes": "Ubuntu aktualisiert die Paketlisten.",
    "system": "Ubuntu installiert den Kernel und die Gerätetreiber.",
    "desktop": "Die Desktop-Umgebung wird eingerichtet.",
    "apps": "Die ausgewählten Anwendungen werden installiert.",
    "stream": "Streaming und Geräteweiterleitung werden eingerichtet.",
    "ready-check": "Der Streaming-Dienst wird geprüft.",
}


class PublicUbuntuInstallSurfaceService:
    def __init__(
        self,
        *,
        cancel_scheduled_ubuntu_beagle_vm_restart: Callable[[dict[str, Any]], dict[str, Any] | None],
        finalize_ubuntu_beagle_install: Callable[..., dict[str, Any]],
        load_ubuntu_beagle_state: Callable[[str], dict[str, Any] | None],
        prepare_ubuntu_beagle_firstboot: Callable[[dict[str, Any]], dict[str, Any]],
        save_ubuntu_beagle_state: Callable[[str, dict[str, Any]], dict[str, Any]],
        service_name: str,
        utcnow: Callable[[], str],
        version: str,
    ) -> None:
        self._cancel_scheduled_ubuntu_beagle_vm_restart = cancel_scheduled_ubuntu_beagle_vm_restart
        self._finalize_ubuntu_beagle_install = finalize_ubuntu_beagle_install
        self._load_ubuntu_beagle_state = load_ubuntu_beagle_state
        self._prepare_ubuntu_beagle_firstboot = prepare_ubuntu_beagle_firstboot
        self._save_ubuntu_beagle_state = save_ubuntu_beagle_state
        self._service_name = str(service_name or "beagle-control-plane")
        self._utcnow = utcnow
        self._version = str(version or "")
        # Serialize callbacks for the same installation, including retries while
        # finalization is still running. Unknown tokens cannot grow this table.
        self._locks = tuple(RLock() for _ in range(64))

    def callback_lock(self, token: str) -> RLock:
        """Also guard reconciliation when the guest agent finds a completion marker."""
        return self._locks[hash(token) % len(self._locks)]

    @staticmethod
    def _json_response(status: HTTPStatus, payload: dict[str, Any]) -> dict[str, Any]:
        return {"kind": "json", "status": status, "payload": payload}

    def _envelope(self, **payload: Any) -> dict[str, Any]:
        return {
            "service": self._service_name,
            "version": self._version,
            "generated_at": self._utcnow(),
            **payload,
        }

    def route_post(
        self,
        path: str,
        *,
        query: dict[str, list[str]],
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        match = re.fullmatch(
            r"/api/v1/public/ubuntu-install/([A-Za-z0-9._~-]+)/(complete|prepare-firstboot|failed|progress)",
            path,
        )
        if not match:
            return None
        token, action = match.groups()
        with self.callback_lock(token):
            state = self._load_ubuntu_beagle_state(token)
            if state is None:
                return self._json_response(HTTPStatus.NOT_FOUND, {"ok": False, "error": "ubuntu install token not found"})
            return self._callback(token, action, state, query, payload if isinstance(payload, dict) else {})

    @staticmethod
    def _clear_failure(state: dict[str, Any]) -> None:
        state.pop("failed_at", None)
        state.pop("error", None)

    def _acknowledge(self, state: dict[str, Any], *, include_cleanup: bool = False) -> dict[str, Any]:
        # A guest only needs an acknowledgement. The persisted state may also
        # hold credentials, bearer tokens and host-private configuration.
        keys = ["vmid", "status", "phase", "stage", "updated_at", "completed_at"]
        if state.get("status") == "failed":
            keys.extend(("failed_at", "message", "error"))
        summary = {k: state[k] for k in keys if isinstance(state.get(k), (str, int))}
        response = self._envelope(ok=True, ubuntu_beagle_install=summary)
        if include_cleanup:
            cleanup = state.get("cleanup")
            response["cleanup"] = {
                k: cleanup[k] for k in ("vmid", "cleanup", "restart") if isinstance(cleanup.get(k), (str, int))
            } if isinstance(cleanup, dict) else None
        return self._json_response(HTTPStatus.OK, response)

    def _callback(
        self,
        token: str,
        action: str,
        state: dict[str, Any],
        query: dict[str, list[str]],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        status = str(state.get("status", "")).strip().lower()
        phase = str(state.get("phase", "")).strip().lower()
        if status == "completed":
            if action in ("progress", "failed"):
                return self._json_response(HTTPStatus.OK, self._envelope(ok=True, ignored=True))
            # Heal records created by older hosts without finalizing twice.
            if any(k in state for k in ("failed_at", "error", "stage")):
                self._clear_failure(state)
                state.pop("stage", None)
                self._save_ubuntu_beagle_state(token, state)
            return self._acknowledge(state, include_cleanup=action == "prepare-firstboot")

        if action == "progress":
            stage = payload.get("stage")
            if not isinstance(stage, str) or stage not in _FIRSTBOOT_STAGES:
                return self._json_response(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "unknown firstboot stage"})
            if phase != "firstboot" or status not in {"installing", "failed"}:
                return self._json_response(HTTPStatus.OK, self._envelope(ok=True, ignored=True))
            self._clear_failure(state)
            state.update(status="installing", stage=stage, message=_FIRSTBOOT_STAGES[stage])
        elif action == "complete":
            if phase == "awaiting-installer-shutdown":
                return self._json_response(HTTPStatus.CONFLICT, {"ok": False, "error": "installer shutdown pending"})
            restart = str((query.get("restart") or ["1"])[0]).strip().lower() not in {"0", "false", "no", "off"}
            try:
                state["cleanup"] = self._finalize_ubuntu_beagle_install(state, restart=restart)
            except Exception:
                return self._json_response(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "failed to finalize install"})
            cancelled_restart = self._cancel_scheduled_ubuntu_beagle_vm_restart(state)
            if cancelled_restart:
                state["host_restart_cancelled"] = cancelled_restart
            self._clear_failure(state)
            state.pop("stage", None)
            state.update(status="completed", phase="complete", completed_at=self._utcnow())
            state["message"] = (
                "Ubuntu ist installiert. Boot-Medien wurden entfernt und die VM wurde neu gestartet."
                if restart
                else "Ubuntu ist installiert. Boot-Medien wurden entfernt und der Gast startet selbst neu."
            )
        elif action == "prepare-firstboot":
            # Never restart an active firstboot, including a retry after an error.
            if phase in {"awaiting-installer-shutdown", "firstboot"} and status in {"installing", "failed"}:
                return self._acknowledge(state, include_cleanup=True)
            try:
                state["cleanup"] = self._prepare_ubuntu_beagle_firstboot(state)
            except Exception:
                return self._json_response(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "failed to prepare first boot"})
            self._clear_failure(state)
        else:
            failed_phase = str(payload.get("phase") or "firstboot").strip().lower()
            # A delayed installer error must not roll back an active firstboot.
            if failed_phase == "autoinstall" and (status != "installing" or phase not in {"autoinstall", "awaiting-installer-shutdown"}):
                return self._json_response(HTTPStatus.OK, self._envelope(ok=True, ignored=True))
            if failed_phase not in {"autoinstall", "firstboot"}:
                return self._json_response(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "unknown installation phase"})
            state.update(status="failed", phase=failed_phase, failed_at=self._utcnow())
            state["message"] = str(payload.get("message") or "Ubuntu-Einrichtung im Gast ist fehlgeschlagen.")[:512]
            state["error"] = str(payload.get("error") or "")[:512]
            cancelled_restart = self._cancel_scheduled_ubuntu_beagle_vm_restart(state)
            if cancelled_restart:
                state["host_restart_cancelled"] = cancelled_restart
        state["updated_at"] = self._utcnow()
        self._save_ubuntu_beagle_state(token, state)
        return self._acknowledge(state, include_cleanup=action == "prepare-firstboot")
