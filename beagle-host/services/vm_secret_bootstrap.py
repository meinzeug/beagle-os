"""Credential/bootstrap helpers for per-VM secret records.

This service owns the higher-level `ensure_vm_secret` flow around the
already-extracted `VmSecretStoreService`. It fills missing secret fields,
creates SSH keypairs for the USB tunnel, keeps the managed
`authorized_keys` block in sync, and backfills the Beagle Stream Server pinned
pubkey through an injected resolver.
"""

from __future__ import annotations

import fcntl
import json
import os
import pwd
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable


TUNNEL_PORT_FIELDS = ("usb_tunnel_port", "usb_tunnel_audio_input_port", "usb_tunnel_camera_port")


def camera_port_for_usb_tunnel(vmid: int, usb_port: int) -> int:
    candidate = usb_port + 10000
    if 1024 <= candidate <= 65535:
        return candidate
    # Fallback into high, non-privileged range while keeping VM-scoped spread.
    return 53000 + (int(vmid) % 1000)


class VmSecretBootstrapService:
    def __init__(
        self,
        *,
        data_dir: Callable[[], Path],
        load_vm_secret: Callable[[str, int], dict[str, Any] | None],
        lookup_user: Callable[[str], Any] | None = None,
        keypair_factory: Callable[[str], tuple[str, str]] | None = None,
        public_server_name: str,
        public_stream_host: str,
        random_pin: Callable[[], str],
        random_secret: Callable[[int], str],
        resolve_beagle_stream_server_pinned_pubkey: Callable[[Any], str],
        safe_slug: Callable[..., str],
        save_vm_secret: Callable[[str, int, dict[str, Any]], dict[str, Any]],
        session_script_path: Path,
        store_endpoint_token: Callable[[str, dict[str, Any]], dict[str, Any]],
        token_urlsafe: Callable[[int], str],
        usb_tunnel_attach_host: str,
        usb_tunnel_auth_dir: Path | None,
        usb_tunnel_auth_root: Path | None,
        usb_tunnel_base_port: int,
        usb_tunnel_home: Path | None,
        usb_tunnel_hostkey_file: Path,
        usb_tunnel_user: str,
    ) -> None:
        self._data_dir = data_dir
        self._load_vm_secret = load_vm_secret
        self._lookup_user = lookup_user or pwd.getpwnam
        self._keypair_factory = keypair_factory
        self._public_server_name = str(public_server_name or "")
        self._public_stream_host = str(public_stream_host or "")
        self._random_pin = random_pin
        self._random_secret = random_secret
        self._resolve_beagle_stream_server_pinned_pubkey = resolve_beagle_stream_server_pinned_pubkey
        self._safe_slug = safe_slug
        self._save_vm_secret = save_vm_secret
        self._session_script_path = Path(session_script_path)
        self._store_endpoint_token = store_endpoint_token
        self._token_urlsafe = token_urlsafe
        self._usb_tunnel_attach_host = str(usb_tunnel_attach_host or "")
        self._usb_tunnel_auth_dir = Path(usb_tunnel_auth_dir) if usb_tunnel_auth_dir is not None else None
        self._usb_tunnel_auth_root = Path(usb_tunnel_auth_root) if usb_tunnel_auth_root is not None else None
        self._usb_tunnel_base_port = int(usb_tunnel_base_port)
        self._usb_tunnel_home = Path(usb_tunnel_home) if usb_tunnel_home is not None else None
        self._usb_tunnel_hostkey_file = Path(usb_tunnel_hostkey_file)
        self._usb_tunnel_user = str(usb_tunnel_user or "")

    def default_usb_tunnel_port(self, vmid: int) -> int:
        candidate = self._usb_tunnel_base_port + int(vmid)
        if 1024 <= candidate <= 65535:
            return candidate
        return 43000 + (int(vmid) % 20000)

    def default_usb_camera_stream_port(self, vmid: int, usb_tunnel_port: int | None = None) -> int:
        base_port = int(usb_tunnel_port or 0)
        if base_port <= 0:
            base_port = self.default_usb_tunnel_port(vmid)
        return camera_port_for_usb_tunnel(vmid, base_port)

    def default_usb_audio_input_port(self, vmid: int, usb_tunnel_port: int | None = None) -> int:
        base_port = int(usb_tunnel_port or 0)
        if base_port <= 0:
            base_port = self.default_usb_tunnel_port(vmid)
        candidate = base_port + 100
        if 1024 <= candidate <= 65535:
            return candidate
        return 54000 + (int(vmid) % 1000)

    def _port_quarantine(self):
        # An already authenticated SSH connection can reclaim its permitted
        # ports until it closes. A host reboot closes every such connection.
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return self._data_dir() / f"retired-tunnel-ports-{boot_id}.json"

    def retire_tunnel_ports(self, secret: dict[str, Any]) -> None:
        from core.persistence.json_state_store import JsonStateStore

        ports = {int(secret.get(key) or 0) for key in TUNNEL_PORT_FIELDS} - {0}
        if ports:
            def retire(records):
                records[:] = sorted(ports.union(records))
            JsonStateStore(self._port_quarantine(), default_factory=list).update(retire)

    def allocate_tunnel_ports(self, vmid: int) -> dict[str, int]:
        # The provisioning lifecycle lock covers allocation, seed and secret publication.
        occupied = set()
        quarantine = self._port_quarantine()
        if quarantine.exists():
            occupied.update(json.loads(quarantine.read_text()))
        for path in (self._data_dir() / "vm-secrets").glob("*.json"):
            record = json.loads(path.read_text())
            occupied.update(int(record.get(k) or 0) for k in TUNNEL_PORT_FIELDS)
        for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
            if table.exists():
                for row in table.read_text().splitlines()[1:]:
                    columns = row.split()
                    if columns[3] == "0A":
                        occupied.add(int(columns[1].split(":")[1], 16))
        ports = {}
        preferred = (self.default_usb_tunnel_port(vmid), self.default_usb_audio_input_port(vmid),
                     self.default_usb_camera_stream_port(vmid))
        fallback = (port for port in range(36000, 43000) if port not in occupied)
        for field, port in zip(TUNNEL_PORT_FIELDS, preferred):
            if port in occupied:
                port = next(fallback, 0)
            if not port:
                raise ValueError("no available peripheral tunnel port")
            ports[field] = port
            occupied.add(port)
        return ports

    def generate_ssh_keypair(self, comment: str) -> tuple[str, str]:
        if self._keypair_factory is not None:
            return self._keypair_factory(comment)
        with tempfile.TemporaryDirectory(prefix="beagle-usb-keygen-") as tmp_dir:
            key_path = Path(tmp_dir) / "id_ed25519"
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(key_path)],
                check=True,
                capture_output=True,
                text=True,
            )
            private_key = key_path.read_text(encoding="utf-8")
            public_key = key_path.with_suffix(".pub").read_text(encoding="utf-8").strip()
            return private_key, public_key

    def usb_tunnel_known_host_line(self) -> str:
        try:
            raw = self._usb_tunnel_hostkey_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        parts = raw.split()
        if len(parts) < 2:
            return ""
        hostnames = [self._public_server_name]
        if self._public_stream_host and self._public_stream_host not in hostnames:
            hostnames.append(self._public_stream_host)
        host_field = ",".join(item for item in hostnames if item)
        return f"{host_field} {parts[0]} {parts[1]}" if host_field else ""

    def usb_tunnel_user_info(self) -> Any:
        return self._lookup_user(self._usb_tunnel_user)

    def usb_tunnel_home(self) -> Path:
        if self._usb_tunnel_home is not None:
            return self._usb_tunnel_home
        return Path(self.usb_tunnel_user_info().pw_dir)

    def usb_tunnel_auth_root(self) -> Path:
        if self._usb_tunnel_auth_root is not None:
            return self._usb_tunnel_auth_root
        if self._usb_tunnel_auth_dir is not None:
            return self._usb_tunnel_auth_dir.parent
        return self._data_dir().parent / "usb-tunnel" / self._usb_tunnel_user

    def usb_tunnel_auth_dir(self) -> Path:
        if self._usb_tunnel_auth_dir is not None:
            return self._usb_tunnel_auth_dir
        return self.usb_tunnel_auth_root() / "authorized_keys.d"

    def usb_tunnel_authorized_keys_path(self) -> Path:
        return self.usb_tunnel_auth_root() / "authorized_keys"

    def usb_tunnel_authorized_key_line(self, vm: Any, secret: dict[str, Any]) -> str:
        public_key = str(secret.get("usb_tunnel_public_key", "")).strip()
        port = int(secret.get("usb_tunnel_port", 0) or 0)
        camera_port = int(secret.get("usb_tunnel_camera_port", 0) or 0)
        audio_input_port = int(secret.get("usb_tunnel_audio_input_port", 0) or 0)
        permitlisten: list[str] = []
        if port > 0:
            permitlisten.append(f'permitlisten="{self._usb_tunnel_attach_host}:{port}"')
        if audio_input_port > 0 and audio_input_port != port:
            permitlisten.append(f'permitlisten="{self._usb_tunnel_attach_host}:{audio_input_port}"')
        if camera_port > 0 and camera_port != port:
            permitlisten.append(f'permitlisten="{self._usb_tunnel_attach_host}:{camera_port}"')
        permitlisten_clause = ",".join(permitlisten)
        allowed_ports = " ".join(str(p) for p in (port, audio_input_port, camera_port) if 1024 <= p <= 65535)
        if not allowed_ports:
            raise ValueError("missing peripheral tunnel ports")
        base_options = (
            f'command="{self._session_script_path.as_posix()} {allowed_ports}",'
            "no-agent-forwarding,no-pty,no-user-rc,no-X11-forwarding"
        )
        if permitlisten_clause:
            base_options = f"{base_options},{permitlisten_clause}"
        return (
            f"{base_options} "
            f"{public_key}"
        )

    def sync_usb_tunnel_authorized_key(self, vm: Any, secret: dict[str, Any]) -> None:
        public_key = str(secret.get("usb_tunnel_public_key", "")).strip()
        port = int(secret.get("usb_tunnel_port", 0) or 0)
        if not public_key or port <= 0:
            return
        auth_root = self.usb_tunnel_auth_root()
        auth_root.mkdir(parents=True, exist_ok=True)
        auth_dir = self.usb_tunnel_auth_dir()
        auth_dir.mkdir(parents=True, exist_ok=True)
        key_line = self.usb_tunnel_authorized_key_line(vm, secret) + "\n"
        snippet_path = auth_dir / f"{self._safe_slug(vm.node, 'node')}-{int(vm.vmid)}.pub"
        with self._usb_authorization_lock():
            snippet_path.write_text(key_line, encoding="utf-8")
            os.chmod(snippet_path, 0o600)
            self._refresh_usb_authorized_keys()

    @contextmanager
    def _usb_authorization_lock(self):
        with (self.usb_tunnel_auth_dir() / ".sync.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def remove_usb_tunnel_authorized_key(self, node: str, vmid: int) -> None:
        snippet = self.usb_tunnel_auth_dir() / f"{self._safe_slug(node, 'node')}-{int(vmid)}.pub"
        if snippet.exists():
            with self._usb_authorization_lock():
                snippet.unlink(missing_ok=True)
                self._refresh_usb_authorized_keys()

    def _refresh_usb_authorized_keys(self) -> None:
        auth_dir = self.usb_tunnel_auth_dir()
        authorized_keys = self.usb_tunnel_authorized_keys_path()
        managed_lines: list[str] = []
        for item in sorted(auth_dir.glob("*.pub")):
            try:
                text = item.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if text:
                managed_lines.append(text)
        existing_text = ""
        if authorized_keys.exists():
            try:
                existing_text = authorized_keys.read_text(encoding="utf-8")
            except OSError:
                existing_text = ""
        begin_marker = "# BEGIN BEAGLE USB TUNNELS"
        end_marker = "# END BEAGLE USB TUNNELS"
        if begin_marker in existing_text and end_marker in existing_text:
            prefix, _, remainder = existing_text.partition(begin_marker)
            _, _, suffix = remainder.partition(end_marker)
            existing_text = prefix.rstrip("\n")
            suffix = suffix.lstrip("\n")
            if suffix:
                existing_text = (existing_text + "\n" + suffix).strip("\n")
        else:
            existing_text = existing_text.strip("\n")
        with authorized_keys.open("w", encoding="utf-8") as handle:
            if existing_text:
                handle.write(existing_text.rstrip("\n") + "\n")
            if managed_lines:
                handle.write(begin_marker + "\n")
                for line in managed_lines:
                    handle.write(line + "\n")
                handle.write(end_marker + "\n")
        # authorized_keys and auth_root are managed by the installer
        # (root:beagle-manager 0710 / beagle-manager 0600). Keep the primary
        # managed file writable by the API service user; SSH compatibility for
        # the tunnel account is provided by the mirrored ~/.ssh/authorized_keys.
        os.chmod(authorized_keys, 0o600)
        # Mirror the managed content into the tunnel user's ~/.ssh so that the
        # standard fallback path in the sshd AuthorizedKeysFile directive always
        # works.
        try:
            tunnel_pw = self._lookup_user(self._usb_tunnel_user)
            tunnel_uid = tunnel_pw.pw_uid
            tunnel_gid = tunnel_pw.pw_gid
            tunnel_home = Path(tunnel_pw.pw_dir)
            # Mirror path: ~/.ssh/authorized_keys owned by tunnel user.
            ssh_dir = tunnel_home / ".ssh"
            ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chown(ssh_dir, tunnel_uid, tunnel_gid)
            ssh_auth = ssh_dir / "authorized_keys"
            new_content = authorized_keys.read_text(encoding="utf-8")
            ssh_auth.write_text(new_content, encoding="utf-8")
            os.chown(ssh_auth, tunnel_uid, tunnel_gid)
            os.chmod(ssh_auth, 0o600)
        except (KeyError, OSError):
            pass

    def ensure_vm_beagle_stream_server_pinned_pubkey(
        self, vm: Any, secret: dict[str, Any], *, refresh: bool = False,
    ) -> dict[str, Any]:
        cached = str(secret.get("beagle_stream_server_pinned_pubkey", "") or "").strip()
        if cached and not refresh:
            return secret
        pin = str(self._resolve_beagle_stream_server_pinned_pubkey(vm) or "").strip()
        if not pin or pin == cached:
            return secret
        updated = dict(secret)
        updated["beagle_stream_server_pinned_pubkey"] = pin
        return self._save_vm_secret(vm.node, vm.vmid, updated)

    def ensure_vm_beagle_stream_server_token(self, vm: Any, secret: dict[str, Any]) -> dict[str, Any]:
        token = str(secret.get("beagle_stream_server_token", "") or "").strip()
        if not token:
            updated = dict(secret)
            token = self._token_urlsafe(32)
            updated["beagle_stream_server_token"] = token
            secret = self._save_vm_secret(vm.node, vm.vmid, updated)
        self._store_endpoint_token(
            token,
            {
                "endpoint_id": f"beagle-stream-server-vm{int(vm.vmid)}",
                "hostname": str(getattr(vm, "name", "") or f"vm-{int(vm.vmid)}").strip(),
                "vmid": int(vm.vmid),
                "node": str(vm.node or "").strip(),
                "role": "beagle-stream-server",
            },
        )
        return secret

    def ensure_vm_secret(self, vm: Any, *, refresh_stream_pin: bool = False) -> dict[str, Any]:
        existing = self._load_vm_secret(vm.node, vm.vmid)
        if existing:
            changed = False
            if not str(existing.get("beagle_stream_server_username", "")).strip():
                existing["beagle_stream_server_username"] = f"beagle-stream-server-vm{vm.vmid}"
                changed = True
            if not str(existing.get("beagle_stream_server_password", "")).strip():
                existing["beagle_stream_server_password"] = self._random_secret(26)
                changed = True
            if "beagle_stream_server_pin" in existing:
                existing.pop("beagle_stream_server_pin", None)
                changed = True
            if int(existing.get("beagle_stream_server_token_generation", 0) or 0) <= 0:
                existing["beagle_stream_server_token_generation"] = 1
                changed = True
            if not str(existing.get("thinclient_password", "")).strip():
                existing["thinclient_password"] = self._random_secret(22)
                changed = True
            if not str(existing.get("usb_tunnel_public_key", "")).strip() or not str(existing.get("usb_tunnel_private_key", "")).strip():
                private_key, public_key = self.generate_ssh_keypair(f"beagle-vm{vm.vmid}-usb")
                existing["usb_tunnel_private_key"] = private_key
                existing["usb_tunnel_public_key"] = public_key
                changed = True
            if int(existing.get("usb_tunnel_port", 0) or 0) <= 0:
                existing["usb_tunnel_port"] = self.default_usb_tunnel_port(vm.vmid)
                changed = True
            if int(existing.get("usb_tunnel_camera_port", 0) or 0) <= 0:
                existing["usb_tunnel_camera_port"] = self.default_usb_camera_stream_port(
                    vm.vmid,
                    int(existing.get("usb_tunnel_port", 0) or 0),
                )
                changed = True
            if int(existing.get("usb_tunnel_audio_input_port", 0) or 0) <= 0:
                existing["usb_tunnel_audio_input_port"] = self.default_usb_audio_input_port(
                    vm.vmid,
                    int(existing.get("usb_tunnel_port", 0) or 0),
                )
                changed = True
            secret = self._save_vm_secret(vm.node, vm.vmid, existing) if changed else existing
            secret = self.ensure_vm_beagle_stream_server_pinned_pubkey(vm, secret, refresh=refresh_stream_pin)
            secret = self.ensure_vm_beagle_stream_server_token(vm, secret)
            self.sync_usb_tunnel_authorized_key(vm, secret)
            return secret

        private_key, public_key = self.generate_ssh_keypair(f"beagle-vm{vm.vmid}-usb")
        secret = self._save_vm_secret(
            vm.node,
            vm.vmid,
            {
                "beagle_stream_server_username": f"beagle-stream-server-vm{vm.vmid}",
                "beagle_stream_server_password": self._random_secret(26),
                "beagle_stream_server_token": self._token_urlsafe(32),
                "beagle_stream_server_token_generation": 1,
                "thinclient_password": self._random_secret(22),
                "beagle_stream_server_pinned_pubkey": "",
                "usb_tunnel_port": self.default_usb_tunnel_port(vm.vmid),
                "usb_tunnel_camera_port": self.default_usb_camera_stream_port(vm.vmid),
                "usb_tunnel_audio_input_port": self.default_usb_audio_input_port(vm.vmid),
                "usb_tunnel_private_key": private_key,
                "usb_tunnel_public_key": public_key,
            },
        )
        secret = self.ensure_vm_beagle_stream_server_pinned_pubkey(vm, secret, refresh=refresh_stream_pin)
        secret = self.ensure_vm_beagle_stream_server_token(vm, secret)
        self.sync_usb_tunnel_authorized_key(vm, secret)
        return secret
