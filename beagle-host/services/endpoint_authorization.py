"""Capabilities carried by guest maintenance, stream server and thin-client tokens."""
from __future__ import annotations

import re
from typing import Any


def endpoint_role(identity: dict[str, Any]) -> str:
    role = str(identity.get("role") or "")
    if role:
        return role
    # Older guest maintenance tokens had no role, but a server-issued ID.
    if identity.get("endpoint_id") == f"desktop-vm-{identity.get('vmid')}":
        return "desktop-guest"
    return "thin-client"


def endpoint_path_allowed(identity: dict[str, Any], path: str) -> bool:
    role = endpoint_role(identity)
    if role == "desktop-guest":
        return path in {
            "/api/v1/endpoints/check-in", "/api/v1/endpoints/update-feed",
            "/api/v1/endpoints/actions/pull", "/api/v1/endpoints/actions/result",
        }
    if role == "beagle-stream-server":
        return path in {"/api/v1/streams/register", "/api/v1/streams/validate-token"} or bool(
            re.fullmatch(r"/api/v1/streams/[0-9]+/(config|events)", path)
        )
    if role == "thin-client":
        return path.startswith("/api/v1/endpoints/") or path in {
            "/api/v1/vpn/register", "/api/v1/streams/allocate", "/api/v1/session/current",
        } or bool(re.fullmatch(r"/api/v1/streams/[0-9]+/(config|events)", path))
    return False
