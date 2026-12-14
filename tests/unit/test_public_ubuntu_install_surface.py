from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SERVICES_DIR = ROOT_DIR / "beagle-host" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from public_ubuntu_install_surface import PublicUbuntuInstallSurfaceService


def _service(
    *,
    state: dict,
    finalize_calls: list[tuple[dict, bool]],
    prepare_calls: list[dict],
    cancelled_restart: dict | None = None,
):
    state_store = {"payload": dict(state)}

    def load_state(_token: str) -> dict | None:
        payload = state_store.get("payload")
        return dict(payload) if isinstance(payload, dict) else None

    def save_state(_token: str, payload: dict) -> dict:
        state_store["payload"] = dict(payload)
        return payload

    def finalize(payload: dict, *, restart: bool):
        finalize_calls.append((dict(payload), bool(restart)))
        return {"vmid": int(payload.get("vmid", 0) or 0), "cleanup": "ok", "restart": "stop-start" if restart else "guest-reboot"}

    def prepare(payload: dict):
        prepare_calls.append(dict(payload))
        payload["status"] = "installing"
        payload["phase"] = "firstboot"
        payload["cleanup"] = {"vmid": int(payload.get("vmid", 0) or 0), "cleanup": "ok", "restart": "stop-start"}
        return payload["cleanup"]

    return PublicUbuntuInstallSurfaceService(
        cancel_scheduled_ubuntu_beagle_vm_restart=lambda _state: cancelled_restart,
        finalize_ubuntu_beagle_install=finalize,
        load_ubuntu_beagle_state=load_state,
        prepare_ubuntu_beagle_firstboot=prepare,
        save_ubuntu_beagle_state=save_state,
        service_name="beagle-control-plane",
        utcnow=lambda: "2026-05-10T00:00:00Z",
        version="test",
    )


class PublicUbuntuInstallSurfaceTests(unittest.TestCase):
    def test_complete_callback_is_idempotent_when_already_completed(self) -> None:
        finalize_calls: list[tuple[dict, bool]] = []
        prepare_calls: list[dict] = []
        service = _service(
            state={
                "token": "tok",
                "vmid": 100,
                "status": "completed",
                "phase": "complete",
                "cleanup": {"vmid": 100, "cleanup": "ok", "restart": "stop-start"},
            },
            finalize_calls=finalize_calls,
            prepare_calls=prepare_calls,
        )

        response = service.route_post(
            "/api/v1/public/ubuntu-install/tok/complete",
            query={"restart": ["1"]},
        )

        self.assertIsNotNone(response)
        assert response is not None
        self.assertEqual(response["status"].value, 200)
        self.assertTrue(response["payload"]["ok"])
        self.assertEqual(response["payload"]["ubuntu_beagle_install"]["status"], "completed")
        self.assertEqual(response["payload"]["ubuntu_beagle_install"]["phase"], "complete")
        self.assertEqual(finalize_calls, [])
        self.assertEqual(prepare_calls, [])

    def test_prepare_firstboot_callback_is_idempotent_when_firstboot_already_active(self) -> None:
        finalize_calls: list[tuple[dict, bool]] = []
        prepare_calls: list[dict] = []
        service = _service(
            state={
                "token": "tok",
                "vmid": 100,
                "status": "installing",
                "phase": "firstboot",
                "cleanup": {"vmid": 100, "cleanup": "ok", "restart": "stop-start"},
            },
            finalize_calls=finalize_calls,
            prepare_calls=prepare_calls,
        )

        response = service.route_post(
            "/api/v1/public/ubuntu-install/tok/prepare-firstboot",
            query={},
        )

        self.assertIsNotNone(response)
        assert response is not None
        self.assertEqual(response["status"].value, 200)
        self.assertTrue(response["payload"]["ok"])
        self.assertEqual(response["payload"]["ubuntu_beagle_install"]["status"], "installing")
        self.assertEqual(response["payload"]["ubuntu_beagle_install"]["phase"], "firstboot")
        self.assertEqual(response["payload"]["cleanup"], {"vmid": 100, "cleanup": "ok", "restart": "stop-start"})
        self.assertEqual(prepare_calls, [])
        self.assertEqual(finalize_calls, [])

    def test_prepare_firstboot_callback_is_idempotent_when_already_completed(self) -> None:
        finalize_calls: list[tuple[dict, bool]] = []
        prepare_calls: list[dict] = []
        service = _service(
            state={
                "token": "tok",
                "vmid": 100,
                "status": "completed",
                "phase": "complete",
                "cleanup": {"vmid": 100, "cleanup": "ok", "restart": "guest-reboot"},
            },
            finalize_calls=finalize_calls,
            prepare_calls=prepare_calls,
        )

        response = service.route_post(
            "/api/v1/public/ubuntu-install/tok/prepare-firstboot",
            query={},
        )

        self.assertIsNotNone(response)
        assert response is not None
        self.assertEqual(response["status"].value, 200)
        self.assertTrue(response["payload"]["ok"])
        self.assertEqual(response["payload"]["ubuntu_beagle_install"]["status"], "completed")
        self.assertEqual(response["payload"]["ubuntu_beagle_install"]["phase"], "complete")
        self.assertEqual(response["payload"]["cleanup"], {"vmid": 100, "cleanup": "ok", "restart": "guest-reboot"})
        self.assertEqual(prepare_calls, [])
        self.assertEqual(finalize_calls, [])

if __name__ == "__main__":
    unittest.main()


def test_installer_failure_reaches_dashboard_and_retries_do_not_replace_it():
    service = _service(
        state={"vmid": 299, "status": "installing", "phase": "autoinstall"},
        finalize_calls=[], prepare_calls=[],
    )
    path = "/api/v1/public/ubuntu-install/tok/failed"
    payload = {"phase": "autoinstall", "message": "Paket abgelehnt", "error": "apt_checksum_mismatch"}
    result = service.route_post(path, query={}, payload=payload)
    state = result["payload"]["ubuntu_beagle_install"]
    assert state["status"] == "failed"
    assert state["phase"] == "autoinstall"
    assert state["error"] == "apt_checksum_mismatch"
    assert state["message"] == payload["message"]
    assert service.route_post(path, query={}, payload=payload)["payload"]["ignored"]


def test_late_autoinstall_failure_cannot_overwrite_firstboot_or_completion():
    for status, phase in (("completed", "complete"), ("installing", "firstboot")):
        service = _service(
            state={"vmid": 299, "status": status, "phase": phase},
            finalize_calls=[], prepare_calls=[],
        )
        result = service.route_post(
            "/api/v1/public/ubuntu-install/tok/failed", query={}, payload={"phase": "autoinstall"},
        )
        assert result["payload"]["ignored"]
        assert "ubuntu_beagle_install" not in result["payload"]


def test_progress_recovers_failed_attempt_and_never_exposes_credentials():
    finalize_calls, prepare_calls = [], []
    service = _service(
        state={"vmid": 299, "status": "failed", "phase": "firstboot", "failed_at": "old-time",
               "error": "old-error", "guest_password": "private-password", "token": "private-token",
               "cleanup": {"vmid": 299, "restart": "stop-start", "details": "private-info"},
               "host_restart": {"unit": "private-unit"}},
        finalize_calls=finalize_calls, prepare_calls=prepare_calls,
    )
    path = "/api/v1/public/ubuntu-install/tok/"
    for stage in ("indexes", "system", "desktop", "apps", "stream", "ready-check"):
        response = service.route_post(path + "progress", query={}, payload={"stage": stage, "message": "custom-text"})
        assert response["status"] == 200
        assert "private-" not in str(response)
        state = response["payload"]["ubuntu_beagle_install"]
        assert state["status"] == "installing"
        assert state["stage"] == stage
        stored = service._load_ubuntu_beagle_state("tok")
        assert "custom-text" not in stored["message"]
        assert "failed_at" not in stored and "error" not in stored
        assert stored["guest_password"] == "private-password"
    retry = service.route_post(path + "prepare-firstboot", query={})
    assert "private-" not in str(retry)
    assert retry["payload"]["cleanup"] == {"vmid": 299, "restart": "stop-start"}
    assert not prepare_calls and not finalize_calls
    result = service.route_post(path + "complete", query={"restart": ["0"]})
    assert "private-" not in str(result)
    assert "stage" not in result["payload"]["ubuntu_beagle_install"]
    assert finalize_calls[0][1] is False
    assert service.route_post(path + "progress", query={}, payload={"stage": "desktop"})["payload"]["ignored"]
    assert service._load_ubuntu_beagle_state("tok")["status"] == "completed"


def test_firstboot_progress_requires_known_stage_and_existing_firstboot():
    service = _service(
        state={"vmid": 299, "status": "installing", "phase": "autoinstall"},
        finalize_calls=[], prepare_calls=[],
    )
    path = "/api/v1/public/ubuntu-install/tok/progress"
    for stage in ("unknown", "", None, [], {}, 23):
        assert service.route_post(path, query={}, payload={"stage": stage})["status"] == 400
    assert service.route_post(path, query={}, payload={"stage": "apps"})["payload"]["ignored"]
    assert service._load_ubuntu_beagle_state("tok")["phase"] == "autoinstall"
    service._load_ubuntu_beagle_state = lambda _token: None
    assert service.route_post(path, query={}, payload={"stage": "apps"})["status"] == 404


def test_completion_clears_old_errors_even_when_retried_without_progress():
    for status, phase in (("completed", "complete"), ("failed", "firstboot")):
        finalize_calls = []
        service = _service(
            state={"vmid": 299, "status": status, "phase": phase, "error": "old", "failed_at": "old",
                   "guest_password": "private", "stage": "apps"},
            finalize_calls=finalize_calls, prepare_calls=[],
        )
        for _ in range(2):
            result = service.route_post("/api/v1/public/ubuntu-install/tok/complete", query={"restart": ["0"]})
            assert result["payload"]["ubuntu_beagle_install"]["status"] == "completed"
            assert "private" not in str(result)
            assert not {"error", "failed_at", "stage"}.intersection(service._load_ubuntu_beagle_state("tok"))
        assert len(finalize_calls) == (0 if status == "completed" else 1)


def test_failed_finalization_does_not_expose_host_exceptions_or_mark_completed():
    def unavailable(*_args, **_kwargs):
        raise RuntimeError("private-provider-details")

    service = _service(
        state={"vmid": 299, "status": "installing", "phase": "autoinstall"},
        finalize_calls=[], prepare_calls=[],
    )
    service._finalize_ubuntu_beagle_install = unavailable
    service._prepare_ubuntu_beagle_firstboot = unavailable
    for action in ("complete", "prepare-firstboot"):
        result = service.route_post("/api/v1/public/ubuntu-install/tok/" + action, query={})
        assert result["status"] == 502 and "private" not in str(result)
        assert service._load_ubuntu_beagle_state("tok")["status"] == "installing"


def test_http_handler_forwards_stages_and_never_treats_invalid_json_as_a_failure(monkeypatch):
    from io import BytesIO
    from unittest import mock

    for folder in ("providers", "bin"):
        directory = str(ROOT_DIR / "beagle-host" / folder)
        if directory not in sys.path:
            monkeypatch.syspath_prepend(directory)
    with mock.patch("registry.create_provider", return_value=mock.MagicMock()):
        import control_plane_handler as http

    service = _service(
        state={"vmid": 299, "status": "installing", "phase": "firstboot"},
        finalize_calls=[], prepare_calls=[],
    )
    monkeypatch.setattr(http, "public_ubuntu_install_surface_service", lambda: service)
    handler = object.__new__(http.Handler)
    handler._enforce_api_rate_limit = lambda _path: True
    bypass = mock.Mock()
    bypass.handles_post.return_value = False
    bypass.handles_path.return_value = False
    for factory in ("_backups_surface", "_cluster_surface", "_audit_report_surface",
                    "_auth_session_surface", "_recording_surface"):
        setattr(handler, factory, lambda: bypass)
    monkeypatch.setattr(http, "auth_http_surface_service", lambda: bypass)
    monkeypatch.setattr(http, "scim_service", lambda: bypass)

    def send(action, body):
        handler.path = "/api/v1/public/ubuntu-install/tok/" + action
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = BytesIO(body)
        handler._write_json = mock.Mock()
        handler.do_POST()
        return handler._write_json.call_args.args

    code, reply = send("progress", b'{"stage":"apps"}')
    assert code == 200 and reply["ubuntu_beagle_install"]["stage"] == "apps"
    assert send("failed", b"[]")[0] == 400
    assert service._load_ubuntu_beagle_state("tok")["status"] == "installing"
    assert send("failed", b'{"phase":"firstboot", "error":"failed"}')[0] == 200
    assert service._load_ubuntu_beagle_state("tok")["status"] == "failed"
    assert send("progress", b'{"stage":"indexes"}')[0] == 200
    assert send("complete?restart=0", b"")[0] == 200
    assert service._load_ubuntu_beagle_state("tok")["status"] == "completed"


def test_installer_shutdown_ack_is_idempotent_and_cannot_trigger_early_complete():
    finalize_calls, prepare_calls = [], []
    service = _service(
        state={"vmid": 100, "status": "installing", "phase": "autoinstall"},
        finalize_calls=finalize_calls, prepare_calls=prepare_calls,
    )

    def preack(payload):
        prepare_calls.append(payload["phase"])
        payload["phase"] = "awaiting-installer-shutdown"
        return {"vmid": 100, "cleanup": "pending", "restart": "awaiting-shutdown"}

    service._prepare_ubuntu_beagle_firstboot = preack
    path = "/api/v1/public/ubuntu-install/tok/"
    for _ in range(2):
        result = service.route_post(path + "prepare-firstboot", query={})
        assert result["status"].value == 200
        assert result["payload"]["ubuntu_beagle_install"]["phase"] == "awaiting-installer-shutdown"
        assert result["payload"]["cleanup"]["cleanup"] == "pending"
    assert prepare_calls == ["autoinstall"]
    assert service.route_post(path + "complete", query={})["status"].value == 409
    assert not finalize_calls
