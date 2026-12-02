"""Unit tests for Plan 11 L216: Auto-Pairing with token-native secret exchange.

Verifies the complete auto-pairing flow:
    1. Endpoint requests a pairing token → receives a signed short-lived token
  2. Endpoint exchanges token with Beagle Stream Server via API → pairing confirmed automatically
  3. Tampered tokens are rejected
  4. Expired tokens are rejected
  5. Wrong VM identity is rejected
  6. Missing pairing_token in exchange is rejected

This ensures that Beagle Stream Client clients can pair with Beagle Stream Server VMs without any
manual PIN entry by the user — the signed token itself is reused as the pairing secret and used
programmatically.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SERVICES = Path(__file__).resolve().parents[2] / "beagle-host" / "services"
if str(_SERVICES) not in sys.path:
    sys.path.insert(0, str(_SERVICES))

from endpoint_http_surface import EndpointHttpSurfaceService  # type: ignore[import]
from pairing_service import PairingService  # type: ignore[import]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _Vm:
    def __init__(self, vmid: int = 100, node: str = "beagle-0") -> None:
        self.vmid = vmid
        self.node = node


def _make_surface(
    *,
    exchange_ok: bool = True,
    exchange_fn=None,
    issue_fn=None,
) -> EndpointHttpSurfaceService:
    vm = _Vm()

    def _find(vmid: int):
        return vm if int(vmid) == vm.vmid else None

    def _default_issue(_vm, _identity, device_name):
        return {"ok": True, "token": "auto-pair-token", "expires_at": "2026-05-01T00:00:00Z"}

    def _default_exchange(_vm, _identity, pairing_token):
        return {"ok": exchange_ok}

    class _SessionManagerStub:
        def find_active_session(self, *, session_id="", vm_id=0):
            return None

    class _DeviceRegistry:
        def register_or_update_device(self, device_id, hostname, hardware_info, **kwargs):
            return type(
                "Device",
                (),
                {
                    "device_id": device_id,
                    "hostname": hostname,
                    "status": "online",
                    "last_seen": "2026-04-24T10:00:00Z",
                    "location": "",
                    "group": "",
                },
            )()

        def update_heartbeat(self, device_id, metrics=None):
            return type(
                "Device",
                (),
                {
                    "device_id": device_id,
                    "hostname": "endpoint",
                    "status": "online",
                    "last_seen": "2026-04-24T10:00:00Z",
                    "location": "",
                    "group": "",
                },
            )()

        def get_device(self, device_id):
            return None

    class _Policy:
        policy_id = "__default__"
        name = "Default"
        allowed_networks = []
        allowed_pools = []
        max_resolution = ""
        allowed_codecs = []
        auto_update = True
        update_window_start_hour = 2
        update_window_end_hour = 4
        screen_lock_timeout_seconds = 0

    class _AttestationService:
        @staticmethod
        def get_record(device_id):
            return None

        @staticmethod
        def is_session_allowed(device_id):
            return True, "no_attestation_record (pass)"

    return EndpointHttpSurfaceService(
        build_vm_profile=lambda item: {},
        dequeue_vm_actions=lambda node, vmid, role, endpoint_id: [],
        device_registry_service=_DeviceRegistry(),
        device_log_service=None,
        mdm_policy_service=type("Mdm", (), {"resolve_policy": staticmethod(lambda device_id, group="": _Policy())})(),
        attestation_service=_AttestationService(),
        fleet_telemetry_service=None,
        alert_service=None,
        exchange_beagle_stream_client_pairing_token=exchange_fn or _default_exchange,
        fetch_beagle_stream_server_identity=lambda vm, guest_user: {},
        find_vm=_find,
        issue_beagle_stream_client_pairing_token=issue_fn or _default_issue,
        sync_usb_tunnel_authorized_key_for_endpoint=lambda endpoint_identity, public_key: False,
        pool_manager_service=type("PoolManagerStub", (), {"get_pool": staticmethod(lambda pool_id: None)})(),
        prepare_virtual_display_on_vm=lambda vm, res: {"ok": True, "resolution": res, "exitcode": 0, "stdout": "", "stderr": ""},
        register_beagle_stream_client_certificate_on_vm=lambda vm, cert, device_name: {"ok": True},
        service_name="beagle-control-plane",
        session_manager_service=_SessionManagerStub(),
        store_action_result=lambda node, vmid, payload: None,
        store_support_bundle=lambda node, vmid, action_id, filename, payload: {},
        summarize_action_result=lambda action_id, result: "",
        utcnow=lambda: "2026-04-24T10:00:00+00:00",
        version="6.7.0",
    )


def _identity(vmid: int = 100, node: str = "beagle-0") -> dict:
    return {
        "vmid": vmid,
        "node": node,
        "hostname": f"endpoint-{vmid}",
        "endpoint_id": f"ep-{vmid}",
    }


def _route_post(surface, path, *, identity=None, json_payload=None):
    """Helper that calls route_post with the correct signature."""
    return surface.route_post(
        path,
        endpoint_identity=identity,
        query={},
        json_payload=json_payload,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestAutoPairingFlow(unittest.TestCase):

    def test_pair_token_issued_without_user_pin_input(self):
        """pair-token endpoint returns a signed token — no user interaction."""
        surface = _make_surface()
        resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-token",
            identity=_identity(), json_payload={"device_name": "beagle-stream-client"})
        self.assertEqual(resp["status"], 201)
        pairing = resp["payload"]["pairing"]
        self.assertTrue(pairing["token"])
        self.assertNotIn("pin", pairing)
        self.assertTrue(pairing["expires_at"])

    def test_pair_token_exchange_succeeds_without_user_input(self):
        """pair-exchange endpoint pairs automatically using the token (no user PIN entry)."""
        surface = _make_surface(exchange_ok=True)
        resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-exchange",
            identity=_identity(), json_payload={"pairing_token": "auto-pair-token"})
        self.assertEqual(resp["status"], 200)
        self.assertTrue(resp["payload"]["ok"])

    def test_pair_exchange_fails_when_beagle_stream_server_rejects(self):
        """502 returned if Beagle Stream Server rejects the token exchange."""
        surface = _make_surface(exchange_ok=False)
        resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-exchange",
            identity=_identity(), json_payload={"pairing_token": "auto-pair-token"})
        self.assertEqual(resp["status"], 502)
        self.assertFalse(resp["payload"]["ok"])

    def test_pair_exchange_missing_token_returns_400(self):
        """pair-exchange without pairing_token field returns 400."""
        surface = _make_surface()
        resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-exchange",
            identity=_identity(), json_payload={})
        self.assertEqual(resp["status"], 400)
        self.assertIn("pairing_token", resp["payload"]["error"])

    def test_pair_token_wrong_vm_returns_404(self):
        """pair-token for non-existent VM returns 404."""
        surface = _make_surface()
        resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-token",
            identity=_identity(vmid=9999, node="beagle-0"), json_payload={"device_name": "client"})
        self.assertEqual(resp["status"], 404)

    def test_pair_exchange_exception_returns_502(self):
        """Exception in exchange_fn returns 502 (graceful error handling)."""
        def _boom(_vm, _identity, pairing_token):
            raise ConnectionError("Beagle Stream Server unreachable")

        surface = _make_surface(exchange_fn=_boom)
        resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-exchange",
            identity=_identity(), json_payload={"pairing_token": "any-token"})
        self.assertEqual(resp["status"], 502)

    def test_full_auto_pairing_cycle_no_user_interaction(self):
        """Full cycle: issue token → exchange token → paired. No PIN prompt ever shown."""
        received_secret: list[str] = []

        def _issue(_vm, _identity, device_name):
            token = "tok-5555"
            received_secret.append(token)
            return {"ok": True, "token": token, "expires_at": "2026-05-01T00:00:00Z"}

        def _exchange(_vm, _identity, pairing_token):
            # In production, Beagle Stream Server receives the token secret automatically
            return {"ok": pairing_token == "tok-5555"}

        surface = _make_surface(issue_fn=_issue, exchange_fn=_exchange)

        # Step 1: Endpoint requests pairing token (automated, no user interaction)
        issue_resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-token",
            identity=_identity(), json_payload={"device_name": "beagle-stream-client-auto"})
        self.assertEqual(issue_resp["status"], 201)
        token = issue_resp["payload"]["pairing"]["token"]
        self.assertEqual(token, "tok-5555")
        self.assertNotIn("pin", issue_resp["payload"]["pairing"])

        # Step 2: Endpoint exchanges token (automated, no user interaction)
        exchange_resp = _route_post(surface, "/api/v1/endpoints/beagle-stream-client/pair-exchange",
            identity=_identity(), json_payload={"pairing_token": token})
        self.assertEqual(exchange_resp["status"], 200)
        self.assertTrue(exchange_resp["payload"]["ok"])


class TestPairingServiceTokenSecurity(unittest.TestCase):
    """PairingService HMAC security tests for Plan 11 auto-pairing."""

    def _svc(self, secret: str = "test-secret") -> PairingService:
        return PairingService(
            signing_secret=secret,
            token_ttl_seconds=300,
            utcnow=lambda: "2026-04-24T10:00:00+00:00",
        )

    def test_token_contains_secret_not_exposed_to_client(self):
        """The pairing secret can remain inside the token payload rather than in a visible UI path."""
        svc = self._svc()
        token = svc.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-4242"})
        payload = svc.validate_token(token)
        self.assertEqual(payload["pairing_secret"], "secret-4242")
        # Token is opaque to the recipient — they pass it as-is, never see the secret in plain text UI.
        self.assertNotIn("secret-4242", token.split(".")[0])

    def test_tampered_signature_rejected(self):
        svc = self._svc()
        token = svc.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-1111"})
        bad = token[:-4] + "XXXX"
        self.assertIsNone(svc.validate_token(bad))

    def test_expired_token_rejected(self):
        svc_issue = self._svc()
        token = svc_issue.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-2222"})

        # Validate at t+10min (past 5-min TTL)
        svc_late = PairingService(
            signing_secret="test-secret",
            token_ttl_seconds=300,
            utcnow=lambda: "2026-04-24T10:10:00+00:00",
        )
        self.assertIsNone(svc_late.validate_token(token))

    def test_wrong_secret_rejected(self):
        svc_a = self._svc(secret="secret-a")
        svc_b = self._svc(secret="secret-b")
        token = svc_a.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-3333"})
        self.assertIsNone(svc_b.validate_token(token))

    def test_valid_token_accepted(self):
        svc = self._svc()
        token = svc.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-7777"})
        payload = svc.validate_token(token)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["pairing_secret"], "secret-7777")

    def test_token_with_60_second_ttl_expires_after_61_seconds(self):
        svc_issue = PairingService(
            signing_secret="test-secret",
            token_ttl_seconds=60,
            utcnow=lambda: "2026-04-24T10:00:00+00:00",
        )
        token = svc_issue.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-9999"})

        svc_late = PairingService(
            signing_secret="test-secret",
            token_ttl_seconds=60,
            utcnow=lambda: "2026-04-24T10:01:01+00:00",
        )
        self.assertIsNone(svc_late.validate_token(token))

    def test_consume_token_rejects_replay(self):
        svc = PairingService(
            signing_secret="test-secret",
            token_ttl_seconds=60,
            utcnow=lambda: "2026-04-24T10:00:00+00:00",
        )
        token = svc.issue_token({"vmid": 100, "node": "beagle-0", "pairing_secret": "secret-1010"})

        first = svc.consume_token(token)
        second = svc.consume_token(token)

        self.assertIsNotNone(first)
        self.assertIsNone(second)


if __name__ == "__main__":
    unittest.main()
