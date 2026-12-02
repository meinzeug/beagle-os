"""Server settings service for the Beagle control plane.

Provides read/write access to server configuration:
- General (hostname, timezone, server name)
- Security (TLS/Let's Encrypt, password policy, session settings)
- Firewall (Beagle nftables baseline)
- Network (interfaces, DNS)
- Services (systemd service status/restart)
- Updates (apt update check / apply + repo auto-update)
- Backup (configuration)
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable

from core.persistence.json_state_store import JsonStateStore
from webhook_service import WebhookService

_SETTINGS_FILE = "/etc/beagle/server-settings.json"

_MANAGED_SERVICES = [
    "beagle-control-plane",
    "beagle-usb-tunnel",
    "beagle-websockify",
    "beagle-artifacts-refresh",
    "beagle-artifacts-refresh.timer",
    "beagle-artifacts-watchdog",
    "beagle-artifacts-watchdog.timer",
    "beagle-repo-auto-update",
    "beagle-repo-auto-update.timer",
    "beagle-system-updates",
    "beagle-system-updates.timer",
    "nginx",
]

_REQUIRED_ARTIFACTS = [
    "beagle-downloads-status.json",
    "pve-thin-client-live-usb-latest.sh",
    "pve-thin-client-live-usb-latest.ps1",
    "pve-thin-client-usb-installer-latest.sh",
    "pve-thin-client-usb-installer-latest.ps1",
    "pve-thin-client-usb-payload-latest.tar.gz",
]

_PUBLIC_THIN_CLIENT_LATEST_ARTIFACTS = [
    "pve-thin-client-usb-installer-latest.sh",
    "pve-thin-client-usb-installer-latest.ps1",
    "pve-thin-client-live-usb-latest.sh",
    "pve-thin-client-live-usb-latest.ps1",
    "pve-thin-client-usb-payload-latest.tar.gz",
]

_SAFE_TIMEZONE_PATTERN = re.compile(r"^[A-Za-z_]+/[A-Za-z0-9_/+-]+$")
_SAFE_HOSTNAME_PATTERN = re.compile(
    r"^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$"
)
_SAFE_DOMAIN_PATTERN = re.compile(
    r"^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)*[a-zA-Z]{2,}$"
)
_SAFE_IP_PATTERN = re.compile(
    r"^(\d{1,3}\.){3}\d{1,3}$"
)
_SAFE_SERVICE_NAME = re.compile(r"^[A-Za-z0-9_.@-]+$")
_ACME_WEBROOT = Path("/var/lib/beagle/acme-webroot")
_CERTBOT_BASE_DIR = Path("/var/lib/beagle/beagle-manager/letsencrypt")
_CERTBOT_CONFIG_DIR = _CERTBOT_BASE_DIR / "config"
_CERTBOT_WORK_DIR = _CERTBOT_BASE_DIR / "work"
_CERTBOT_LOGS_DIR = _CERTBOT_BASE_DIR / "logs"
_BEAGLE_TLS_DIR = Path("/etc/beagle/tls")
_BEAGLE_TLS_CERT_PATH = _BEAGLE_TLS_DIR / "beagle-proxy.crt"
_BEAGLE_TLS_KEY_PATH = _BEAGLE_TLS_DIR / "beagle-proxy.key"
_NGINX_TLS_CONFIG_CANDIDATES = [
    Path("/etc/nginx/sites-enabled/beagle-web-ui"),
    Path("/etc/nginx/sites-enabled/beagle-proxy.conf"),
    Path("/etc/nginx/sites-enabled/beagle-proxy"),
]
_NGINX_PID_CANDIDATES = [Path("/run/nginx.pid"), Path("/var/run/nginx.pid")]
_ARTIFACT_WATCHDOG_STATUS_FILE = Path("/var/lib/beagle/artifact-watchdog-status.json")
_ARTIFACT_BUILD_HISTORY_FILE = Path("/var/lib/beagle/artifact-build-history.json")
_ARTIFACT_WATCHDOG_RULE_FILE = Path("/etc/polkit-1/rules.d/49-beagle-artifacts-watchdog.rules")
_REPO_AUTO_UPDATE_STATUS_FILE = Path("/var/lib/beagle/repo-auto-update-status.json")
_REPO_AUTO_UPDATE_FORCE_FILE = Path("/var/lib/beagle/repo-auto-update-force")
_REPO_AUTO_UPDATE_RULE_FILE = Path("/etc/polkit-1/rules.d/49-beagle-repo-auto-update.rules")
_SYSTEM_UPDATES_STATUS_FILE = Path("/var/lib/beagle/system-updates-status.json")
_SYSTEM_UPDATES_RULE_FILE = Path("/etc/polkit-1/rules.d/49-beagle-system-updates.rules")
_SYSTEM_UPDATES_SERVICE_NAME = "beagle-system-updates.service"
_SYSTEM_UPDATES_TIMER_NAME = "beagle-system-updates.timer"
_DEFAULT_REPO_AUTO_UPDATE_URL = "https://github.com/meinzeug/beagle-os.git"
_DEFAULT_REPO_AUTO_UPDATE_BRANCH = "main"
_DEFAULT_REPO_AUTO_UPDATE_CHANNEL = "stable"
_DEFAULT_REPO_AUTO_UPDATE_ENABLED = True
_DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES = 1
_DEFAULT_ARTIFACT_WATCHDOG_ENABLED = True
_DEFAULT_ARTIFACT_WATCHDOG_MAX_AGE_HOURS = 6
_DEFAULT_ARTIFACT_WATCHDOG_AUTO_REPAIR = True
_BEAGLE_FIREWALL_EXTRA_RULES = Path("/etc/beagle/beagle-firewall-extra.rules")
_BEAGLE_FIREWALL_ACTION_FILE = Path(os.environ.get("BEAGLE_FIREWALL_ACTION_FILE", "/run/beagle-control-plane/firewall-action.env"))
_BEAGLE_FIREWALL_STATUS_FILE = Path(os.environ.get("BEAGLE_FIREWALL_STATUS_FILE", "/run/beagle-control-plane/firewall-action.status"))
_BEAGLE_FIREWALL_APPLY_SERVICE = "beagle-firewall-apply.service"
_SAFE_FIREWALL_PORT_RULE = re.compile(
    r"^(?P<action>allow|deny|drop)\s+(?P<port>[0-9]{1,5})(?:/(?P<proto>tcp|udp))?$",
    re.IGNORECASE,
)


def _normalize_update_channel(value: Any, *, fallback: str = _DEFAULT_REPO_AUTO_UPDATE_CHANNEL) -> str:
    channel = str(value or "").strip().lower()
    if channel in {"stable", "rolling"}:
        return channel
    return "rolling" if str(fallback or "").strip().lower() == "rolling" else "stable"





class ServerSettingsService:
    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        install_dir: Path | None = None,
        utcnow: Callable[[], str] | None = None,
        webhook_service: WebhookService | None = None,
    ) -> None:
        self._data_dir = data_dir or Path("/etc/beagle")
        self._install_dir = install_dir or Path(os.environ.get("BEAGLE_INSTALL_DIR", "/opt/beagle"))
        self._utcnow = utcnow or (lambda: "")
        self._settings_path = self._data_dir / "server-settings.json"
        self._settings_store = JsonStateStore(self._settings_path, default_factory=dict, mode=0o600)
        self._webhook_service = webhook_service or WebhookService(
            data_dir=self._data_dir,
            utcnow=self._utcnow,
        )

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _load_settings(self) -> dict[str, Any]:
        try:
            payload = self._settings_store.load()
            if isinstance(payload, dict):
                return payload
        except OSError:
            pass
        return {}

    def _save_settings(self, data: dict[str, Any]) -> None:
        self._settings_store.save(data)

    # ------------------------------------------------------------------
    # General settings
    # ------------------------------------------------------------------

    def get_general(self) -> dict[str, Any]:
        settings = self._load_settings()
        hostname = _run_cmd(["hostname", "-f"], fallback=_run_cmd(["hostname"]))
        timezone = _run_cmd(["timedatectl", "show", "--property=Timezone", "--value"])
        return {
            "hostname": hostname,
            "timezone": timezone,
            "server_name": settings.get("server_name", hostname),
            "public_url": settings.get("public_url", ""),
        }

    def update_general(self, payload: dict[str, Any]) -> dict[str, Any]:
        settings = self._load_settings()
        errors: list[str] = []

        if "server_name" in payload:
            name = str(payload["server_name"]).strip()
            if len(name) > 128:
                errors.append("server_name too long (max 128)")
            else:
                settings["server_name"] = name

        if "public_url" in payload:
            url = str(payload["public_url"]).strip()
            if url and not url.startswith("https://"):
                errors.append("public_url must start with https://")
            elif len(url) > 256:
                errors.append("public_url too long")
            else:
                settings["public_url"] = url

        if "hostname" in payload:
            h = str(payload["hostname"]).strip()
            if not _SAFE_HOSTNAME_PATTERN.match(h):
                errors.append("invalid hostname format")
            else:
                current_hostname = _run_cmd(["hostname", "-f"], fallback=_run_cmd(["hostname"], fallback=""))
                if h != str(current_hostname or "").strip():
                    result = _run_cmd(["hostnamectl", "set-hostname", h], check=True)
                    if result is None:
                        errors.append("failed to set hostname")

        if "timezone" in payload:
            tz = str(payload["timezone"]).strip()
            if not _SAFE_TIMEZONE_PATTERN.match(tz):
                errors.append("invalid timezone format")
            else:
                result = _run_cmd(["timedatectl", "set-timezone", tz], check=True)
                if result is None:
                    errors.append("failed to set timezone")

        if errors:
            return {"ok": False, "errors": errors}

        self._save_settings(settings)
        return {"ok": True, "settings": self.get_general()}

    # ------------------------------------------------------------------
    # Security / TLS
    # ------------------------------------------------------------------

    def get_security(self) -> dict[str, Any]:
        settings = self._load_settings()
        tls_info = self._get_tls_info()
        return {
            "tls": tls_info,
            "password_policy": {
                "min_length": settings.get("password_min_length", 8),
            },
            "session": {
                "idle_timeout_minutes": settings.get("session_idle_timeout", 30),
                "max_sessions_per_user": settings.get("max_sessions_per_user", 5),
            },
        }

    def update_security(self, payload: dict[str, Any]) -> dict[str, Any]:
        settings = self._load_settings()
        errors: list[str] = []

        if "password_policy" in payload:
            pp = payload["password_policy"]
            if isinstance(pp, dict):
                ml = pp.get("min_length")
                if ml is not None:
                    ml = int(ml)
                    if ml < 8 or ml > 128:
                        errors.append("min_length must be between 8 and 128")
                    else:
                        settings["password_min_length"] = ml

        if "session" in payload:
            sess = payload["session"]
            if isinstance(sess, dict):
                idle = sess.get("idle_timeout_minutes")
                if idle is not None:
                    idle = int(idle)
                    if idle < 5 or idle > 1440:
                        errors.append("idle_timeout must be between 5 and 1440 minutes")
                    else:
                        settings["session_idle_timeout"] = idle
                max_s = sess.get("max_sessions_per_user")
                if max_s is not None:
                    max_s = int(max_s)
                    if max_s < 1 or max_s > 50:
                        errors.append("max_sessions must be between 1 and 50")
                    else:
                        settings["max_sessions_per_user"] = max_s

        if errors:
            return {"ok": False, "errors": errors}

        self._save_settings(settings)
        return {"ok": True, "settings": self.get_security()}

    def request_letsencrypt(self, domain: str, email: str) -> dict[str, Any]:
        domain = str(domain).strip().lower()
        email = str(email).strip().lower()

        if not _SAFE_DOMAIN_PATTERN.match(domain):
            return {"ok": False, "error": "invalid domain format"}
        if not email or "@" not in email or len(email) > 254:
            return {"ok": False, "error": "invalid email"}

        # Check certbot availability
        certbot = _which("certbot")
        if not certbot:
            return {"ok": False, "error": "certbot not installed on this server"}

        if _domain_has_ipv6_records(domain) and not _host_has_global_ipv6():
            return {
                "ok": False,
                "error": (
                    "domain has an AAAA/IPv6 DNS record, but this server has no global IPv6 address. "
                    "Remove the AAAA record or configure public IPv6 before requesting a Let's Encrypt certificate."
                ),
            }

        # Use --webroot authenticator so certbot never touches nginx itself.
        # The nginx config exposes /.well-known/acme-challenge/ from this dir
        # on port 80 before the HTTPS redirect, so the ACME HTTP-01 challenge
        # works without needing polkit/systemd-run or nginx plugin privileges.
        acme_webroot = _ACME_WEBROOT
        acme_webroot.mkdir(parents=True, exist_ok=True)
        challenge_dir = acme_webroot / ".well-known" / "acme-challenge"
        challenge_dir.mkdir(parents=True, exist_ok=True)
        for path in (acme_webroot, acme_webroot / ".well-known", challenge_dir):
            path.chmod(0o755)
        _CERTBOT_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        _CERTBOT_WORK_DIR.mkdir(parents=True, exist_ok=True)
        _CERTBOT_LOGS_DIR.mkdir(parents=True, exist_ok=True)

        result = _run_certbot_command(
            [
                certbot, "certonly", "--webroot", "--reuse-key",
                "-w", str(acme_webroot),
                "--config-dir", str(_CERTBOT_CONFIG_DIR),
                "--work-dir", str(_CERTBOT_WORK_DIR),
                "--logs-dir", str(_CERTBOT_LOGS_DIR),
                "-d", domain,
                "--non-interactive",
                "--agree-tos",
                "-m", email,
            ],
            timeout=120,
        )

        if result.returncode != 0:
            stderr = (result.stderr or "").strip()[-500:]
            return {"ok": False, "error": f"certbot failed: {stderr}"}

        switched, switch_error = _switch_nginx_tls_to_letsencrypt(domain)
        if not switched:
            return {"ok": False, "error": f"certificate issued but nginx switch failed: {switch_error}"}

        # Update settings
        settings = self._load_settings()
        settings["tls_domain"] = domain
        settings["tls_email"] = email
        settings["tls_provider"] = "letsencrypt"
        self._save_settings(settings)

        return {"ok": True, "message": f"Certificate issued for {domain}"}

    def get_tls_status(self) -> dict[str, Any]:
        return {"ok": True, "tls": self._get_tls_info()}

    def _get_tls_info(self) -> dict[str, Any]:
        settings = self._load_settings()
        domain = settings.get("tls_domain", "")
        provider = settings.get("tls_provider", "self-signed")

        certbot_paths = [
            Path(f"/etc/letsencrypt/live/{domain}/fullchain.pem"),
            _CERTBOT_CONFIG_DIR / "live" / domain / "fullchain.pem",
        ] if domain else []
        certbot_path = ""
        for candidate in certbot_paths:
            try:
                if candidate.exists():
                    certbot_path = str(candidate)
                    break
            except OSError:
                continue

        beagle_cert_exists = _BEAGLE_TLS_CERT_PATH.is_file()
        beagle_key_exists = _BEAGLE_TLS_KEY_PATH.is_file()
        cert_exists = bool(certbot_path or (beagle_cert_exists and beagle_key_exists))
        active_cert_path = certbot_path or (str(_BEAGLE_TLS_CERT_PATH) if beagle_cert_exists else "")
        nginx_letsencrypt_active = False

        # Check nginx TLS config
        nginx_tls = False
        for nginx_path in _NGINX_TLS_CONFIG_CANDIDATES:
            try:
                nginx_conf = nginx_path.read_text()
            except OSError:
                continue
            if "ssl_certificate" in nginx_conf:
                nginx_tls = True
            if certbot_path and certbot_path in nginx_conf:
                nginx_letsencrypt_active = True
                break
            if provider == "letsencrypt" and str(_BEAGLE_TLS_CERT_PATH) in nginx_conf and beagle_cert_exists:
                nginx_letsencrypt_active = True
                break

        return {
            "domain": domain,
            "provider": provider,
            "certificate_exists": cert_exists,
            "certificate_path": active_cert_path,
            "beagle_tls_certificate_exists": beagle_cert_exists,
            "beagle_tls_key_exists": beagle_key_exists,
            "nginx_tls_enabled": nginx_tls,
            "nginx_tls_uses_letsencrypt": nginx_letsencrypt_active,
            "email": settings.get("tls_email", ""),
        }

    # ------------------------------------------------------------------
    # Firewall
    # ------------------------------------------------------------------

    def _firewall_script(self) -> Path:
        return self._install_dir / "scripts" / "apply-beagle-firewall.sh"

    def _read_firewall_extra_rules(self) -> list[str]:
        try:
            return [
                line.strip()
                for line in _BEAGLE_FIREWALL_EXTRA_RULES.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
        except OSError:
            return []

    def _write_firewall_extra_rules(self, rules: list[str]) -> None:
        _BEAGLE_FIREWALL_EXTRA_RULES.parent.mkdir(parents=True, exist_ok=True)
        content = "# Managed by Beagle Web Console. Syntax is nft input-chain snippets.\n"
        content += "\n".join(rules)
        if rules:
            content += "\n"
        tmp = _BEAGLE_FIREWALL_EXTRA_RULES.with_suffix(".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(str(tmp), str(_BEAGLE_FIREWALL_EXTRA_RULES))
        try:
            os.chmod(str(_BEAGLE_FIREWALL_EXTRA_RULES), 0o600)
        except OSError:
            pass

    def _run_firewall_script(self, action: str) -> subprocess.CompletedProcess[str] | None:
        return self._run_firewall_script_args([action])

    def _run_firewall_script_args(self, args: list[str]) -> subprocess.CompletedProcess[str] | None:
        script = self._firewall_script()
        if not script.exists():
            return subprocess.CompletedProcess([str(script), *args], 127, "", "firewall script not found")
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            systemd_result = self._run_firewall_systemd_action(args)
            if systemd_result is not None and systemd_result.returncode == 0:
                return systemd_result
            if systemd_result is not None and not shutil.which("sudo"):
                return systemd_result
        cmd = [str(script), *args]
        if hasattr(os, "geteuid") and os.geteuid() != 0 and shutil.which("sudo"):
            cmd = ["sudo", "-n", *cmd]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _run_firewall_systemd_action(self, args: list[str]) -> subprocess.CompletedProcess[str] | None:
        request = self._firewall_systemd_request(args)
        if request is None:
            return None
        try:
            _BEAGLE_FIREWALL_ACTION_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = _BEAGLE_FIREWALL_ACTION_FILE.with_name(f".{_BEAGLE_FIREWALL_ACTION_FILE.name}.{os.getpid()}.tmp")
            tmp.write_text(request, encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(str(tmp), str(_BEAGLE_FIREWALL_ACTION_FILE))
            try:
                _BEAGLE_FIREWALL_STATUS_FILE.unlink()
            except FileNotFoundError:
                pass
        except OSError as exc:
            return subprocess.CompletedProcess(
                ["systemctl", "start", _BEAGLE_FIREWALL_APPLY_SERVICE],
                1,
                "",
                f"firewall action request failed: {exc}",
            )
        systemd_result = _run_systemctl_privileged(["start", _BEAGLE_FIREWALL_APPLY_SERVICE], timeout=45)
        if systemd_result.returncode != 0:
            return systemd_result
        return self._read_firewall_systemd_status(systemd_result)

    def _read_firewall_systemd_status(self, systemd_result: subprocess.CompletedProcess[str]) -> subprocess.CompletedProcess[str]:
        try:
            values: dict[str, str] = {}
            for line in _BEAGLE_FIREWALL_STATUS_FILE.read_text(encoding="utf-8").splitlines():
                key, sep, value = line.partition("=")
                if sep:
                    values[key] = value
            rc = int(values.get("BEAGLE_FIREWALL_RC", "0"))
            output = base64.b64decode(values.get("BEAGLE_FIREWALL_OUTPUT_B64", "")).decode("utf-8", errors="replace")
        except (OSError, ValueError):
            return systemd_result
        if rc == 0:
            return subprocess.CompletedProcess(systemd_result.args, rc, output, "")
        return subprocess.CompletedProcess(systemd_result.args, rc, "", output)

    def _firewall_systemd_request(self, args: list[str]) -> str | None:
        if not args:
            return None
        action = args[0].lstrip("-")
        action_arg = args[1] if len(args) > 1 else ""
        if action in {"enable", "disable", "status"}:
            return f"BEAGLE_FIREWALL_ACTION={action}\nBEAGLE_FIREWALL_ARG_B64=\n"
        if action == "add-extra-rule":
            if not re.fullmatch(r"(tcp|udp) dport [0-9]{1,5} (accept|drop)", action_arg):
                return None
            encoded = base64.b64encode(action_arg.encode("utf-8")).decode("ascii")
            return f"BEAGLE_FIREWALL_ACTION=add-extra-rule\nBEAGLE_FIREWALL_ARG_B64={encoded}\n"
        if action == "delete-extra-rule":
            if not re.fullmatch(r"[0-9]+", action_arg):
                return None
            encoded = base64.b64encode(action_arg.encode("utf-8")).decode("ascii")
            return f"BEAGLE_FIREWALL_ACTION=delete-extra-rule\nBEAGLE_FIREWALL_ARG_B64={encoded}\n"
        return None

    def _format_firewall_rule(self, rule: str) -> str:
        m = _SAFE_FIREWALL_PORT_RULE.match(rule.strip())
        if not m:
            raise ValueError("rule must use: allow 443/tcp, allow 53/udp, deny 25/tcp")
        port = int(m.group("port"))
        if port < 1 or port > 65535:
            raise ValueError("port must be between 1 and 65535")
        proto = (m.group("proto") or "tcp").lower()
        action = m.group("action").lower()
        nft_action = "accept" if action == "allow" else "drop"
        return f"{proto} dport {port} {nft_action}"

    def get_firewall(self) -> dict[str, Any]:
        systemd_state = _run_cmd(["systemctl", "is-active", "nftables"])
        nft_status = _run_cmd(["nft", "list", "table", "inet", "beagle_guard"])
        guard_status = self._run_firewall_script("--status")
        rules: list[dict[str, Any]] = [
            {"number": "std-host", "rule": "allow 22/tcp, 80/tcp, 443/tcp for SSH, WebUI, API and downloads", "managed": True},
            {"number": "std-vm-services", "rule": "allow VM bridge DNS/DHCP and local Beagle API/RPC callbacks", "managed": True},
            {"number": "std-vm-forward", "rule": "allow VM bridge egress and explicit DNAT stream forwards", "managed": True},
            {"number": "std-cluster", "rule": "allow 9088/9089 only from localhost, VM bridges and cluster peers", "managed": True},
        ]

        active = bool(
            (guard_status and guard_status.returncode == 0 and guard_status.stdout.strip() == "active")
            or (nft_status and "table inet beagle_guard" in nft_status)
        )
        for idx, line in enumerate(self._read_firewall_extra_rules(), start=1):
            rules.append({"number": str(idx), "rule": line, "managed": False})

        raw_lines = []
        if nft_status:
            for line in nft_status.splitlines():
                line = line.strip()
                if not line or line in {"{", "}"}:
                    continue
                raw_lines.append(line)

        return {
            "active": active,
            "engine": "nftables",
            "service_active": systemd_state == "active",
            "guard_table": active,
            "rules": rules,
            "raw_status": "\n".join(raw_lines)[:4000],
        }

    def update_firewall(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action", "")).strip()
        errors: list[str] = []

        if action == "enable":
            r = self._run_firewall_script("--enable")
            if r is None or r.returncode != 0:
                errors.append(f"firewall enable failed: {((r.stderr if r else '') or '').strip()[:200]}")

        elif action == "disable":
            r = self._run_firewall_script("--disable")
            if r is None or r.returncode != 0:
                errors.append(f"firewall disable failed: {((r.stderr if r else '') or '').strip()[:200]}")

        elif action == "add_rule":
            rule_str = str(payload.get("rule", "")).strip()
            if not rule_str or len(rule_str) > 200:
                errors.append("invalid rule")
            else:
                try:
                    nft_rule = self._format_firewall_rule(rule_str)
                    r = self._run_firewall_script_args(["--add-extra-rule", nft_rule])
                    if r is None or r.returncode != 0:
                        errors.append(f"firewall rule failed: {((r.stderr if r else '') or '').strip()[:200]}")
                except ValueError as exc:
                    errors.append(str(exc))

        elif action == "delete_rule":
            rule_num = str(payload.get("rule_number", "")).strip()
            if not rule_num.isdigit():
                errors.append("invalid rule number")
            else:
                idx = int(rule_num) - 1
                rules = self._read_firewall_extra_rules()
                if idx < 0 or idx >= len(rules):
                    errors.append("unknown rule number")
                else:
                    r = self._run_firewall_script_args(["--delete-extra-rule", rule_num])
                    if r is None or r.returncode != 0:
                        errors.append(f"firewall delete failed: {((r.stderr if r else '') or '').strip()[:200]}")

        else:
            errors.append(f"unknown action: {action}")

        if errors:
            return {"ok": False, "errors": errors}
        return {"ok": True, "firewall": self.get_firewall()}

    # ------------------------------------------------------------------
    # Network
    # ------------------------------------------------------------------

    def get_network(self) -> dict[str, Any]:
        interfaces: list[dict[str, Any]] = []
        raw = _run_cmd(["ip", "-j", "addr", "show"])
        if raw:
            try:
                ifaces = json.loads(raw)
                for iface in ifaces:
                    name = iface.get("ifname", "")
                    if name == "lo":
                        continue
                    addrs = []
                    for addr_info in iface.get("addr_info", []):
                        addrs.append({
                            "address": addr_info.get("local", ""),
                            "prefix": addr_info.get("prefixlen", ""),
                            "family": addr_info.get("family", ""),
                        })
                    interfaces.append({
                        "name": name,
                        "state": iface.get("operstate", "UNKNOWN"),
                        "mac": iface.get("address", ""),
                        "addresses": addrs,
                    })
            except (json.JSONDecodeError, TypeError):
                pass

        dns_servers: list[str] = []
        try:
            resolv = Path("/etc/resolv.conf").read_text()
            for line in resolv.splitlines():
                if line.strip().startswith("nameserver"):
                    parts = line.split()
                    if len(parts) >= 2:
                        dns_servers.append(parts[1])
        except OSError:
            pass

        gateway = _run_cmd(["ip", "route", "show", "default"])
        default_gw = ""
        if gateway:
            m = re.search(r"default via (\S+)", gateway)
            if m:
                default_gw = m.group(1)

        return {
            "interfaces": interfaces,
            "dns_servers": dns_servers,
            "default_gateway": default_gw,
        }

    def update_network_dns(self, payload: dict[str, Any]) -> dict[str, Any]:
        servers = payload.get("dns_servers", [])
        if not isinstance(servers, list) or len(servers) > 5:
            return {"ok": False, "error": "invalid dns_servers (max 5)"}

        validated: list[str] = []
        for s in servers:
            s = str(s).strip()
            if not _SAFE_IP_PATTERN.match(s):
                return {"ok": False, "error": f"invalid DNS IP: {s}"}
            validated.append(s)

        # Write to resolved.conf.d or resolvconf
        conf_dir = Path("/etc/systemd/resolved.conf.d")
        if conf_dir.exists() or Path("/etc/systemd/resolved.conf").exists():
            conf_dir.mkdir(parents=True, exist_ok=True)
            dns_line = " ".join(validated)
            content = f"[Resolve]\nDNS={dns_line}\n"
            (conf_dir / "beagle-dns.conf").write_text(content)
            _run_cmd(["systemctl", "restart", "systemd-resolved"], check=True)
        else:
            # Fallback: write /etc/resolv.conf
            lines = [f"nameserver {s}" for s in validated]
            Path("/etc/resolv.conf").write_text("\n".join(lines) + "\n")

        return {"ok": True, "dns_servers": validated}

    # ------------------------------------------------------------------
    # Services
    # ------------------------------------------------------------------

    def get_services(self) -> dict[str, Any]:
        services: list[dict[str, Any]] = []
        for svc in _MANAGED_SERVICES:
            status = _run_cmd(["systemctl", "is-active", svc]) or "unknown"
            enabled = _run_cmd(["systemctl", "is-enabled", svc]) or "unknown"
            services.append({
                "name": svc,
                "status": status.strip(),
                "enabled": enabled.strip(),
            })
        return {"services": services}

    def restart_service(self, name: str) -> dict[str, Any]:
        name = str(name).strip()
        if name not in _MANAGED_SERVICES:
            return {"ok": False, "error": f"service '{name}' is not managed by Beagle"}
        if not _SAFE_SERVICE_NAME.match(name):
            return {"ok": False, "error": "invalid service name"}

        r = subprocess.run(
            ["systemctl", "restart", name],
            capture_output=True, text=True, timeout=30,
        )
        if r.returncode != 0:
            return {"ok": False, "error": f"restart failed: {r.stderr.strip()[:200]}"}

        new_status = _run_cmd(["systemctl", "is-active", name]) or "unknown"
        return {"ok": True, "name": name, "status": new_status.strip()}

    # ------------------------------------------------------------------
    # Updates
    # ------------------------------------------------------------------

    def get_updates(self) -> dict[str, Any]:
        # Check for available updates
        _run_cmd(["apt-get", "update", "-qq"], check=True)
        upgradable_raw = _run_cmd(["apt", "list", "--upgradable"])
        upgradable: list[dict[str, str]] = []
        if upgradable_raw:
            for line in upgradable_raw.splitlines():
                if "/" in line and "Listing" not in line:
                    parts = line.split("/")
                    pkg_name = parts[0] if parts else line
                    upgradable.append({"package": pkg_name, "line": line.strip()})

        return {
            "upgradable_count": len(upgradable),
            "upgradable": upgradable[:100],
            "source": "apt",
            "system_updates": self.get_system_updates_status(),
            "repo_auto_update": self.get_repo_auto_update(),
        }

    def get_update_stream_snapshot(self) -> dict[str, Any]:
        """Return the live parts of the Updates page without running apt."""
        return {
            "ok": True,
            "source": "sse",
            "repo_auto_update": self.get_repo_auto_update(),
            "artifacts": self.get_artifacts(),
        }

    def stream_update_events(
        self,
        *,
        max_events: int = 300,
        poll_interval: float = 2.0,
    ):
        """Yield SSE-framed live snapshots for the Updates page.

        The stream intentionally skips apt-get update/list. Package checks are
        comparatively expensive and stay behind the explicit refresh endpoint.
        """
        def encode(event_name: str, payload: dict[str, Any]) -> bytes:
            body = (
                f"event: {event_name}\n"
                f"data: {json.dumps(payload, ensure_ascii=True, separators=(',', ':'))}\n\n"
            )
            return body.encode("utf-8")

        yield encode("hello", {"ok": True, "source": "updates", "ts": self._utcnow()})
        last_signature = ""
        for index in range(max(1, int(max_events))):
            payload = self.get_update_stream_snapshot()
            payload["stream"] = {
                "seq": index + 1,
                "poll_interval_seconds": poll_interval,
                "ts": self._utcnow(),
            }
            signature = json.dumps(
                {
                    "repo": payload.get("repo_auto_update", {}),
                    "system_updates": payload.get("system_updates", {}),
                    "artifact_refresh": (payload.get("artifacts", {}) or {}).get("refresh_status", {}),
                    "artifact_missing": (payload.get("artifacts", {}) or {}).get("missing", []),
                    "artifact_services": (payload.get("artifacts", {}) or {}).get("services", {}),
                    "artifact_primary": (payload.get("artifacts", {}) or {}).get("primary_status", {}),
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            if signature != last_signature or index % 15 == 0:
                last_signature = signature
                yield encode("updates", payload)
            time.sleep(max(0.5, float(poll_interval)))
        yield encode("done", {"ok": True, "ts": self._utcnow()})

    def get_repo_auto_update(self) -> dict[str, Any]:
        settings = self._load_settings()
        status: dict[str, Any] = {}
        try:
            if _REPO_AUTO_UPDATE_STATUS_FILE.is_file():
                loaded = json.loads(_REPO_AUTO_UPDATE_STATUS_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    status.update(loaded)
        except (OSError, json.JSONDecodeError):
            status = {"error": "unreadable"}
        legacy_default_channel = (
            "rolling"
            if "repo_auto_update_channel" not in settings
            and any(str(status.get(key) or "").strip() for key in ("checked_at", "current_commit", "remote_commit"))
            else _DEFAULT_REPO_AUTO_UPDATE_CHANNEL
        )
        config = {
            "enabled": bool(settings.get("repo_auto_update_enabled", _DEFAULT_REPO_AUTO_UPDATE_ENABLED)),
            "repo_url": str(settings.get("repo_auto_update_repo_url") or _DEFAULT_REPO_AUTO_UPDATE_URL).strip() or _DEFAULT_REPO_AUTO_UPDATE_URL,
            "branch": str(settings.get("repo_auto_update_branch") or _DEFAULT_REPO_AUTO_UPDATE_BRANCH).strip() or _DEFAULT_REPO_AUTO_UPDATE_BRANCH,
            "channel": _normalize_update_channel(settings.get("repo_auto_update_channel"), fallback=legacy_default_channel),
            "interval_minutes": int(settings.get("repo_auto_update_interval_minutes", _DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES) or _DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES),
        }

        if not config["enabled"]:
            status["enabled"] = False
            status["state"] = "disabled"
            status["update_available"] = False
            status["message"] = "Repo-Auto-Update ist deaktiviert."
        status.setdefault("state", "unknown")
        status.setdefault("checked_at", "")
        status.setdefault("last_update_at", "")
        status.setdefault("installed_version", "")
        status.setdefault("remote_version", "")
        status.setdefault("current_commit", "")
        status.setdefault("remote_commit", "")
        status.setdefault("update_available", False)
        status.setdefault("message", "Noch nicht geprueft.")

        return {
            "config": config,
            "status": status,
            "services": {
                "beagle-repo-auto-update.service": _run_cmd(["systemctl", "is-active", "beagle-repo-auto-update.service"], fallback="unknown") or "unknown",
                "beagle-repo-auto-update.timer": _run_cmd(["systemctl", "is-active", "beagle-repo-auto-update.timer"], fallback="unknown") or "unknown",
            },
            "start_capable": _can_start_systemd_unit("beagle-repo-auto-update.service", rule_file=_REPO_AUTO_UPDATE_RULE_FILE),
        }

    def get_system_updates_status(self) -> dict[str, Any]:
        status: dict[str, Any] = {}
        try:
            if _SYSTEM_UPDATES_STATUS_FILE.is_file():
                loaded = json.loads(_SYSTEM_UPDATES_STATUS_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    status.update(loaded)
        except (OSError, json.JSONDecodeError):
            status = {"status": "unknown", "error": "unreadable"}
        settings = self._load_settings()
        auto_enabled = bool(settings.get("repo_auto_update_enabled", _DEFAULT_REPO_AUTO_UPDATE_ENABLED))
        status.setdefault("status", "idle")
        status.setdefault("message", "Noch keine Systemupdate-Ausfuehrung vorhanden.")
        status.setdefault("reboot_required", Path("/run/reboot-required").exists())
        return {
            "auto_enabled": auto_enabled,
            "status": status,
            "services": {
                _SYSTEM_UPDATES_SERVICE_NAME: _run_cmd(["systemctl", "is-active", _SYSTEM_UPDATES_SERVICE_NAME], fallback="unknown") or "unknown",
                _SYSTEM_UPDATES_TIMER_NAME: _run_cmd(["systemctl", "is-active", _SYSTEM_UPDATES_TIMER_NAME], fallback="unknown") or "unknown",
            },
            "start_capable": _can_start_systemd_unit(_SYSTEM_UPDATES_SERVICE_NAME, rule_file=_SYSTEM_UPDATES_RULE_FILE),
        }

    def update_repo_auto_update(self, payload: dict[str, Any]) -> dict[str, Any]:
        settings = self._load_settings()
        errors: list[str] = []
        previous_enabled = bool(settings.get("repo_auto_update_enabled", _DEFAULT_REPO_AUTO_UPDATE_ENABLED))
        requested_enabled: bool | None = None

        enabled = payload.get("enabled")
        if enabled is not None:
            requested_enabled = bool(enabled)
            settings["repo_auto_update_enabled"] = requested_enabled

        repo_url = payload.get("repo_url")
        if repo_url is not None:
            repo_url = str(repo_url).strip()
            if not repo_url.startswith("https://github.com/") or not repo_url.endswith(".git"):
                errors.append("repo_url must point to a GitHub HTTPS repository and end with .git")
            else:
                settings["repo_auto_update_repo_url"] = repo_url

        branch = payload.get("branch")
        if branch is not None:
            branch = str(branch).strip()
            if not re.fullmatch(r"[A-Za-z0-9._/-]{1,120}", branch or ""):
                errors.append("branch contains invalid characters")
            else:
                settings["repo_auto_update_branch"] = branch

        channel = payload.get("channel")
        if channel is not None:
            normalized_channel = str(channel or "").strip().lower()
            if normalized_channel not in {"stable", "rolling"}:
                errors.append("channel must be stable or rolling")
            else:
                settings["repo_auto_update_channel"] = normalized_channel

        interval_minutes = payload.get("interval_minutes")
        if interval_minutes is not None:
            try:
                interval = int(interval_minutes)
            except (TypeError, ValueError):
                interval = 0
            if interval < 1 or interval > 1440:
                errors.append("interval_minutes must be between 1 and 1440")
            else:
                settings["repo_auto_update_interval_minutes"] = interval

        if errors:
            return {"ok": False, "errors": errors}

        self._save_settings(settings)
        if requested_enabled is not None and requested_enabled != previous_enabled:
            timer_result = self._set_repo_auto_update_timer(requested_enabled)
            if timer_result.returncode != 0:
                return {
                    "ok": False,
                    "errors": [f"repo-auto-update timer update failed: {(timer_result.stderr or timer_result.stdout).strip()[:240]}"],
                    "repo_auto_update": self.get_repo_auto_update(),
                }
            system_updates_result = self._set_system_updates_timer(requested_enabled)
            if system_updates_result.returncode != 0:
                return {
                    "ok": False,
                    "errors": [f"system-updates timer update failed: {(system_updates_result.stderr or system_updates_result.stdout).strip()[:240]}"],
                    "repo_auto_update": self.get_repo_auto_update(),
                }
        return {"ok": True, "repo_auto_update": self.get_repo_auto_update()}

    def _set_repo_auto_update_timer(self, enabled: bool) -> subprocess.CompletedProcess[str]:
        if enabled:
            return _run_systemctl_privileged(["enable", "--now", "beagle-repo-auto-update.timer"], timeout=30)
        stop_service = _run_systemctl_privileged(["stop", "beagle-repo-auto-update.service"], timeout=30)
        timer = _run_systemctl_privileged(["disable", "--now", "beagle-repo-auto-update.timer"], timeout=30)
        _run_systemctl_privileged(["reset-failed", "beagle-repo-auto-update.service"], timeout=30)
        if timer.returncode != 0:
            return timer
        return stop_service if stop_service.returncode != 0 else timer

    def _set_system_updates_timer(self, enabled: bool) -> subprocess.CompletedProcess[str]:
        if enabled:
            return _run_systemctl_privileged(["enable", "--now", _SYSTEM_UPDATES_TIMER_NAME], timeout=30)
        stop_service = _run_systemctl_privileged(["stop", _SYSTEM_UPDATES_SERVICE_NAME], timeout=30)
        timer = _run_systemctl_privileged(["disable", "--now", _SYSTEM_UPDATES_TIMER_NAME], timeout=30)
        _run_systemctl_privileged(["reset-failed", _SYSTEM_UPDATES_SERVICE_NAME], timeout=30)
        if timer.returncode != 0:
            return timer
        return stop_service if stop_service.returncode != 0 else timer

    def run_repo_auto_update(self) -> dict[str, Any]:
        try:
            _REPO_AUTO_UPDATE_FORCE_FILE.write_text("1\n", encoding="utf-8")
            try:
                shutil.chown(_REPO_AUTO_UPDATE_FORCE_FILE, group="beagle-manager")
            except Exception:
                pass
            _REPO_AUTO_UPDATE_FORCE_FILE.chmod(0o640)
        except OSError:
            pass
        r = _run_systemctl_privileged(["--no-block", "start", "beagle-repo-auto-update.service"], timeout=30)
        if r.returncode != 0:
            return {"ok": False, "error": f"repo auto update start failed: {r.stderr.strip()[:300]}"}
        return {"ok": True, "repo_auto_update": self.get_repo_auto_update()}

    def get_artifacts(self) -> dict[str, Any]:
        dist_dir = self._install_dir / "dist"
        status_file = dist_dir / "beagle-downloads-status.json"
        refresh_status_file = Path("/var/lib/beagle/refresh.status.json")
        version = ""
        try:
            version = (self._install_dir / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            version = ""
        artifacts: list[dict[str, Any]] = []
        for rel_path in _REQUIRED_ARTIFACTS:
            path = dist_dir / rel_path
            exists = path.is_file()
            size = 0
            mtime = None
            try:
                if exists:
                    stat = path.stat()
                    size = int(stat.st_size)
                    mtime = int(stat.st_mtime)
            except OSError:
                exists = False
            artifacts.append({
                "path": rel_path,
                "exists": exists,
                "size_bytes": size,
                "mtime_epoch": mtime,
            })

        status_json: dict[str, Any] = {}
        refresh_status: dict[str, Any] = {}
        for path, target in ((status_file, status_json), (refresh_status_file, refresh_status)):
            try:
                if path.is_file():
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        target.update(loaded)
            except (OSError, json.JSONDecodeError):
                target["error"] = "unreadable"

        missing = [item["path"] for item in artifacts if not item["exists"]]
        refresh_service = _run_cmd(["systemctl", "is-active", "beagle-artifacts-refresh.service"]) or "unknown"
        refresh_timer = _run_cmd(["systemctl", "is-active", "beagle-artifacts-refresh.timer"]) or "unknown"
        refresh_state = str(refresh_status.get("status") or "").strip().lower()
        refresh_service_state = refresh_service.strip()
        running_refresh = refresh_state in {"queued", "running"} or refresh_service_state in {"active", "activating"}
        build_activity = self._artifact_build_activity(
            refresh_status=refresh_status,
            running_refresh=running_refresh,
        )
        preflight = self._artifact_preflight(dist_dir=dist_dir, running_refresh=running_refresh)
        publish_gate = self._artifact_publish_gate(dist_dir=dist_dir, version=version)
        watchdog = self.get_artifact_watchdog(status_json=status_json, refresh_status=refresh_status)
        repo_auto_update = self.get_repo_auto_update()
        build_history = self._artifact_build_history()
        context = self._artifact_context(
            dist_dir=dist_dir,
            version=version,
            status_json=status_json,
            refresh_status=refresh_status,
            artifacts=artifacts,
            missing=missing,
            publish_gate=publish_gate,
            repo_auto_update=repo_auto_update,
            build_history=build_history,
        )
        live_events = self._artifact_live_events(
            refresh_status=refresh_status,
            build_activity=build_activity,
            repo_auto_update=repo_auto_update,
        )
        status_url = str(status_json.get("status_url") or "").strip()
        downloads_path = str(status_json.get("downloads_path") or "/beagle-downloads").strip() or "/beagle-downloads"
        if not downloads_path.startswith("/"):
            downloads_path = "/" + downloads_path
        ready = not missing and bool(status_json)
        primary_status = self._artifact_primary_status(
            ready=ready,
            missing=missing,
            running_refresh=running_refresh,
            refresh_status=refresh_status,
            build_activity=build_activity,
            watchdog=watchdog,
            publish_gate=publish_gate,
        )
        return {
            "dist_dir": str(dist_dir),
            "status_file": str(status_file),
            "refresh_status_file": str(refresh_status_file),
            "version": version or str(status_json.get("version") or "").strip(),
            "status": status_json,
            "refresh_status": refresh_status,
            "artifacts": artifacts,
            "missing": missing,
            "ready": ready,
            "running_refresh": running_refresh,
            "primary_status": primary_status,
            "build_activity": build_activity,
            "context": context,
            "live_events": live_events,
            "build_history": build_history,
            "repo_auto_update": repo_auto_update,
            "preflight": preflight,
            "publish_gate": publish_gate,
            "watchdog": watchdog,
            "links": {
                "status_json": status_url or f"{downloads_path.rstrip('/')}/beagle-downloads-status.json",
                "downloads_index": f"{downloads_path.rstrip('/')}/beagle-downloads-index.html",
            },
            "services": {
                "beagle-artifacts-refresh.service": refresh_service.strip(),
                "beagle-artifacts-refresh.timer": refresh_timer.strip(),
                "beagle-artifacts-watchdog.service": _run_cmd(["systemctl", "is-active", "beagle-artifacts-watchdog.service"], fallback="unknown") or "unknown",
                "beagle-artifacts-watchdog.timer": _run_cmd(["systemctl", "is-active", "beagle-artifacts-watchdog.timer"], fallback="unknown") or "unknown",
            },
        }

    def _artifact_context(
        self,
        *,
        dist_dir: Path,
        version: str,
        status_json: dict[str, Any],
        refresh_status: dict[str, Any],
        artifacts: list[dict[str, Any]],
        missing: list[str],
        publish_gate: dict[str, Any],
        repo_auto_update: dict[str, Any],
        build_history: list[dict[str, Any]],
    ) -> dict[str, Any]:
        config = repo_auto_update.get("config") if isinstance(repo_auto_update.get("config"), dict) else {}
        repo_status = repo_auto_update.get("status") if isinstance(repo_auto_update.get("status"), dict) else {}
        repo_url = str(config.get("repo_url") or repo_status.get("repo_url") or _DEFAULT_REPO_AUTO_UPDATE_URL).strip()
        branch = str(config.get("branch") or repo_status.get("branch") or _DEFAULT_REPO_AUTO_UPDATE_BRANCH).strip()
        current_commit = str(repo_status.get("current_commit") or "").strip()
        remote_commit = str(repo_status.get("remote_commit") or "").strip()
        installed_commit_file = self._install_dir / ".beagle-installed-commit"
        if not current_commit and installed_commit_file.is_file():
            try:
                current_commit = installed_commit_file.read_text(encoding="utf-8").strip()
            except OSError:
                current_commit = ""
        if not current_commit:
            current_commit = _run_cmd(["git", "rev-parse", "HEAD"], cwd=self._install_dir, fallback="") or ""

        github_repository = self._github_repository_from_url(repo_url)
        github_base = f"https://github.com/{github_repository}" if github_repository else ""
        github_commit = current_commit or remote_commit
        artifact_count = len(artifacts)
        present_artifacts = [item for item in artifacts if item.get("exists")]
        total_size = sum(int(item.get("size_bytes") or 0) for item in present_artifacts)
        version_value = str(version or status_json.get("version") or repo_status.get("installed_version") or "").strip()
        workflow_url = str(refresh_status.get("workflow_url") or status_json.get("workflow_url") or "").strip()
        workflow_run_id = str(refresh_status.get("workflow_run_id") or status_json.get("workflow_run_id") or "").strip()
        if not workflow_url and github_base and workflow_run_id:
            workflow_url = f"{github_base}/actions/runs/{workflow_run_id}"

        return {
            "repo": {
                "url": repo_url,
                "github_repository": github_repository,
                "branch": branch,
                "installed_version": str(repo_status.get("installed_version") or version_value or ""),
                "remote_version": str(repo_status.get("remote_version") or ""),
                "current_commit": current_commit,
                "remote_commit": remote_commit,
                "state": str(repo_status.get("state") or "unknown"),
                "message": str(repo_status.get("message") or ""),
                "checked_at": str(repo_status.get("checked_at") or ""),
                "update_available": bool(repo_status.get("update_available", False)),
            },
            "github": {
                "repository": github_repository,
                "branch_url": f"{github_base}/tree/{branch}" if github_base and branch else "",
                "commit_url": f"{github_base}/commit/{github_commit}" if github_base and github_commit else "",
                "actions_url": f"{github_base}/actions" if github_base else "",
                "workflow_run_id": workflow_run_id,
                "workflow_url": workflow_url,
                "release_url": f"{github_base}/releases/tag/v{version_value.lstrip('v')}" if github_base and version_value else "",
            },
            "downloads": {
                "dist_dir": str(dist_dir),
                "version": version_value,
                "artifact_count": artifact_count,
                "present_count": len(present_artifacts),
                "missing_count": len(missing),
                "total_size_bytes": total_size,
                "public_ready": bool(publish_gate.get("public_ready")),
                "missing_latest_count": len(publish_gate.get("missing_latest") or []),
                "missing_versioned_count": len(publish_gate.get("missing_versioned") or []),
            },
            "history": {
                "entries": len(build_history),
                "last_commits": [str(item.get("build_commit") or "")[:12] for item in build_history[-8:] if item.get("build_commit")],
            },
        }

    def _artifact_build_history(self) -> list[dict[str, Any]]:
        try:
            loaded = json.loads(_ARTIFACT_BUILD_HISTORY_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(loaded, list):
            return []
        return [item for item in loaded[-40:] if isinstance(item, dict)]

    @staticmethod
    def _github_repository_from_url(repo_url: str) -> str:
        value = str(repo_url or "").strip()
        if not value:
            return ""
        patterns = (
            r"^https://github\.com/([^/]+/[^/.]+)(?:\.git)?/?$",
            r"^git@github\.com:([^/]+/[^/.]+)(?:\.git)?$",
        )
        for pattern in patterns:
            match = re.match(pattern, value)
            if match:
                return match.group(1)
        return ""

    def _artifact_live_events(
        self,
        *,
        refresh_status: dict[str, Any],
        build_activity: dict[str, Any],
        repo_auto_update: dict[str, Any],
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []

        def add(source: str, message: str, *, ts: str = "", tone: str = "info") -> None:
            clean = re.sub(r"\s+", " ", str(message or "")).strip()
            if not clean:
                return
            events.append({
                "source": source,
                "message": clean[:320],
                "ts": str(ts or ""),
                "tone": tone,
            })

        add(
            "status",
            str(refresh_status.get("message") or refresh_status.get("step") or refresh_status.get("status") or ""),
            ts=str(refresh_status.get("updated_at") or refresh_status.get("started_at") or ""),
            tone="warn" if str(refresh_status.get("status") or "").lower() == "failed" else "info",
        )
        repo_status = repo_auto_update.get("status") if isinstance(repo_auto_update.get("status"), dict) else {}
        add(
            "github",
            str(repo_status.get("message") or repo_status.get("state") or ""),
            ts=str(repo_status.get("checked_at") or ""),
            tone="warn" if str(repo_status.get("state") or "").lower() == "error" else "info",
        )
        active_processes = build_activity.get("active_processes") if isinstance(build_activity.get("active_processes"), list) else []
        for process_info in active_processes[:6]:
            command = str((process_info or {}).get("command") or "")
            pid = str((process_info or {}).get("pid") or "")
            elapsed = str((process_info or {}).get("elapsed_seconds") or "")
            add("process", f"PID {pid} seit {elapsed}s: {command}", tone="process")

        journal = _run_cmd(
            [
                "journalctl",
                "-u", "beagle-artifacts-refresh.service",
                "-u", "beagle-artifacts-watchdog.service",
                "-n", "18",
                "--no-pager",
                "-o", "short-iso",
            ],
            fallback="",
            timeout=4,
        ) or ""
        for line in journal.splitlines()[-18:]:
            stripped = line.strip()
            if not stripped:
                continue
            parts = stripped.split(None, 3)
            ts = " ".join(parts[:2]) if len(parts) >= 2 else ""
            message = parts[3] if len(parts) >= 4 else stripped
            if any(secret_word in message.lower() for secret_word in ("password", "token", "secret", "authorization")):
                message = "[sensible Journal-Zeile ausgeblendet]"
            add("journal", message, ts=ts, tone="log")

        return events[-30:]

    def _artifact_primary_status(
        self,
        *,
        ready: bool,
        missing: list[str],
        running_refresh: bool,
        refresh_status: dict[str, Any],
        build_activity: dict[str, Any],
        watchdog: dict[str, Any],
        publish_gate: dict[str, Any],
    ) -> dict[str, Any]:
        refresh_state = str(refresh_status.get("status") or "").strip().lower()
        watchdog_state = str(((watchdog or {}).get("status") or {}).get("state") or "").strip().lower()
        label = str((build_activity or {}).get("label") or refresh_status.get("step") or "").strip()
        detail = str((build_activity or {}).get("detail") or refresh_status.get("message") or "").strip()
        if running_refresh:
            return {
                "state": "building",
                "severity": "info",
                "label": label or "Build laeuft",
                "message": detail or "Artefakte werden gerade neu erzeugt. Fehlende Dateien sind waehrenddessen normal.",
            }
        if refresh_state == "failed":
            return {
                "state": "failed",
                "severity": "warn",
                "label": "Build fehlgeschlagen",
                "message": str(refresh_status.get("message") or refresh_status.get("error_excerpt") or "Der letzte Artifact-Refresh ist fehlgeschlagen."),
            }
        if watchdog_state == "repairing":
            return {
                "state": "repairing",
                "severity": "info",
                "label": "Reparatur laeuft",
                "message": str(((watchdog or {}).get("status") or {}).get("message") or "Der Watchdog repariert fehlende oder veraltete Downloads."),
            }
        if missing:
            return {
                "state": "missing",
                "severity": "warn",
                "label": f"{len(missing)} Datei(en) fehlen",
                "message": "Artefakte fehlen. Starte den Build oder warte auf die automatische Reparatur.",
            }
        if ready and (publish_gate or {}).get("public_ready"):
            return {
                "state": "ready",
                "severity": "info",
                "label": "Bereit",
                "message": "Alle benoetigten Downloads und Installationsdateien sind vorhanden.",
            }
        if ready:
            return {
                "state": "ready",
                "severity": "info",
                "label": "Downloads vorhanden",
                "message": "Die lokalen Artefakte sind vorhanden. Public-Gate-Details stehen unten.",
            }
        return {
            "state": "unknown",
            "severity": "subtle",
            "label": "Wartet",
            "message": "Der Server prueft den Artefaktstatus.",
        }

    def _artifact_build_activity(self, *, refresh_status: dict[str, Any], running_refresh: bool) -> dict[str, Any]:
        started_at = str(refresh_status.get("started_at") or "").strip()
        elapsed_seconds = None
        if started_at:
            try:
                from datetime import datetime, timezone

                started = datetime.fromisoformat(started_at)
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                elapsed_seconds = max(0, int((datetime.now(timezone.utc) - started).total_seconds()))
            except ValueError:
                elapsed_seconds = None

        if not running_refresh:
            return {
                "running": False,
                "elapsed_seconds": elapsed_seconds,
                "label": "",
                "detail": "",
                "hint": "",
                "active_processes": [],
            }

        process_rows: list[dict[str, Any]] = []
        try:
            result = subprocess.run(
                ["ps", "-eo", "pid=,ppid=,etimes=,pcpu=,pmem=,args="],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            result = None

        interesting = (
            "repo-auto-update.sh",
            "refresh-host-artifacts.sh",
            "prepare-host-downloads.sh",
            "package.sh",
            "build-thin-client-installer.sh",
            "build-server-installer.sh",
            "build-server-installimage.sh",
            "/usr/lib/live/build/",
            "lb build",
            "apt-get",
            "dpkg",
            "update-initramfs",
            "mkinitramfs",
            "mksquashfs",
            "xorriso",
            "grub-mkrescue",
            "npm run dist",
        )
        if result and result.returncode == 0:
            for line in (result.stdout or "").splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                parts = stripped.split(None, 5)
                if len(parts) < 6:
                    continue
                pid, ppid, etimes, pcpu, pmem, command = parts
                if not any(token in command for token in interesting):
                    continue
                process_rows.append({
                    "pid": pid,
                    "ppid": ppid,
                    "elapsed_seconds": int(etimes) if str(etimes).isdigit() else None,
                    "cpu_percent": pcpu,
                    "mem_percent": pmem,
                    "command": command[:220],
                })

        command_blob = "\n".join(str(row.get("command") or "") for row in process_rows).lower()
        label = "Build laeuft"
        detail = "Der Server baut oder prueft Download-Artefakte. Das kann je nach Host mehrere Minuten dauern."
        hint = "Bitte warten: die Seite aktualisiert diesen Status automatisch."
        progress = refresh_status.get("progress")

        def progress_floor(value: int) -> int:
            try:
                current = int(progress or 0)
            except (TypeError, ValueError):
                current = 0
            return max(current, value)

        if "mksquashfs" in command_blob:
            label = "Root-Dateisystem wird komprimiert"
            detail = "Das Live-System wird gerade als SquashFS gepackt. Dieser CPU-/IO-intensive Schritt wirkt oft lange unveraendert, arbeitet aber aktiv."
            hint = "Typisch mehrere Minuten; bei grossen Images auch laenger."
            progress = progress_floor(68)
        elif "xorriso" in command_blob or "grub-mkrescue" in command_blob:
            label = "ISO wird geschrieben"
            detail = "Boot-Dateien, GRUB und Live-Dateisystem werden zu einer startfaehigen ISO zusammengebaut."
            hint = "Kurz vor Abschluss des Thin-Client-Images."
            progress = progress_floor(76)
        elif "mkinitramfs" in command_blob or "update-initramfs" in command_blob:
            label = "Boot-Image wird vorbereitet"
            detail = "Kernel- und Initramfs-Dateien fuer das Live-System werden erzeugt."
            hint = "Dieser Schritt kann auf langsamer Storage mehrere Minuten laufen."
            progress = progress_floor(58)
        elif "chroot_hooks" in command_blob:
            label = "Live-System wird konfiguriert"
            detail = "Beagle-spezifische Hooks konfigurieren Dienste, Bootmenue, Runtime und Installer im Live-System."
            hint = "Nach den Hooks folgt das Packen des Root-Dateisystems."
            progress = progress_floor(54)
        elif "chroot_install-packages" in command_blob or "apt-get" in command_blob or "dpkg" in command_blob:
            label = "Pakete werden in das Live-System installiert"
            detail = "Debian-Pakete, Treiber, Firmware, BeagleStream-/Beagle Stream Client-Abhaengigkeiten und Installer-Tools werden in das chroot installiert."
            hint = "Download und Paketkonfiguration sind der laengste Teil des Build-Prozesses."
            progress = progress_floor(42)
        elif "binary_rootfs" in command_blob or "/usr/lib/live/build/binary" in command_blob:
            label = "Bootfaehiges Image wird zusammengesetzt"
            detail = "Live-build erzeugt die finalen Binary-Artefakte aus dem vorbereiteten Root-Dateisystem."
            hint = "Die Artefakte werden danach versioniert und veroeffentlicht."
            progress = progress_floor(64)
        elif "build-thin-client-installer.sh" in command_blob or "/usr/lib/live/build/" in command_blob:
            label = "Thin-Client-Live-Image wird gebaut"
            detail = "Der Server baut das Beagle OS Thin-Client-Image inklusive Bootloader, Runtime und Installer."
            hint = "Je nach Cache-Zustand typischerweise 10 bis 30 Minuten."
            progress = progress_floor(35)
        elif "build-server-installimage.sh" in command_blob:
            label = "Server-Installimage wird gebaut"
            detail = "Das Bare-Metal-Server-Installimage wird vorbereitet und paketiert."
            hint = "Dieser Schritt erzeugt grosse Archive."
            progress = progress_floor(84)
        elif "build-server-installer.sh" in command_blob:
            label = "Server-Installer-ISO wird gebaut"
            detail = "Die Beagle Server-Installer-ISO wird erzeugt."
            hint = "Nach diesem Schritt folgen Checksummen und Statusdateien."
            progress = progress_floor(80)
        elif "package.sh" in command_blob:
            label = "Release-Paketierung laeuft"
            detail = "Downloads, Checksummen und versionierte Artefakte werden zusammengefuehrt."
            hint = "Dieser Schritt startet bei Bedarf weitere Unter-Builds."
            progress = progress_floor(28)

        return {
            "running": True,
            "label": label,
            "detail": detail,
            "hint": hint,
            "progress": progress,
            "elapsed_seconds": elapsed_seconds,
            "active_processes": process_rows[:12],
        }

    def start_artifact_refresh(self) -> dict[str, Any]:
        self._write_refresh_status({
            "status": "queued",
            "step": "systemd",
            "progress": 1,
            "message": "Refresh-Service wird gestartet ...",
            "last_result": "queued",
        })
        r = _run_systemctl_privileged(["--no-block", "start", "beagle-artifacts-refresh.service"], timeout=30)
        if r.returncode != 0:
            self._write_refresh_status({
                "status": "failed",
                "step": "systemd",
                "progress": 0,
                "message": "Refresh-Service konnte nicht gestartet werden.",
                "last_result": "failed",
                "error_excerpt": (r.stderr or r.stdout or "").strip()[:400],
            })
            return {"ok": False, "error": f"artifact refresh start failed: {r.stderr.strip()[:300]}"}
        return {"ok": True, "artifacts": self.get_artifacts()}

    def stop_artifact_refresh(self) -> dict[str, Any]:
        self._write_refresh_status({
            "status": "stopping",
            "step": "systemd-stop",
            "progress": 0,
            "message": "Artifact-Build wird gestoppt ...",
            "last_result": "stopping",
        })
        try:
            stop_result = _run_systemctl_privileged(["stop", "beagle-artifacts-refresh.service"], timeout=60)
            reset_result = _run_systemctl_privileged(["reset-failed", "beagle-artifacts-refresh.service"], timeout=30)
        except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
            self._write_refresh_status({
                "status": "failed",
                "step": "systemd-stop",
                "progress": 0,
                "message": "Artifact-Build konnte nicht gestoppt werden.",
                "last_result": "stop-failed",
                "error_excerpt": str(exc)[:400],
            })
            return {"ok": False, "error": f"artifact refresh stop failed: {str(exc)[:300]}"}
        if stop_result.returncode != 0:
            excerpt = (stop_result.stderr or stop_result.stdout or "").strip()[:400]
            self._write_refresh_status({
                "status": "failed",
                "step": "systemd-stop",
                "progress": 0,
                "message": "Artifact-Build konnte nicht gestoppt werden.",
                "last_result": "stop-failed",
                "error_excerpt": excerpt,
            })
            return {"ok": False, "error": f"artifact refresh stop failed: {excerpt[:300]}"}
        self._write_refresh_status({
            "status": "stopped",
            "step": "stopped",
            "progress": 0,
            "message": "Artifact-Build wurde gestoppt.",
            "last_result": "stopped" if reset_result.returncode == 0 else "stopped-reset-failed",
        })
        return {"ok": True, "artifacts": self.get_artifacts()}

    def restart_artifact_refresh(self) -> dict[str, Any]:
        stopped = self.stop_artifact_refresh()
        if not stopped.get("ok"):
            return stopped
        return self.start_artifact_refresh()

    def get_artifact_watchdog(self, *, status_json: dict[str, Any] | None = None, refresh_status: dict[str, Any] | None = None) -> dict[str, Any]:
        settings = self._load_settings()
        config = {
            "enabled": bool(settings.get("artifact_watchdog_enabled", _DEFAULT_ARTIFACT_WATCHDOG_ENABLED)),
            "max_age_hours": int(settings.get("artifact_watchdog_max_age_hours", _DEFAULT_ARTIFACT_WATCHDOG_MAX_AGE_HOURS) or _DEFAULT_ARTIFACT_WATCHDOG_MAX_AGE_HOURS),
            "auto_repair": bool(settings.get("artifact_watchdog_auto_repair", _DEFAULT_ARTIFACT_WATCHDOG_AUTO_REPAIR)),
        }
        status: dict[str, Any] = {}
        try:
            if _ARTIFACT_WATCHDOG_STATUS_FILE.is_file():
                loaded = json.loads(_ARTIFACT_WATCHDOG_STATUS_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    status.update(loaded)
        except (OSError, json.JSONDecodeError):
            status = {"error": "unreadable"}
        status.setdefault("state", "disabled" if not config["enabled"] else "unknown")
        status.setdefault("checked_at", "")
        status.setdefault("artifact_age_seconds", None)
        status.setdefault("reaction", "none")
        status.setdefault("findings", [])
        status.setdefault("message", "Watchdog noch nicht gelaufen." if config["enabled"] else "Watchdog ist deaktiviert.")
        return {
            "config": config,
            "status": status,
            "start_capable": _can_start_systemd_unit("beagle-artifacts-watchdog.service", rule_file=_ARTIFACT_WATCHDOG_RULE_FILE),
        }

    def update_artifact_watchdog(self, payload: dict[str, Any]) -> dict[str, Any]:
        settings = self._load_settings()
        errors: list[str] = []
        requested_enabled: bool | None = None
        previous_enabled = bool(settings.get("artifact_watchdog_enabled", _DEFAULT_ARTIFACT_WATCHDOG_ENABLED))

        enabled = payload.get("enabled")
        if enabled is not None:
            requested_enabled = bool(enabled)
            settings["artifact_watchdog_enabled"] = requested_enabled

        max_age_hours = payload.get("max_age_hours")
        if max_age_hours is not None:
            try:
                value = int(max_age_hours)
            except (TypeError, ValueError):
                value = 0
            if value < 1 or value > 168:
                errors.append("max_age_hours must be between 1 and 168")
            else:
                settings["artifact_watchdog_max_age_hours"] = value

        auto_repair = payload.get("auto_repair")
        if auto_repair is not None:
            settings["artifact_watchdog_auto_repair"] = bool(auto_repair)

        if errors:
            return {"ok": False, "errors": errors}

        self._save_settings(settings)
        if requested_enabled is not None and requested_enabled != previous_enabled:
            timer_result = self._set_artifact_watchdog_timer(requested_enabled)
            if timer_result.returncode != 0:
                return {
                    "ok": False,
                    "errors": [f"artifact-watchdog timer update failed: {(timer_result.stderr or timer_result.stdout).strip()[:240]}"],
                    "watchdog": self.get_artifact_watchdog(),
                }
        return {"ok": True, "watchdog": self.get_artifact_watchdog()}

    def _set_artifact_watchdog_timer(self, enabled: bool) -> subprocess.CompletedProcess[str]:
        if enabled:
            return _run_systemctl_privileged(["enable", "--now", "beagle-artifacts-watchdog.timer"], timeout=30)
        stop_service = _run_systemctl_privileged(["stop", "beagle-artifacts-watchdog.service"], timeout=30)
        timer = _run_systemctl_privileged(["disable", "--now", "beagle-artifacts-watchdog.timer"], timeout=30)
        _run_systemctl_privileged(["reset-failed", "beagle-artifacts-watchdog.service"], timeout=30)
        if timer.returncode != 0:
            return timer
        return stop_service if stop_service.returncode != 0 else timer

    def run_artifact_watchdog(self) -> dict[str, Any]:
        r = _run_systemctl_privileged(["--no-block", "start", "beagle-artifacts-watchdog.service"], timeout=30)
        if r.returncode != 0:
            return {"ok": False, "error": f"artifact watchdog start failed: {r.stderr.strip()[:300]}"}
        return {"ok": True, "watchdog": self.get_artifact_watchdog()}

    def enable_auto_maintenance(self) -> dict[str, Any]:
        """Enable and bootstrap full update/build maintenance automation.

        This server-side orchestration avoids fragile client-side multi-request
        chains and ensures the same behavior for API clients and UI buttons.
        """
        settings = self._load_settings()
        repo_url = str(settings.get("repo_auto_update_repo_url") or _DEFAULT_REPO_AUTO_UPDATE_URL).strip() or _DEFAULT_REPO_AUTO_UPDATE_URL
        if not repo_url.startswith("https://github.com/") or not repo_url.endswith(".git"):
            repo_url = _DEFAULT_REPO_AUTO_UPDATE_URL

        branch = str(settings.get("repo_auto_update_branch") or _DEFAULT_REPO_AUTO_UPDATE_BRANCH).strip() or _DEFAULT_REPO_AUTO_UPDATE_BRANCH
        if not re.fullmatch(r"[A-Za-z0-9._/-]{1,120}", branch):
            branch = _DEFAULT_REPO_AUTO_UPDATE_BRANCH
        channel = _normalize_update_channel(settings.get("repo_auto_update_channel"), fallback=_DEFAULT_REPO_AUTO_UPDATE_CHANNEL)

        try:
            interval = int(settings.get("repo_auto_update_interval_minutes", _DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES) or _DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES)
        except (TypeError, ValueError):
            interval = _DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES
        if interval < 1 or interval > 1440:
            interval = _DEFAULT_REPO_AUTO_UPDATE_INTERVAL_MINUTES

        repo_cfg = self.update_repo_auto_update(
            {
                "enabled": True,
                "repo_url": repo_url,
                "branch": branch,
                "channel": channel,
                "interval_minutes": interval,
            }
        )
        if not repo_cfg.get("ok"):
            errors = repo_cfg.get("errors") or [repo_cfg.get("error") or "repo automation update failed"]
            return {"ok": False, "error": "repo automation setup failed", "errors": errors}

        watchdog_cfg = self.update_artifact_watchdog(
            {
                "enabled": True,
                "auto_repair": True,
                "max_age_hours": 6,
            }
        )
        if not watchdog_cfg.get("ok"):
            errors = watchdog_cfg.get("errors") or [watchdog_cfg.get("error") or "watchdog setup failed"]
            return {"ok": False, "error": "artifact watchdog setup failed", "errors": errors}

        # Kick both automations once immediately to verify runtime paths.
        repo_run = self.run_repo_auto_update()
        system_updates_run = self.apply_updates()
        watchdog_run = self.run_artifact_watchdog()

        return {
            "ok": bool(repo_run.get("ok") and system_updates_run.get("ok") and watchdog_run.get("ok")),
            "maintenance": {
                "auto_enabled": True,
                "repo_auto_update": self.get_repo_auto_update(),
                "system_updates": self.get_system_updates_status(),
                "artifact_watchdog": self.get_artifact_watchdog(),
                "trigger": {
                    "repo_check": repo_run,
                    "system_updates": system_updates_run,
                    "watchdog_check": watchdog_run,
                },
            },
        }

    def run_maintenance_now(self) -> dict[str, Any]:
        """Trigger a full maintenance cycle (repo check + watchdog + artifact refresh)."""
        repo_run = self.run_repo_auto_update()
        system_updates_run = self.apply_updates()
        watchdog_run = self.run_artifact_watchdog()
        refresh_run = self.start_artifact_refresh()

        return {
            "ok": bool(repo_run.get("ok") and system_updates_run.get("ok") and watchdog_run.get("ok") and refresh_run.get("ok")),
            "maintenance": {
                "repo_check": repo_run,
                "system_updates": system_updates_run,
                "watchdog_check": watchdog_run,
                "artifact_refresh": refresh_run,
                "repo_auto_update": self.get_repo_auto_update(),
                "system_updates_status": self.get_system_updates_status(),
                "artifact_watchdog": self.get_artifact_watchdog(),
            },
        }

    def _artifact_preflight(self, *, dist_dir: Path, running_refresh: bool) -> dict[str, Any]:
        free_bytes = 0
        total_bytes = 0
        try:
            usage = shutil.disk_usage(dist_dir if dist_dir.exists() else self._install_dir)
            free_bytes = int(usage.free)
            total_bytes = int(usage.total)
        except OSError:
            pass

        required_tools = [
            "zip",
            "tar",
            "sha256sum",
            "python3",
            "node",
            "npm",
            "systemctl",
        ]
        optional_build_tools = [
            "lb",
            "xorriso",
            "mksquashfs",
            "grub-mkstandalone",
        ]
        missing_required = [tool for tool in required_tools if _which(tool) is None]
        missing_optional = [tool for tool in optional_build_tools if _which(tool) is None]
        service_present = bool(_run_cmd(["systemctl", "show", "-p", "FragmentPath", "beagle-artifacts-refresh.service"]))
        return {
            "free_bytes": free_bytes,
            "total_bytes": total_bytes,
            "running_refresh": running_refresh,
            "service_unit_present": service_present,
            "systemd_start_capable": _can_start_artifact_refresh_service(),
            "missing_required_tools": missing_required,
            "missing_optional_build_tools": missing_optional,
            "ok": not running_refresh and service_present and not missing_required and _can_start_artifact_refresh_service(),
        }

    def _artifact_publish_gate(self, *, dist_dir: Path, version: str) -> dict[str, Any]:
        version = str(version or "").strip()
        versioned = []
        if version:
            versioned = [
                f"pve-thin-client-usb-installer-v{version}.sh",
                f"pve-thin-client-usb-installer-v{version}.ps1",
                f"pve-thin-client-live-usb-v{version}.sh",
                f"pve-thin-client-live-usb-v{version}.ps1",
            ]
        missing_latest = [name for name in _PUBLIC_THIN_CLIENT_LATEST_ARTIFACTS if not (dist_dir / name).is_file()]
        missing_versioned = [name for name in versioned if not (dist_dir / name).is_file()]
        return {
            "public_ready": not missing_latest and not missing_versioned,
            "missing_latest": missing_latest,
            "missing_versioned": missing_versioned,
            "latest_expected": list(_PUBLIC_THIN_CLIENT_LATEST_ARTIFACTS),
            "versioned_expected": versioned,
        }

    def _write_refresh_status(self, payload: dict[str, Any]) -> None:
        path = Path("/var/lib/beagle/refresh.status.json")
        store = JsonStateStore(path, default_factory=dict)
        existing: dict[str, Any] = {}
        try:
            loaded = store.load()
            if isinstance(loaded, dict):
                existing.update(loaded)
        except OSError:
            existing = {}

        merged = dict(existing)
        merged.update(payload)
        try:
            store.save(merged)
        except OSError:
            return

    def apply_updates(self) -> dict[str, Any]:
        r = _run_systemctl_privileged(["--no-block", "start", _SYSTEM_UPDATES_SERVICE_NAME], timeout=30)
        if r.returncode != 0:
            return {"ok": False, "error": f"system update start failed: {(r.stderr or r.stdout).strip()[:300]}"}
        return {
            "ok": True,
            "message": "Systemupdates wurden im Hintergrund gestartet.",
            "system_updates": self.get_system_updates_status(),
        }

    # ------------------------------------------------------------------
    # Backup
    # ------------------------------------------------------------------

    def get_backup(self) -> dict[str, Any]:
        settings = self._load_settings()
        return {
            "enabled": settings.get("backup_enabled", False),
            "schedule": settings.get("backup_schedule", "daily"),
            "retention_days": settings.get("backup_retention_days", 7),
            "target_path": settings.get("backup_target_path", "/var/backups/beagle"),
            "last_backup": settings.get("backup_last_run", ""),
        }

    def update_backup(self, payload: dict[str, Any]) -> dict[str, Any]:
        settings = self._load_settings()
        errors: list[str] = []

        if "enabled" in payload:
            settings["backup_enabled"] = bool(payload["enabled"])

        if "schedule" in payload:
            sched = str(payload["schedule"]).strip()
            if sched not in {"hourly", "daily", "weekly"}:
                errors.append("schedule must be hourly, daily, or weekly")
            else:
                settings["backup_schedule"] = sched

        if "retention_days" in payload:
            ret = int(payload["retention_days"])
            if ret < 1 or ret > 365:
                errors.append("retention_days must be 1-365")
            else:
                settings["backup_retention_days"] = ret

        if "target_path" in payload:
            tp = str(payload["target_path"]).strip()
            if not tp.startswith("/"):
                errors.append("target_path must be absolute")
            elif ".." in tp:
                errors.append("target_path must not contain ..")
            elif len(tp) > 256:
                errors.append("target_path too long")
            else:
                settings["backup_target_path"] = tp

        if errors:
            return {"ok": False, "errors": errors}

        self._save_settings(settings)
        return {"ok": True, "backup": self.get_backup()}

    def run_backup_now(self) -> dict[str, Any]:
        settings = self._load_settings()
        target = settings.get("backup_target_path", "/var/backups/beagle")
        if ".." in target:
            return {"ok": False, "error": "invalid backup path"}

        Path(target).mkdir(parents=True, exist_ok=True)
        ts = self._utcnow().replace(":", "-").replace(" ", "_") if self._utcnow else "manual"

        # Backup beagle config
        archive = f"{target}/beagle-backup-{ts}.tar.gz"
        r = subprocess.run(
            ["tar", "czf", archive, "/etc/beagle"],
            capture_output=True, text=True, timeout=120,
        )
        if r.returncode != 0:
            return {"ok": False, "error": f"backup failed: {r.stderr.strip()[:200]}"}

        settings["backup_last_run"] = self._utcnow() if self._utcnow else ts
        self._save_settings(settings)

        return {"ok": True, "archive": archive}

    # ------------------------------------------------------------------
    # Webhooks
    # ------------------------------------------------------------------

    def get_webhooks(self) -> dict[str, Any]:
        return {"webhooks": self._webhook_service.list_webhooks()}

    def update_webhooks(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._webhook_service.replace_webhooks(payload.get("webhooks"))

    def send_webhook_test(self, payload: dict[str, Any]) -> dict[str, Any]:
        webhook_id = str(payload.get("id") or "").strip()
        return self._webhook_service.send_test_event(webhook_id)

    # ------------------------------------------------------------------
    # HTTP surface routing
    # ------------------------------------------------------------------

    def route_get(self, path: str) -> dict[str, Any] | None:
        if path == "/api/v1/settings/general":
            return _ok(self.get_general())
        if path == "/api/v1/settings/security":
            return _ok(self.get_security())
        if path == "/api/v1/settings/security/tls":
            return _ok(self.get_tls_status())
        if path == "/api/v1/settings/firewall":
            return _ok(self.get_firewall())
        if path == "/api/v1/settings/network":
            return _ok(self.get_network())
        if path == "/api/v1/settings/services":
            return _ok(self.get_services())
        if path == "/api/v1/settings/updates":
            return _ok(self.get_updates())
        if path == "/api/v1/settings/updates/stream":
            return {"kind": "sse", "status": HTTPStatus.OK, "generator": self.stream_update_events()}
        if path == "/api/v1/settings/artifacts":
            return _ok(self.get_artifacts())
        if path == "/api/v1/settings/backup":
            return _ok(self.get_backup())
        if path == "/api/v1/settings/webhooks":
            return _ok(self.get_webhooks())
        return None

    def route_put(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if path == "/api/v1/settings/general":
            result = self.update_general(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/security":
            result = self.update_security(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/firewall":
            result = self.update_firewall(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/network/dns":
            result = self.update_network_dns(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/artifacts/watchdog":
            result = self.update_artifact_watchdog(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/updates/repo-auto":
            result = self.update_repo_auto_update(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/backup":
            result = self.update_backup(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/webhooks":
            result = self.update_webhooks(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        return None

    def route_post(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if path == "/api/v1/settings/firewall":
            result = self.update_firewall(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/security/tls/letsencrypt":
            domain = str(payload.get("domain", "")).strip()
            email = str(payload.get("email", "")).strip()
            result = self.request_letsencrypt(domain, email)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/updates/apply":
            result = self.apply_updates()
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/updates/repo-auto/check":
            result = self.run_repo_auto_update()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/artifacts/refresh":
            result = self.start_artifact_refresh()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/artifacts/stop":
            result = self.stop_artifact_refresh()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/artifacts/restart":
            result = self.restart_artifact_refresh()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/artifacts/watchdog/check":
            result = self.run_artifact_watchdog()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/maintenance/auto-enable":
            result = self.enable_auto_maintenance()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/maintenance/run":
            result = self.run_maintenance_now()
            status = HTTPStatus.ACCEPTED if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/backup/run":
            result = self.run_backup_now()
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            return {"kind": "json", "status": status, "payload": result}
        if path == "/api/v1/settings/webhooks/test":
            result = self.send_webhook_test(payload)
            status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            return {"kind": "json", "status": status, "payload": result}
        if path.startswith("/api/v1/settings/services/") and path.endswith("/restart"):
            # /api/v1/settings/services/{name}/restart
            segment = path[len("/api/v1/settings/services/"):-len("/restart")]
            if segment and _SAFE_SERVICE_NAME.match(segment):
                result = self.restart_service(segment)
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                return {"kind": "json", "status": status, "payload": result}
        return None


# ------------------------------------------------------------------
# Module-level helpers
# ------------------------------------------------------------------


def _ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "json", "status": HTTPStatus.OK, "payload": {"ok": True, **data}}


def _run_cmd(
    cmd: list[str],
    *,
    check: bool = False,
    fallback: str | None = None,
    timeout: int = 30,
    cwd: Path | None = None,
) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(cwd) if cwd else None)
        if check and r.returncode != 0:
            return None if fallback is None else fallback
        return r.stdout.strip() if r.stdout else (fallback or "")
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return fallback


def _which(name: str) -> str | None:
    try:
        r = subprocess.run(["which", name], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, OSError):
        return None


def _systemctl_path() -> str:
    for path in ("/bin/systemctl", "/usr/bin/systemctl"):
        if Path(path).exists():
            return path
    return "systemctl"


def _run_systemctl_privileged(args: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    command = [_systemctl_path(), *args]
    direct = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if direct.returncode == 0 or os.geteuid() == 0:
        return direct
    if _which("sudo"):
        return subprocess.run(["sudo", "-n", *command], capture_output=True, text=True, timeout=timeout)
    return direct


def _can_start_artifact_refresh_service() -> bool:
    return _can_start_systemd_unit("beagle-artifacts-refresh.service", rule_file=Path("/etc/polkit-1/rules.d/49-beagle-artifacts-refresh.rules"))


def _can_start_systemd_unit(unit_name: str, *, rule_file: Path | None = None) -> bool:
    if os.geteuid() == 0:
        return True
    try:
        if rule_file and rule_file.is_file():
            return True
    except OSError:
        pass
    if not _which("sudo"):
        return False
    try:
        result = subprocess.run(
            ["sudo", "-n", "systemctl", "show", "-p", "Id", unit_name],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


def _domain_has_ipv6_records(domain: str) -> bool:
    try:
        return bool(socket.getaddrinfo(domain, None, socket.AF_INET6, socket.SOCK_STREAM))
    except socket.gaierror:
        return False


def _host_has_global_ipv6() -> bool:
    try:
        result = subprocess.run(
            ["ip", "-6", "-o", "addr", "show", "scope", "global"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0:
        return False
    return bool((result.stdout or "").strip())


def _certbot_has_plugin(certbot: str, plugin_name: str) -> bool:
    try:
        result = subprocess.run(
            [certbot, "plugins"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False

    if result.returncode != 0:
        return False
    output = "\n".join([result.stdout or "", result.stderr or ""]).lower()
    return plugin_name.strip().lower() in output


def _run_certbot_command(cmd: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    # Run certbot directly. Wrapping in systemd-run --service-type=exec requires
    # interactive D-Bus/PolicyKit authentication which is unavailable from a
    # background service, causing "Interactive authentication required" errors.
    # certbot is designed to run standalone as root and needs no transient unit wrapper.
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        preexec_fn=lambda: os.umask(0o002),
    )


def _replace_file_bytes(path: Path, data: bytes, *, mode: int) -> None:
    tmp_path = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        tmp_path.write_bytes(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except OSError:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _switch_nginx_tls_to_letsencrypt(domain: str) -> tuple[bool, str]:
    live_candidates = [
        Path(f"/etc/letsencrypt/live/{domain}"),
        _CERTBOT_CONFIG_DIR / "live" / domain,
    ]
    live_dir: Path | None = None
    for candidate in live_candidates:
        try:
            if (candidate / "fullchain.pem").exists() and (candidate / "privkey.pem").exists():
                live_dir = candidate
                break
        except OSError:
            continue

    if live_dir is None:
        return False, "missing issued certificate files"

    source_cert = live_dir / "fullchain.pem"
    source_key = live_dir / "privkey.pem"
    target_dir = _BEAGLE_TLS_DIR
    target_cert = _BEAGLE_TLS_CERT_PATH
    target_key = _BEAGLE_TLS_KEY_PATH

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        _replace_file_bytes(target_cert, source_cert.read_bytes(), mode=0o644)
        _replace_file_bytes(target_key, source_key.read_bytes(), mode=0o600)
    except OSError as exc:
        return False, f"failed updating Beagle TLS files: {exc}"

    nginx_pid: int | None = None
    for pid_path in _NGINX_PID_CANDIDATES:
        try:
            if pid_path.exists():
                nginx_pid = int((pid_path.read_text(encoding="utf-8") or "").strip())
                break
        except (OSError, ValueError):
            continue
    if nginx_pid is None:
        return False, "nginx pid file not found"

    try:
        os.kill(nginx_pid, signal.SIGHUP)
    except OSError as exc:
        return False, f"nginx reload failed: {exc}"

    return True, "ok"
