"""E2E smoke tests against a live Beagle host (srv1 / srv2).

GoAdvanced Plan 10 Schritt 7.

Requires:
    BEAGLE_E2E_URL    — base URL of the target control-plane
    BEAGLE_E2E_TOKEN  — admin bearer token

All tests are skipped when BEAGLE_E2E_TOKEN is not set, so this file is
safe to include in the normal test run with no environment overhead.

The lifecycle test starts and stops its own test VM. Set BEAGLE_E2E_SKIP_MUTATING
to false or 0 to opt in on an isolated host.
"""
from __future__ import annotations

import pytest

from tests.e2e.helpers import (
    _BASE_URL,
    _TOKEN,
    E2EHttpClient,
    materialize_vm_disk,
    require_list,
    requires_e2e,
    skip_mutations,
    smoke_vm,
    wait_for_snapshot,
)

# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

@requires_e2e
class TestHealthEndpoint:

    def test_health_returns_200(self, e2e_client: E2EHttpClient):
        status, _ = e2e_client.get("/api/v1/health")
        assert status == 200

    def test_health_body_has_status(self, e2e_client: E2EHttpClient):
        status, body = e2e_client.get("/api/v1/health")
        assert status == 200
        healthy = body.get("status") in {"ok", "healthy"} or body.get("healthy") is True
        assert healthy, "Unexpected health response"


# ---------------------------------------------------------------------------
# VM list
# ---------------------------------------------------------------------------

@requires_e2e
class TestVMList:

    def test_vm_list_returns_200(self, e2e_client: E2EHttpClient):
        status, _ = e2e_client.get("/api/v1/vms")
        assert status == 200

    def test_vm_list_is_list(self, e2e_client: E2EHttpClient):
        status, body = e2e_client.get("/api/v1/vms")
        assert status == 200
        require_list(body, "vms")


# ---------------------------------------------------------------------------
# Unauthorized access
# ---------------------------------------------------------------------------

@requires_e2e
class TestUnauthorizedAccess:

    def test_health_without_token(self):
        """Health may be public or require authorization."""
        no_auth = E2EHttpClient(_BASE_URL, token="", timeout=10.0)
        status, _ = no_auth.get("/api/v1/health")
        # Health may be public (200) or require auth (401/403) — either is acceptable
        assert status in {200, 401, 403}, f"Unexpected status {status}"

    def test_vm_list_requires_auth(self):
        """VM list must reject unauthenticated requests."""
        no_auth = E2EHttpClient(_BASE_URL, token="invalid-token-xyz", timeout=10.0)
        status, _ = no_auth.get("/api/v1/vms")
        assert status in {401, 403}, f"Expected 401/403, got {status}"


# ---------------------------------------------------------------------------
# Jobs API (stateless read)
# ---------------------------------------------------------------------------

@requires_e2e
class TestJobsAPI:

    def test_jobs_list_returns_200(self, e2e_client: E2EHttpClient):
        status, _ = e2e_client.get("/api/v1/jobs")
        assert status == 200

    def test_jobs_list_is_list(self, e2e_client: E2EHttpClient):
        status, body = e2e_client.get("/api/v1/jobs")
        assert status == 200
        require_list(body, "jobs")


# ---------------------------------------------------------------------------
# VM Lifecycle: create → snapshot → delete
# ---------------------------------------------------------------------------

@requires_e2e
class TestVMLifecycle:
    def test_vm_lifecycle_create_snapshot_delete(self):
        if skip_mutations():
            pytest.skip("VM mutations disabled")
        # Provisioning can prepare installation media before it returns.
        client = E2EHttpClient(_BASE_URL, _TOKEN, timeout=300.0)
        with smoke_vm(client) as (vmid, name):
            materialize_vm_disk(client, vmid, name)
            status, body = client.post(f"/api/v1/vms/{vmid}/snapshot", {"name": name})
            assert status == 202
            if body.get("name") != name or body.get("vmid") != vmid:
                raise RuntimeError("Unexpected snapshot target")
            wait_for_snapshot(client, body.get("job_id", ""), vmid, name)
