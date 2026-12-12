"""Shared helpers for E2E tests.

Import this module (not conftest) from test files.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import ssl
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import Any

import pytest

_TOKEN = os.environ.get("BEAGLE_E2E_TOKEN", "")
_BASE_URL = (
    os.environ.get("BEAGLE_E2E_URL") or os.environ.get("BEAGLE_E2E_BASE_URL") or ""
).rstrip("/")

requires_e2e = pytest.mark.skipif(
    not (_TOKEN and _BASE_URL),
    reason="E2E target or token not set — skipping live E2E tests",
)


class E2EHttpClient:
    """Thin HTTPS client for the Beagle control-plane API (stdlib only)."""

    def __init__(self, base_url: str, token: str, timeout: float = 15.0):
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self._ctx = ssl.create_default_context()
        if os.environ.get("BEAGLE_E2E_INSECURE", "").strip() == "1":
            self._ctx.check_hostname = False
            self._ctx.verify_mode = ssl.CERT_NONE

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        url = f"{self._base_url}{path}"
        data: bytes | None = None
        headers: dict[str, str] = {
            "Accept": "application/json",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(data))

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, context=self._ctx, timeout=self._timeout) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw) if raw else {}
            except (UnicodeError, json.JSONDecodeError):
                return exc.code, {"error": raw.decode(errors="replace")}

    def get(self, path: str) -> tuple[int, dict[str, Any]]:
        return self._request("GET", path)

    def post(self, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        return self._request("POST", path, body)

    def delete(self, path: str) -> tuple[int, dict[str, Any]]:
        return self._request("DELETE", path)


def require_list(body: Any, key: str) -> list:
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        items = body.get(key, body.get("data"))
        if isinstance(items, list):
            return items
    raise RuntimeError(f"Expected a list in the {key} response")


def skip_mutations() -> bool:
    return os.environ.get("BEAGLE_E2E_SKIP_MUTATING", "").strip().lower() not in {"0", "false", "no", "off"}


def _named_vm(client: E2EHttpClient, name: str) -> int | None:
    status, body = client.get("/api/v1/vms")
    if status != 200:
        raise RuntimeError(f"Cannot verify smoke VM identity (HTTP {status})")
    matches = [vm for vm in require_list(body, "vms") if vm.get("name") == name]
    if len(matches) > 1:
        raise RuntimeError("Ambiguous smoke VM identity")
    return int(matches[0]["vmid"]) if matches else None


@contextmanager
def smoke_vm(client: E2EHttpClient):
    """Provision a stopped machine, checking identity again before removal."""
    name = "beagle-e2e-smoke-" + secrets.token_hex(7)
    if _named_vm(client, name) is not None:
        raise RuntimeError("Test name is already in use")
    vmid = None
    try:
        status, response = client.post("/api/v1/provisioning/vms", {
            "name": name, "memory": 2048, "cores": 2, "disk_gb": 32, "start": False,
        })
        # A successful reply includes passwords and the callback URL. Keep
        # the response out of assertion diffs, tracebacks and test reports.
        info = response.get("provisioned_vm") or {}
        if status != 201 or info.get("name") != name or info.get("started") is not False:
            raise RuntimeError(f"Could not provision stopped smoke VM (HTTP {status})")
        vmid = int(info["vmid"])
        del info, response
        if vmid <= 0 or _named_vm(client, name) != vmid:
            raise RuntimeError("Provisioned VM is absent from the inventory")
        yield vmid, name
    finally:
        found = _named_vm(client, name)
        if found is not None:
            if found <= 0 or (vmid is not None and found != vmid):
                raise RuntimeError("Refusing to delete a different VM")
            status, _ = client.delete(f"/api/v1/provisioning/vms/{found}")
            if status != 200 or _named_vm(client, name) is not None:
                raise RuntimeError(f"Smoke VM {found} cleanup failed (HTTP {status})")
        elif vmid is not None:
            raise RuntimeError("Smoke VM disappeared before cleanup")


def materialize_vm_disk(client: E2EHttpClient, vmid: int, name: str) -> None:
    """The provider defines the domain and allocates its disk at first boot."""
    for action, expected in (("start", "running"), ("stop", "stopped")):
        if _named_vm(client, name) != vmid:
            raise RuntimeError("Smoke VM changed before power action")
        status, reply = client.post(f"/api/v1/virtualization/vms/{vmid}/power", {"action": action})
        if status != 200 or reply.get("ok") is not True:
            raise RuntimeError(f"Smoke VM {action} failed (HTTP {status})")
        status, response = client.get("/api/v1/vms")
        if status != 200:
            raise RuntimeError(f"Cannot verify smoke VM {action} (HTTP {status})")
        matches = [vm for vm in require_list(response, "vms") if vm.get("name") == name]
        if len(matches) != 1 or int(matches[0]["vmid"]) != vmid or matches[0].get("status") != expected:
            raise RuntimeError(f"Smoke VM did not reach {expected}")


def wait_for_snapshot(client: E2EHttpClient, job_id: str, vmid: int, name: str) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise RuntimeError("Missing or invalid snapshot job ID")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        status, job = client.get(f"/api/v1/jobs/{job_id}")
        if status != 200 or job.get("name") != "vm.snapshot" or job.get("job_id") != job_id:
            raise RuntimeError(f"Cannot verify snapshot job (HTTP {status})")
        state = job.get("status")
        if state == "completed":
            result = job.get("result") or {}
            if result.get("ok") is not True or result.get("vmid") != vmid or result.get("snapshot") != name:
                raise RuntimeError("Snapshot result does not match the test VM")
            return
        if state not in {"pending", "running"}:
            raise RuntimeError(f"Snapshot job did not succeed ({state})")
        time.sleep(1)
    raise TimeoutError("Snapshot did not complete in 180 seconds")
