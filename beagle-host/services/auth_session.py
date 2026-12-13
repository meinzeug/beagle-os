"""Username/password authentication and session-token management."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote


MIN_PASSWORD_LENGTH = 8
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ROLE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
BUILT_IN_ROLE_NAMES = {"viewer", "kiosk_operator", "ops", "admin", "superadmin"}


class AuthSessionService:
    def __init__(
        self,
        *,
        data_dir: Path,
        load_json_file: Callable[[Path, Any], Any],
        write_json_file: Callable[[Path, Any], None],
        now: Callable[[], float],
        token_urlsafe: Callable[[int], str],
        ldap_authenticate: Callable[[str, str], dict[str, Any] | None] | None = None,
        access_ttl_seconds: int = 3600,
        refresh_ttl_seconds: int = 7 * 24 * 3600,
        idle_timeout_seconds: int = 1800,
        absolute_timeout_seconds: int = 7 * 24 * 3600,
        max_sessions_per_user: int = 5,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._load_json_file = load_json_file
        self._write_json_file = write_json_file
        self._now = now
        self._token_urlsafe = token_urlsafe
        self._ldap_authenticate = ldap_authenticate
        self._access_ttl_seconds = max(60, int(access_ttl_seconds))
        self._refresh_ttl_seconds = max(self._access_ttl_seconds, int(refresh_ttl_seconds))
        self._idle_timeout_seconds = max(60, int(idle_timeout_seconds))
        self._absolute_timeout_seconds = max(self._refresh_ttl_seconds, int(absolute_timeout_seconds))
        self._max_sessions_per_user = max(0, int(max_sessions_per_user))
        self._users_path = self._data_dir / "auth" / "users.json"
        self._roles_path = self._data_dir / "auth" / "roles.json"
        self._sessions_path = self._data_dir / "auth" / "sessions.json"
        self._onboarding_path = self._data_dir / "auth" / "onboarding.json"
        # ThreadingHTTPServer handles requests concurrently; serialize auth state I/O
        # so token/session updates cannot overwrite each other.
        self._state_lock = threading.RLock()

    @staticmethod
    def _default_roles() -> list[dict[str, Any]]:
        return [
            {"name": "viewer", "permissions": []},
            {"name": "kiosk_operator", "permissions": ["vm:read", "vm:power", "kiosk:operate"]},
            {"name": "ops", "permissions": ["vm:mutate", "actions:bulk", "provisioning:write"]},
            {
                "name": "admin",
                "permissions": [
                    "vm:mutate",
                    "actions:bulk",
                    "provisioning:write",
                    "policy:write",
                    "auth:read",
                    "auth:write",
                    "settings:read",
                    "settings:write",
                    "session:download_recording",
                    "session:manage_recording",
                ],
            },
            {"name": "superadmin", "permissions": ["*"]},
        ]

    def ensure_bootstrap_admin(self, *, username: str, password: str) -> None:
        _ = self._load_roles_doc()
        user_name = str(username or "").strip()
        passwd = str(password or "")
        if not user_name or not passwd:
            return
        users_doc = self._load_users_doc()
        users = users_doc.setdefault("users", [])
        if any(str(item.get("username") or "").strip().lower() == user_name.lower() for item in users if isinstance(item, dict)):
            return
        users.append(
            {
                "username": user_name,
                "role": "superadmin",
                "password_hash": self.hash_password(passwd),
                "created_at": int(self._now()),
                "enabled": True,
                "bootstrap_only": True,
            }
        )
        self._write_json_file(self._users_path, users_doc)

    @staticmethod
    def _is_bootstrap_only_user(user: dict[str, Any]) -> bool:
        return bool(user.get("bootstrap_only", False))

    @staticmethod
    def _validate_username(username: str) -> str:
        value = str(username or "").strip()
        if not value:
            raise ValueError("username is required")
        if not USERNAME_PATTERN.fullmatch(value):
            raise ValueError("invalid username")
        return value

    @staticmethod
    def _validate_role_name(name: str) -> str:
        value = str(name or "").strip().lower()
        if not value:
            raise ValueError("role name is required")
        if not ROLE_NAME_PATTERN.fullmatch(value):
            raise ValueError("invalid role name")
        return value

    def list_users(self, *, requester_tenant_id: str | None = None) -> list[dict[str, Any]]:
        users_doc = self._load_users_doc()
        result: list[dict[str, Any]] = []
        for item in users_doc.get("users", []):
            if not isinstance(item, dict):
                continue
            tid = item.get("tenant_id") or None
            if tid is not None:
                tid = str(tid).strip() or None
            # Tenant-scoped requesters only see users in their own tenant
            if requester_tenant_id is not None and tid != requester_tenant_id:
                continue
            result.append(
                {
                    "username": str(item.get("username") or "").strip(),
                    "role": str(item.get("role") or "viewer").strip() or "viewer",
                    "enabled": bool(item.get("enabled", True)),
                    "created_at": int(item.get("created_at") or 0),
                    "bootstrap_only": bool(item.get("bootstrap_only", False)),
                    "tenant_id": tid,
                    "session_geo_routing": self._normalize_session_geo_routing(item.get("session_geo_routing")),
                    "auth_source": str(item.get("auth_source") or "local").strip().lower() or "local",
                    "totp_enabled": bool(item.get("totp_enabled", False) and item.get("totp_secret")),
                }
            )
        return sorted(result, key=lambda entry: entry["username"].lower())

    def get_user_tenant_id(self, username: str) -> str | None:
        """Return the tenant_id for a user, or None if not set."""
        user = self._find_user(str(username or "").strip())
        if user is None:
            return None
        tid = user.get("tenant_id") or None
        return str(tid).strip() or None if tid is not None else None

    def get_user_session_geo_routing(self, username: str) -> dict[str, Any] | None:
        user = self._find_user(str(username or "").strip())
        if user is None:
            return None
        geo = self._normalize_session_geo_routing(user.get("session_geo_routing"))
        return geo if geo else None

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str,
        enabled: bool = True,
        tenant_id: str | None = None,
        session_geo_routing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        user_name = self._validate_username(username)
        passwd = str(password or "")
        if not passwd:
            raise ValueError("password is required")
        if len(passwd) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
        role_name = self._validate_role_name(role or "viewer")
        if not self._role_exists(role_name):
            raise ValueError("unknown role")
        tid = str(tenant_id).strip() or None if tenant_id is not None else None
        users_doc = self._load_users_doc()
        users = users_doc.setdefault("users", [])
        if any(str(item.get("username") or "").strip().lower() == user_name.lower() for item in users if isinstance(item, dict)):
            raise ValueError("user already exists")
        created: dict[str, Any] = {
            "username": user_name,
            "role": role_name,
            "password_hash": self.hash_password(passwd),
            "created_at": int(self._now()),
            "enabled": bool(enabled),
            "auth_source": "local",
        }
        if tid is not None:
            created["tenant_id"] = tid
        geo_routing = self._normalize_session_geo_routing(session_geo_routing)
        if geo_routing:
            created["session_geo_routing"] = geo_routing
        users.append(created)
        self._write_json_file(self._users_path, users_doc)
        return {
            "username": user_name,
            "role": role_name,
            "enabled": bool(enabled),
            "created_at": int(created["created_at"]),
            "tenant_id": tid,
            "session_geo_routing": geo_routing,
            "auth_source": "local",
            "totp_enabled": False,
        }

    def update_user(
        self,
        *,
        username: str,
        role: str | None = None,
        enabled: bool | None = None,
        password: str | None = None,
        tenant_id: str | None = ...,  # type: ignore[assignment]  # sentinel: ... = no-op
        session_geo_routing: dict[str, Any] | None = ...,  # type: ignore[assignment]
    ) -> dict[str, Any]:
        user_name = self._validate_username(username)
        users_doc = self._load_users_doc()
        users = users_doc.setdefault("users", [])
        target: dict[str, Any] | None = None
        for item in users:
            if not isinstance(item, dict):
                continue
            if str(item.get("username") or "").strip().lower() == user_name.lower():
                target = item
                break
        if target is None:
            raise ValueError("user not found")
        if role is not None:
            role_name = self._validate_role_name(role or "viewer")
            if not self._role_exists(role_name):
                raise ValueError("unknown role")
            target["role"] = role_name
        if enabled is not None:
            target["enabled"] = bool(enabled)
        if password is not None:
            passwd = str(password or "")
            if not passwd:
                raise ValueError("password is required")
            if len(passwd) < MIN_PASSWORD_LENGTH:
                raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
            target["password_hash"] = self.hash_password(passwd)
        if tenant_id is not ...:
            tid = str(tenant_id).strip() or None if tenant_id is not None else None
            if tid is None:
                target.pop("tenant_id", None)
            else:
                target["tenant_id"] = tid
        if session_geo_routing is not ...:
            geo = self._normalize_session_geo_routing(session_geo_routing)
            if geo:
                target["session_geo_routing"] = geo
            else:
                target.pop("session_geo_routing", None)
        target.pop("bootstrap_only", None)
        self._write_json_file(self._users_path, users_doc)
        stored_tid = target.get("tenant_id") or None
        return {
            "username": str(target.get("username") or "").strip(),
            "role": str(target.get("role") or "viewer").strip() or "viewer",
            "enabled": bool(target.get("enabled", True)),
            "created_at": int(target.get("created_at") or 0),
            "tenant_id": str(stored_tid).strip() or None if stored_tid is not None else None,
            "session_geo_routing": self._normalize_session_geo_routing(target.get("session_geo_routing")),
            "auth_source": str(target.get("auth_source") or "local").strip().lower() or "local",
            "totp_enabled": bool(target.get("totp_enabled", False) and target.get("totp_secret")),
        }

    def delete_user(self, username: str) -> bool:
        user_name = str(username or "").strip()
        if not user_name:
            return False
        users_doc = self._load_users_doc()
        users = users_doc.setdefault("users", [])
        before = len(users)
        users_doc["users"] = [
            item
            for item in users
            if not (isinstance(item, dict) and str(item.get("username") or "").strip().lower() == user_name.lower())
        ]
        changed = len(users_doc["users"]) != before
        if changed:
            self._write_json_file(self._users_path, users_doc)
        return changed

    def list_roles(self) -> list[dict[str, Any]]:
        roles_doc = self._load_roles_doc()
        roles = roles_doc.get("roles", [])
        output: list[dict[str, Any]] = []
        for item in roles:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip().lower()
            if not name:
                continue
            perms = [str(value).strip() for value in (item.get("permissions") or []) if str(value).strip()]
            output.append(
                {
                    "name": name,
                    "permissions": sorted(set(perms)),
                    "built_in": name in BUILT_IN_ROLE_NAMES,
                    "protected": name in BUILT_IN_ROLE_NAMES,
                }
            )
        return sorted(output, key=lambda role: role["name"])

    def save_role(self, *, name: str, permissions: list[str]) -> dict[str, Any]:
        role_name = self._validate_role_name(name)
        if role_name in BUILT_IN_ROLE_NAMES:
            raise ValueError("built-in role is protected")
        perms = sorted({str(item).strip() for item in permissions if str(item).strip()})
        roles_doc = self._load_roles_doc()
        roles = roles_doc.setdefault("roles", [])
        existing: dict[str, Any] | None = None
        for item in roles:
            if not isinstance(item, dict):
                continue
            if str(item.get("name") or "").strip().lower() == role_name:
                existing = item
                break
        if existing is None:
            existing = {"name": role_name, "permissions": perms}
            roles.append(existing)
        else:
            existing["permissions"] = perms
        self._write_json_file(self._roles_path, roles_doc)
        return {"name": role_name, "permissions": perms}

    def delete_role(self, name: str) -> bool:
        role_name = str(name or "").strip().lower()
        if not role_name or role_name in BUILT_IN_ROLE_NAMES:
            return False
        roles_doc = self._load_roles_doc()
        roles = roles_doc.setdefault("roles", [])
        before = len(roles)
        roles_doc["roles"] = [
            item
            for item in roles
            if not (isinstance(item, dict) and str(item.get("name") or "").strip().lower() == role_name)
        ]
        changed = len(roles_doc["roles"]) != before
        if changed:
            users_doc = self._load_users_doc()
            for user in users_doc.get("users", []):
                if not isinstance(user, dict):
                    continue
                if str(user.get("role") or "").strip().lower() == role_name:
                    user["role"] = "viewer"
            self._write_json_file(self._roles_path, roles_doc)
            self._write_json_file(self._users_path, users_doc)
        return changed

    def role_permissions(self, role: str) -> set[str]:
        role_name = str(role or "").strip().lower()
        if not role_name:
            return set()
        for item in self.list_roles():
            if item.get("name") == role_name:
                return {str(value).strip() for value in item.get("permissions", []) if str(value).strip()}
        return set()

    def onboarding_status(
        self,
        *,
        bootstrap_username: str = "admin",
        bootstrap_disabled: bool = False,
    ) -> dict[str, Any]:
        onboarding = self._load_onboarding_doc()
        users = self.list_users()
        bootstrap = str(bootstrap_username or "admin").strip().lower() or "admin"
        enabled_users = [
            item
            for item in users
            if bool(item.get("enabled", True))
        ]
        bootstrap_only_users = [
            item
            for item in enabled_users
            if self._is_bootstrap_only_user(item)
        ]
        non_bootstrap_users = [
            item
            for item in enabled_users
            if not self._is_bootstrap_only_user(item)
        ]

        # If bootstrap auth is disabled, remove bootstrap-only legacy users so
        # onboarding can create the real first admin account.
        if bootstrap_disabled and not non_bootstrap_users and bootstrap_only_users:
            users_doc = self._load_users_doc()
            filtered_users = []
            removed_bootstrap_user = False
            for item in users_doc.get("users", []):
                if not isinstance(item, dict):
                    continue
                if self._is_bootstrap_only_user(item):
                    removed_bootstrap_user = True
                    continue
                filtered_users.append(item)
            if removed_bootstrap_user:
                users_doc["users"] = filtered_users
                self._write_json_file(self._users_path, users_doc)
                users = self.list_users()
                enabled_users = [
                    item
                    for item in users
                    if bool(item.get("enabled", True))
                ]
                bootstrap_only_users = [
                    item
                    for item in enabled_users
                    if self._is_bootstrap_only_user(item)
                ]
                non_bootstrap_users = [
                    item
                    for item in enabled_users
                    if not self._is_bootstrap_only_user(item)
                ]

        completed = bool(onboarding.get("completed")) or bool(non_bootstrap_users)

        # A bootstrap-only admin account must keep onboarding pending until the
        # operator promotes or creates the real first admin via onboarding.
        if not non_bootstrap_users and bootstrap_only_users and bool(onboarding.get("completed")) and str(onboarding.get("completed_by") or "").strip().lower() == bootstrap:
            onboarding["completed"] = False
            onboarding["completed_at"] = 0
            onboarding["completed_by"] = ""
            self._write_json_file(self._onboarding_path, onboarding)
            completed = False

        if completed and not bool(onboarding.get("completed")):
            onboarding["completed"] = True
            onboarding["completed_at"] = int(self._now())
            onboarding["completed_by"] = (
                str(non_bootstrap_users[0].get("username") or "")
                if non_bootstrap_users
                else str(enabled_users[0].get("username") or bootstrap)
            )
            self._write_json_file(self._onboarding_path, onboarding)
        return {
            "pending": not completed,
            "completed": bool(completed),
            "completed_at": int(onboarding.get("completed_at") or 0),
            "completed_by": str(onboarding.get("completed_by") or "").strip(),
            "user_count": len(users),
        }

    def complete_onboarding(
        self,
        *,
        username: str,
        password: str,
        bootstrap_username: str = "admin",
        bootstrap_disabled: bool = False,
    ) -> dict[str, Any]:
        user_name = self._validate_username(username)
        passwd = str(password or "")
        if not passwd:
            raise ValueError("password is required")
        if len(passwd) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")

        status = self.onboarding_status(
            bootstrap_username=bootstrap_username,
            bootstrap_disabled=bootstrap_disabled,
        )
        if not bool(status.get("pending")):
            raise ValueError("onboarding already completed")

        existing = self._find_user(user_name)
        if existing is None:
            self.create_user(username=user_name, password=passwd, role="superadmin", enabled=True)
        else:
            self.update_user(username=user_name, role="superadmin", enabled=True, password=passwd)

        onboarding = self._load_onboarding_doc()
        onboarding["completed"] = True
        onboarding["completed_at"] = int(self._now())
        onboarding["completed_by"] = user_name
        self._write_json_file(self._onboarding_path, onboarding)
        return self.onboarding_status(
            bootstrap_username=bootstrap_username,
            bootstrap_disabled=bootstrap_disabled,
        )

    def login(
        self,
        *,
        username: str,
        password: str,
        totp_code: str = "",
        remote_addr: str = "",
        user_agent: str = "",
    ) -> dict[str, Any] | None:
        with self._state_lock:
            user_name = str(username or "").strip()
            if not USERNAME_PATTERN.fullmatch(user_name):
                return None
            user = self._find_user(user_name)
            if user is None:
                user = self._provision_ldap_shadow_user(user_name, str(password or ""))
                if user is None:
                    return None
            if not bool(user.get("enabled", True)):
                return None
            auth_source = str(user.get("auth_source") or "local").strip().lower() or "local"
            if auth_source == "ldap":
                if self._provision_ldap_shadow_user(user_name, str(password or ""), existing_user=user) is None:
                    return None
            elif not self.verify_password(str(password or ""), str(user.get("password_hash") or "")):
                return None
            if bool(user.get("totp_enabled", False)) and str(user.get("totp_secret") or "").strip():
                code = re.sub(r"\s+", "", str(totp_code or ""))
                if not self.verify_totp_code(str(user.get("totp_secret") or ""), code):
                    raise PermissionError("invalid one-time code")
            return self._issue_session(
                username=str(user.get("username") or "").strip(),
                role=str(user.get("role") or "viewer").strip() or "viewer",
                tenant_id=(str(user.get("tenant_id")).strip() or None) if user.get("tenant_id") is not None else None,
                totp_enabled=bool(user.get("totp_enabled", False) and user.get("totp_secret")),
                remote_addr=remote_addr,
                user_agent=user_agent,
            )

    def refresh(self, refresh_token: str) -> dict[str, Any] | None:
        with self._state_lock:
            token = str(refresh_token or "").strip()
            if not token:
                return None
            sessions_doc = self._load_sessions_doc()
            sessions = sessions_doc.setdefault("sessions", [])
            now_ts = int(self._now())
            for session in sessions:
                if not isinstance(session, dict):
                    continue
                if bool(session.get("revoked")):
                    continue
                if str(session.get("refresh_token") or "") != token:
                    continue
                if self._session_expired(session, now_ts, include_access_expiry=False):
                    session["revoked"] = True
                    self._write_json_file(self._sessions_path, sessions_doc)
                    return None
                username = str(session.get("username") or "").strip()
                user = self._find_user(username)
                if user is None or not bool(user.get("enabled", True)):
                    session["revoked"] = True
                    self._write_json_file(self._sessions_path, sessions_doc)
                    return None
                role = str(user.get("role") or session.get("role") or "viewer").strip() or "viewer"
                access_token = self._token_urlsafe(48)
                session["access_token"] = access_token
                session["last_seen_at"] = now_ts
                session["access_expires_at"] = now_ts + self._access_ttl_seconds
                self._write_json_file(self._sessions_path, sessions_doc)
                return {
                    "ok": True,
                    "access_token": access_token,
                    "refresh_token": str(session.get("refresh_token") or token),
                    "token_type": "Bearer",
                    "expires_in": self._access_ttl_seconds,
                    "user": {
                        "username": username,
                        "role": role,
                        "tenant_id": str(user.get("tenant_id") or "").strip() or None,
                        "totp_enabled": bool(user.get("totp_enabled", False) and user.get("totp_secret")),
                    },
                }
            return None

    def resolve_access_token(self, access_token: str) -> dict[str, Any] | None:
        with self._state_lock:
            token = str(access_token or "").strip()
            if not token:
                return None
            sessions_doc = self._load_sessions_doc()
            sessions = sessions_doc.setdefault("sessions", [])
            now_ts = int(self._now())
            dirty = False
            for session in sessions:
                if not isinstance(session, dict):
                    continue
                if bool(session.get("revoked")):
                    continue
                if str(session.get("access_token") or "") != token:
                    continue
                if self._session_expired(session, now_ts, include_access_expiry=True):
                    session["revoked"] = True
                    dirty = True
                    continue
                session["last_seen_at"] = now_ts
                session["access_expires_at"] = now_ts + self._access_ttl_seconds
                self._write_json_file(self._sessions_path, sessions_doc)
                username = str(session.get("username") or "").strip()
                tid = self.get_user_tenant_id(username)
                return {
                    "username": username,
                    "role": str(session.get("role") or "viewer").strip() or "viewer",
                    "auth_type": "session",
                    "session_id": str(session.get("id") or "").strip(),
                    "tenant_id": tid,
                }
            if dirty:
                self._write_json_file(self._sessions_path, sessions_doc)
            return None

    def revoke(self, *, access_token: str = "", refresh_token: str = "") -> bool:
        with self._state_lock:
            at = str(access_token or "").strip()
            rt = str(refresh_token or "").strip()
            if not at and not rt:
                return False
            sessions_doc = self._load_sessions_doc()
            sessions = sessions_doc.setdefault("sessions", [])
            changed = False
            for session in sessions:
                if not isinstance(session, dict):
                    continue
                if bool(session.get("revoked")):
                    continue
                if at and str(session.get("access_token") or "") == at:
                    session["revoked"] = True
                    changed = True
                if rt and str(session.get("refresh_token") or "") == rt:
                    session["revoked"] = True
                    changed = True
            if changed:
                self._write_json_file(self._sessions_path, sessions_doc)
            return changed

    def list_active_sessions(
        self,
        *,
        username: str | None = None,
        tenant_id: str | None = None,
    ) -> list[dict]:
        """Return active (non-expired, non-revoked) sessions, optionally filtered."""
        import time
        now_ts = int(time.time())
        with self._state_lock:
            sessions_doc = self._load_sessions_doc()
            result = []
            for s in sessions_doc.get("sessions", []):
                if not isinstance(s, dict):
                    continue
                if bool(s.get("revoked")):
                    continue
                if self._session_expired(s, now_ts, include_access_expiry=False):
                    continue
                if username and str(s.get("username") or "").strip().lower() != str(username).strip().lower():
                    continue
                if tenant_id and str(s.get("tenant_id") or "") != str(tenant_id):
                    continue
                result.append({
                    "jti": s.get("jti", ""),
                    "username": s.get("username", ""),
                    "tenant_id": s.get("tenant_id") or None,
                    "role": s.get("role", ""),
                    "created_at": s.get("iat", 0),
                    "expires_at": s.get("refresh_exp", s.get("exp", 0)),
                    "ip": s.get("ip") or None,
                })
            return result

    def list_tenants(self) -> list[str]:
        """Return sorted list of distinct non-empty tenant_ids from user records."""
        with self._state_lock:
            users_doc = self._load_users_doc()
            tenants: set[str] = set()
            for u in users_doc.get("users", []):
                tid = str(u.get("tenant_id") or "").strip()
                if tid:
                    tenants.add(tid)
            return sorted(tenants)

    def revoke_user_sessions(self, username: str) -> int:
        with self._state_lock:
            user_name = str(username or "").strip().lower()
            if not user_name:
                return 0
            sessions_doc = self._load_sessions_doc()
            sessions = sessions_doc.setdefault("sessions", [])
            revoked_count = 0
            for session in sessions:
                if not isinstance(session, dict):
                    continue
                if bool(session.get("revoked")):
                    continue
                if str(session.get("username") or "").strip().lower() != user_name:
                    continue
                session["revoked"] = True
                revoked_count += 1
            if revoked_count > 0:
                self._write_json_file(self._sessions_path, sessions_doc)
            return revoked_count

    def revoke_session_by_jti(self, jti: str) -> bool:
        """Revoke a single session by its JTI. Returns True if found and revoked."""
        jti = str(jti or "").strip()
        if not jti:
            return False
        with self._state_lock:
            sessions_doc = self._load_sessions_doc()
            sessions = sessions_doc.setdefault("sessions", [])
            for session in sessions:
                if not isinstance(session, dict):
                    continue
                if bool(session.get("revoked")):
                    continue
                if str(session.get("jti") or "") == jti:
                    session["revoked"] = True
                    self._write_json_file(self._sessions_path, sessions_doc)
                    return True
            return False

    def hash_password(self, password: str, *, iterations: int = 390000) -> str:
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, int(iterations))
        return f"pbkdf2_sha256${int(iterations)}${salt.hex()}${digest.hex()}"

    def verify_password(self, password: str, password_hash: str) -> bool:
        parts = str(password_hash or "").split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        try:
            iterations = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected = bytes.fromhex(parts[3])
        except Exception:
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, iterations)
        return secrets.compare_digest(candidate, expected)

    def enroll_totp(self, username: str, *, issuer: str = "Beagle OS") -> dict[str, Any]:
        with self._state_lock:
            user = self._find_user(username)
            if user is None:
                raise ValueError("user not found")
            secret = self._generate_totp_secret()
            user["totp_secret"] = secret
            user["totp_enabled"] = True
            self._persist_user_record(user)
            account_name = str(user.get("username") or username).strip()
            return {
                "username": account_name,
                "secret": secret,
                "otpauth_url": (
                    f"otpauth://totp/{quote(str(issuer or 'Beagle OS'))}:{quote(account_name)}"
                    f"?secret={secret}&issuer={quote(str(issuer or 'Beagle OS'))}"
                ),
                "totp_enabled": True,
            }

    def disable_totp(self, username: str) -> bool:
        with self._state_lock:
            user = self._find_user(username)
            if user is None:
                return False
            user.pop("totp_secret", None)
            user["totp_enabled"] = False
            self._persist_user_record(user)
            return True

    @staticmethod
    def _generate_totp_secret() -> str:
        return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")

    def verify_totp_code(self, secret: str, code: str, *, drift_steps: int = 1) -> bool:
        normalized_secret = str(secret or "").strip().upper()
        normalized_code = re.sub(r"\s+", "", str(code or ""))
        if not normalized_secret or not normalized_code.isdigit() or len(normalized_code) != 6:
            return False
        now_ts = int(self._now())
        timestep = 30
        for offset in range(-abs(int(drift_steps)), abs(int(drift_steps)) + 1):
            counter = int((now_ts // timestep) + offset)
            if self._totp_at(normalized_secret, counter) == normalized_code:
                return True
        return False

    @staticmethod
    def _totp_at(secret: str, counter: int, digits: int = 6) -> str:
        padded = secret + ("=" * ((8 - (len(secret) % 8)) % 8))
        key = base64.b32decode(padded, casefold=True)
        msg = int(counter).to_bytes(8, "big", signed=False)
        digest = hmac.new(key, msg, hashlib.sha1).digest()
        offset = digest[-1] & 0x0F
        binary = (
            ((digest[offset] & 0x7F) << 24)
            | ((digest[offset + 1] & 0xFF) << 16)
            | ((digest[offset + 2] & 0xFF) << 8)
            | (digest[offset + 3] & 0xFF)
        )
        otp = binary % (10 ** digits)
        return f"{otp:0{digits}d}"

    def _issue_session(
        self,
        *,
        username: str,
        role: str,
        tenant_id: str | None,
        totp_enabled: bool = False,
        remote_addr: str,
        user_agent: str,
        sessions_doc: dict[str, Any] | None = None,
        sessions: list[Any] | None = None,
    ) -> dict[str, Any]:
        with self._state_lock:
            now_ts = int(self._now())
            access_token = self._token_urlsafe(48)
            refresh_token = self._token_urlsafe(48)
            session_id = self._token_urlsafe(16)
            payload = {
                "id": session_id,
                "username": username,
                "role": role,
                "tenant_id": tenant_id,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "created_at": now_ts,
                "last_seen_at": now_ts,
                "access_expires_at": now_ts + self._access_ttl_seconds,
                "refresh_expires_at": now_ts + self._refresh_ttl_seconds,
                "absolute_expires_at": now_ts + self._absolute_timeout_seconds,
                "remote_addr": remote_addr,
                "user_agent": user_agent,
                "revoked": False,
            }
            if sessions_doc is None or sessions is None:
                sessions_doc = self._load_sessions_doc()
                sessions = sessions_doc.setdefault("sessions", [])
            self._enforce_session_limit(sessions=sessions, username=username, now_ts=now_ts)
            sessions.append(payload)
            self._write_json_file(self._sessions_path, sessions_doc)
            return {
                "ok": True,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "Bearer",
                "expires_in": self._access_ttl_seconds,
                "user": {
                    "username": username,
                    "role": role,
                    "tenant_id": tenant_id,
                    "totp_enabled": bool(totp_enabled),
                },
            }

    @staticmethod
    def _normalize_session_geo_routing(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        enabled = bool(value.get("enabled"))
        raw_sites = value.get("sites") if isinstance(value.get("sites"), dict) else {}
        sites: dict[str, dict[str, Any]] = {}
        for raw_name, raw_site in raw_sites.items():
            site_name = str(raw_name or "").strip()
            if not site_name or not isinstance(raw_site, dict):
                continue
            target_node = str(raw_site.get("target_node") or "").strip()
            cidrs_raw = raw_site.get("cidrs") if isinstance(raw_site.get("cidrs"), list) else []
            cidrs = [str(item).strip() for item in cidrs_raw if str(item).strip()]
            if not target_node or not cidrs:
                continue
            sites[site_name] = {"target_node": target_node, "cidrs": cidrs}
        if not enabled and not sites:
            return {}
        return {"enabled": enabled, "sites": sites}

    def _enforce_session_limit(self, *, sessions: list[Any], username: str, now_ts: int) -> None:
        if self._max_sessions_per_user <= 0:
            return
        user_name = str(username or "").strip().lower()
        if not user_name:
            return
        active_sessions: list[dict[str, Any]] = []
        for session in sessions:
            if not isinstance(session, dict):
                continue
            if str(session.get("username") or "").strip().lower() != user_name:
                continue
            if self._session_expired(session, now_ts, include_access_expiry=False):
                session["revoked"] = True
                continue
            active_sessions.append(session)
        if len(active_sessions) < self._max_sessions_per_user:
            return
        active_sessions.sort(
            key=lambda session: (
                int(session.get("last_seen_at") or session.get("created_at") or 0),
                int(session.get("created_at") or 0),
            )
        )
        while len(active_sessions) >= self._max_sessions_per_user:
            oldest = active_sessions.pop(0)
            oldest["revoked"] = True

    def _session_expired(self, session: dict[str, Any], now_ts: int, *, include_access_expiry: bool) -> bool:
        if bool(session.get("revoked")):
            return True
        access_expires_at = int(session.get("access_expires_at") or 0)
        refresh_expires_at = int(session.get("refresh_expires_at") or 0)
        absolute_expires_at = int(session.get("absolute_expires_at") or 0)
        last_seen_at = int(session.get("last_seen_at") or session.get("created_at") or 0)
        if include_access_expiry and access_expires_at and now_ts > access_expires_at:
            return True
        if refresh_expires_at and now_ts > refresh_expires_at:
            return True
        if absolute_expires_at and now_ts > absolute_expires_at:
            return True
        if now_ts - last_seen_at > self._idle_timeout_seconds:
            return True
        return False

    def _load_users_doc(self) -> dict[str, Any]:
        payload = self._load_json_file(self._users_path, {"users": []})
        if not isinstance(payload, dict):
            return {"users": []}
        if not isinstance(payload.get("users"), list):
            payload["users"] = []
        return payload

    def _load_roles_doc(self) -> dict[str, Any]:
        payload = self._load_json_file(self._roles_path, {"roles": self._default_roles()})
        persisted_payload = None
        if isinstance(payload, dict):
            persisted_payload = {
                "roles": [
                    {
                        "name": str(item.get("name") or ""),
                        "permissions": list(item.get("permissions") or []),
                    }
                    for item in payload.get("roles", [])
                    if isinstance(item, dict)
                ]
            }
        if not isinstance(payload, dict):
            payload = {"roles": self._default_roles()}
        if not isinstance(payload.get("roles"), list):
            payload["roles"] = self._default_roles()
        normalized = []
        seen_names: set[str] = set()
        for item in payload.get("roles", []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip().lower()
            if not name:
                continue
            perms = [str(value).strip() for value in (item.get("permissions") or []) if str(value).strip()]
            normalized.append({"name": name, "permissions": sorted(set(perms))})
            seen_names.add(name)
        for built_in in self._default_roles():
            name = str(built_in.get("name") or "").strip().lower()
            if not name or name in seen_names:
                continue
            perms = [str(value).strip() for value in (built_in.get("permissions") or []) if str(value).strip()]
            normalized.append({"name": name, "permissions": sorted(set(perms))})
            seen_names.add(name)
        if not normalized:
            normalized = self._default_roles()
        payload["roles"] = normalized
        if persisted_payload != payload:
            self._write_json_file(self._roles_path, payload)
        return payload

    def _role_exists(self, role_name: str) -> bool:
        role = str(role_name or "").strip().lower()
        if not role:
            return False
        for item in self.list_roles():
            if item.get("name") == role:
                return True
        return False

    def _load_sessions_doc(self) -> dict[str, Any]:
        payload = self._load_json_file(self._sessions_path, {"sessions": []})
        if not isinstance(payload, dict):
            return {"sessions": []}
        if not isinstance(payload.get("sessions"), list):
            payload["sessions"] = []
        return payload

    def _load_onboarding_doc(self) -> dict[str, Any]:
        payload = self._load_json_file(
            self._onboarding_path,
            {
                "completed": False,
                "completed_at": 0,
                "completed_by": "",
            },
        )
        if not isinstance(payload, dict):
            payload = {
                "completed": False,
                "completed_at": 0,
                "completed_by": "",
            }
        payload["completed"] = bool(payload.get("completed", False))
        payload["completed_at"] = int(payload.get("completed_at") or 0)
        payload["completed_by"] = str(payload.get("completed_by") or "").strip()
        return payload

    def _find_user(self, username: str) -> dict[str, Any] | None:
        name = str(username or "").strip().lower()
        if not name:
            return None
        users_doc = self._load_users_doc()
        for item in users_doc.get("users", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("username") or "").strip().lower() == name:
                return item
        return None

    def _persist_user_record(self, target: dict[str, Any]) -> None:
        users_doc = self._load_users_doc()
        users = users_doc.setdefault("users", [])
        target_name = str(target.get("username") or "").strip().lower()
        for index, item in enumerate(users):
            if not isinstance(item, dict):
                continue
            if str(item.get("username") or "").strip().lower() == target_name:
                users[index] = target
                self._write_json_file(self._users_path, users_doc)
                return
        users.append(target)
        self._write_json_file(self._users_path, users_doc)

    def _provision_ldap_shadow_user(
        self,
        username: str,
        password: str,
        *,
        existing_user: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if self._ldap_authenticate is None:
            return None
        payload = self._ldap_authenticate(str(username or "").strip(), str(password or ""))
        if not isinstance(payload, dict):
            return None
        user = existing_user if isinstance(existing_user, dict) else self._find_user(username)
        if user is None:
            user = {
                "username": str(payload.get("username") or username).strip(),
                "role": str(payload.get("role") or "viewer").strip().lower() or "viewer",
                "created_at": int(self._now()),
                "enabled": True,
                "auth_source": "ldap",
            }
            tenant_id = payload.get("tenant_id")
            if tenant_id is not None and str(tenant_id).strip():
                user["tenant_id"] = str(tenant_id).strip()
            self._persist_user_record(user)
            return user
        user["auth_source"] = "ldap"
        if not user.get("role"):
            user["role"] = str(payload.get("role") or "viewer").strip().lower() or "viewer"
        self._persist_user_record(user)
        return user


def default_now() -> float:
    return time.time()
