from __future__ import annotations

import base64
import fcntl
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from core.persistence.json_state_store import JsonStateStore
from core.repository.vm_repository import VmRepository
from core.virtualization.errors import VmLocationConflict


def _local_vm_operation(method):
    vmid_parameter = list(inspect.signature(method).parameters)[1]

    @wraps(method)
    def locked(provider, *args, **kwargs):
        vmid = args[0] if args else kwargs[vmid_parameter]
        # Migrations take this lock exclusively before collecting configuration
        # and retain it until ownership has been persisted.
        with provider.registration_lock(vmid, outgoing=True, shared=True):
            return method(provider, *args, **kwargs)

    return locked


_SHARED_DISK_FILESYSTEMS = {"nfs", "nfs4", "cifs", "ceph", "fuse.ceph", "fuse.glusterfs", "ocfs2", "gfs2"}


class BeagleHostProvider:
    def __init__(
        self,
        *,
        run_json: Callable[..., Any] | None = None,
        run_text: Callable[..., str] | None = None,
        run_checked: Callable[..., str] | None = None,
        cache_get: Callable[[str, float], Any] | None = None,
        cache_put: Callable[[str, Any], Any] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
        vm_repository: VmRepository | None = None,
    ) -> None:
        del run_json, run_text, run_checked
        self._cache_get = cache_get
        self._cache_put = cache_put
        configured_state_dir = state_dir or os.environ.get("BEAGLE_BEAGLE_PROVIDER_STATE_DIR", "")
        self._state_dir = Path(
            str(configured_state_dir).strip() or "/var/lib/beagle/providers/beagle"
        ).expanduser()
        configured_images_dir = os.environ.get("BEAGLE_LIBVIRT_IMAGES_DIR", "")
        self._libvirt_images_dir = Path(
            str(configured_images_dir).strip() or "/var/lib/libvirt/images"
        ).expanduser()
        self._default_node_name = str(os.environ.get("BEAGLE_BEAGLE_PROVIDER_DEFAULT_NODE", "beagle-0")).strip() or "beagle-0"
        self._cpu_stat_prev: tuple[float, float] | None = None  # (idle_time, total_time)
        self._vm_repo: VmRepository | None = vm_repository
        self._ensure_layout()
        self._vm_store = JsonStateStore(self._state_dir / "vms.json", default_factory=list)

    def _ensure_layout(self) -> None:
        self._state_dir.mkdir(parents=True, exist_ok=True)
        for path in (
            self._vm_configs_dir(),
            self._guest_interfaces_dir(),
            self._guest_exec_dir(),
            self._scheduled_restart_dir(),
        ):
            path.mkdir(parents=True, exist_ok=True)

    def _get_cached(self, key: str, ttl_seconds: float) -> Any:
        if not key or ttl_seconds <= 0 or self._cache_get is None:
            return None
        return self._cache_get(key, ttl_seconds)

    def _put_cached(self, key: str, value: Any) -> Any:
        if not key or self._cache_put is None:
            return value
        return self._cache_put(key, value)

    def _nodes_path(self) -> Path:
        return self._state_dir / "nodes.json"

    def _storage_path(self) -> Path:
        return self._state_dir / "storage.json"

    def _bridges_path(self) -> Path:
        return self._state_dir / "bridges.json"

    def _counters_path(self) -> Path:
        return self._state_dir / "counters.json"

    def _vm_configs_dir(self) -> Path:
        return self._state_dir / "vm-configs"

    def _guest_interfaces_dir(self) -> Path:
        return self._state_dir / "guest-interfaces"

    def _guest_exec_dir(self) -> Path:
        return self._state_dir / "guest-exec-status"

    def _scheduled_restart_dir(self) -> Path:
        return self._state_dir / "scheduled-restarts"

    def _vm_config_path(self, node: str, vmid: int) -> Path:
        return self._vm_configs_dir() / str(node).strip() / f"{int(vmid)}.json"

    def _guest_interfaces_path(self, vmid: int) -> Path:
        return self._guest_interfaces_dir() / f"{int(vmid)}.json"

    def _guest_exec_status_path(self, vmid: int, pid: int) -> Path:
        return self._guest_exec_dir() / str(int(vmid)) / f"{int(pid)}.json"

    def _scheduled_restart_path(self, vmid: int) -> Path:
        return self._scheduled_restart_dir() / f"{int(vmid)}.json"

    @staticmethod
    def _read_json_file(path: Path, fallback: Any) -> Any:
        if not path.is_file():
            return fallback
        try:
            return __import__("json").loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return fallback

    @staticmethod
    def _write_json_file(path: Path, payload: Any) -> Any:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(__import__("json").dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return payload

    @property
    def default_node_name(self) -> str:
        return self._default_node_name

    def _default_nodes(self) -> list[dict[str, Any]]:
        return [
            {
                "name": self._default_node_name,
                "status": "online",
                "cpu": 0.0,
                "mem": 0,
                "maxmem": 0,
                "maxcpu": 0,
            }
        ]

    def _default_storage(self) -> list[dict[str, Any]]:
        return [
            {
                "storage": "local",
                "node": self._default_node_name,
                "type": "dir",
                "content": "images,iso,backup",
                "shared": 0,
                "active": 1,
                "avail": 0,
                "used": 0,
                "total": 0,
            }
        ]

    def _default_bridges(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "beagle",
                "node": self._default_node_name,
                "type": "bridge",
                "active": True,
                "address": "",
                "netmask": "",
                "cidr": "",
                "bridge_ports": "",
                "autostart": True,
            }
        ]

    def _read_proc_stat_cpu_fields(self) -> list[int] | None:
        """Return the first aggregate cpu line from /proc/stat as a list of ints."""
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("cpu "):
                        return [int(x) for x in line.split()[1:]]
        except Exception:
            pass
        return None

    def _compute_cpu_utilization(self) -> float:
        """Instantaneous CPU utilization as a fraction 0.0–1.0 using /proc/stat delta."""
        fields = self._read_proc_stat_cpu_fields()
        if fields is None or len(fields) < 4:
            return 0.0
        # /proc/stat columns: user nice system idle iowait irq softirq steal ...
        idle = float(fields[3] + (fields[4] if len(fields) > 4 else 0))  # idle + iowait
        total = float(sum(fields))
        prev = self._cpu_stat_prev
        self._cpu_stat_prev = (idle, total)
        if prev is None or total == 0.0:
            return 0.0
        delta_total = total - prev[1]
        delta_idle = idle - prev[0]
        if delta_total <= 0.0:
            return 0.0
        return max(0.0, min(1.0, (delta_total - delta_idle) / delta_total))

    def _read_mem_bytes(self) -> tuple[int, int]:
        """Return (mem_total_bytes, mem_used_bytes) from /proc/meminfo."""
        try:
            info: dict[str, int] = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) >= 2:
                        key = parts[0].rstrip(":")
                        try:
                            info[key] = int(parts[1])
                        except ValueError:
                            pass
            mem_total_kb = info.get("MemTotal", 0)
            mem_free_kb = info.get("MemFree", 0)
            mem_buffers_kb = info.get("Buffers", 0)
            mem_cached_kb = info.get("Cached", 0)
            mem_sreclaimable_kb = info.get("SReclaimable", 0)
            # used = total - free - buffers - page-cache - reclaimable slab
            mem_used_kb = mem_total_kb - mem_free_kb - mem_buffers_kb - mem_cached_kb - mem_sreclaimable_kb
            return (mem_total_kb * 1024, max(0, mem_used_kb) * 1024)
        except Exception:
            return (0, 0)

    def _discover_live_node_metrics(self) -> list[dict[str, Any]]:
        """Read real CPU and RAM metrics for the local node from /proc."""
        try:
            cpu_count = os.cpu_count() or 1
            cpu_usage = self._compute_cpu_utilization()
            mem_total, mem_used = self._read_mem_bytes()
            if mem_total == 0:
                return []
            return [
                {
                    "name": self._default_node_name,
                    "status": "online",
                    "cpu": round(cpu_usage, 4),
                    "mem": mem_used,
                    "maxmem": mem_total,
                    "maxcpu": cpu_count,
                }
            ]
        except Exception:
            return []

    def _load_nodes(self) -> list[dict[str, Any]]:
        live_nodes = self._discover_live_node_metrics()
        if live_nodes:
            return live_nodes
        payload = self._read_json_file(self._nodes_path(), self._default_nodes())
        if not isinstance(payload, list):
            return self._default_nodes()
        nodes: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("node") or "").strip()
            if not name:
                continue
            nodes.append(
                {
                    "name": name,
                    "status": str(item.get("status", "unknown")).strip() or "unknown",
                    "cpu": float(item.get("cpu", 0) or 0),
                    "mem": int(item.get("mem", 0) or 0),
                    "maxmem": int(item.get("maxmem", 0) or 0),
                    "maxcpu": int(item.get("maxcpu", 0) or 0),
                }
            )
        return nodes or self._default_nodes()

    def _load_storage(self) -> list[dict[str, Any]]:
        live_storage = self._discover_libvirt_storage()
        if live_storage:
            return live_storage
        payload = self._read_json_file(self._storage_path(), self._default_storage())
        if not isinstance(payload, list):
            return self._default_storage()
        storage: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get("storage") or item.get("name") or "").strip()
            if not name:
                continue
            avail = int(item.get("avail", 0) or 0)
            used = int(item.get("used", 0) or 0)
            total = int(item.get("total", 0) or 0)
            # When no size data is present, read from the state dir filesystem.
            if total == 0:
                try:
                    st = os.statvfs(str(self._state_dir))
                    total = st.f_frsize * st.f_blocks
                    avail = st.f_frsize * st.f_bavail
                    used = total - avail
                except Exception:
                    pass
            storage.append(
                {
                    "storage": name,
                    "node": str(item.get("node") or self._default_node_name).strip() or self._default_node_name,
                    "type": str(item.get("type", "dir")).strip() or "dir",
                    "content": str(item.get("content", "images,iso")).strip() or "images,iso",
                    "shared": int(item.get("shared", 0) or 0),
                    "active": int(item.get("active", 1) or 0),
                    "avail": avail,
                    "used": used,
                    "total": total,
                }
            )
        return storage or self._default_storage()

    def _load_bridges(self) -> list[dict[str, Any]]:
        live_bridges = self._discover_libvirt_networks()
        if live_bridges:
            return live_bridges
        payload = self._read_json_file(self._bridges_path(), self._default_bridges())
        if not isinstance(payload, list):
            return self._default_bridges()
        bridges: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("iface") or "").strip()
            if not name:
                continue
            bridges.append(
                {
                    "name": name,
                    "node": str(item.get("node") or self._default_node_name).strip() or self._default_node_name,
                    "type": "bridge",
                    "active": bool(item.get("active", True)),
                    "address": str(item.get("address", "") or "").strip(),
                    "netmask": str(item.get("netmask", "") or "").strip(),
                    "cidr": str(item.get("cidr", "") or "").strip(),
                    "bridge_ports": str(item.get("bridge_ports", "") or "").strip(),
                    "autostart": bool(item.get("autostart", True)),
                }
            )
        return bridges or self._default_bridges()

    def _discover_libvirt_storage(self) -> list[dict[str, Any]]:
        if not self._libvirt_enabled():
            return []
        try:
            names = [name.strip() for name in self._run_virsh("pool-list", "--all", "--name").splitlines() if name.strip()]
        except Exception:
            return []
        storage: list[dict[str, Any]] = []
        for name in names:
            pool_type = "dir"
            pool_path = ""
            active = 0
            autostart = 0
            available = 0
            allocation = 0
            capacity = 0
            try:
                xml = self._run_virsh("pool-dumpxml", name)
                type_match = re.search(r"<pool[^>]*type=['\"]([^'\"]+)['\"]", xml)
                path_match = re.search(r"<path>([^<]+)</path>", xml)
                if type_match:
                    pool_type = type_match.group(1).strip() or "dir"
                if path_match:
                    pool_path = path_match.group(1).strip()
            except Exception:
                pass
            try:
                info = self._run_virsh("pool-info", name)
                if re.search(r"State:\s+running", info, re.IGNORECASE):
                    active = 1
                if re.search(r"Autostart:\s+yes", info, re.IGNORECASE):
                    autostart = 1
                cap_match = re.search(r"Capacity:\s+([0-9.]+)\s+([A-Za-z]+)", info)
                alloc_match = re.search(r"Allocation:\s+([0-9.]+)\s+([A-Za-z]+)", info)
                avail_match = re.search(r"Available:\s+([0-9.]+)\s+([A-Za-z]+)", info)
                if cap_match:
                    capacity = self._size_to_bytes(cap_match.group(1), cap_match.group(2))
                if alloc_match:
                    allocation = self._size_to_bytes(alloc_match.group(1), alloc_match.group(2))
                if avail_match:
                    available = self._size_to_bytes(avail_match.group(1), avail_match.group(2))
            except Exception:
                pass
            # Use os.statvfs for dir-type pools to get accurate disk usage.
            # virsh pool-info sizes are rounded and can report avail > total.
            if pool_path:
                try:
                    st = os.statvfs(pool_path)
                    capacity = st.f_frsize * st.f_blocks
                    available = st.f_frsize * st.f_bavail
                except Exception:
                    pass
            # Compute real used space from total - available.
            real_used = max(0, capacity - available) if capacity > 0 else allocation
            storage.append(
                {
                    "storage": name,
                    "node": self._default_node_name,
                    "type": pool_type,
                    "content": "images,iso,backup",
                    "shared": 0,
                    "active": active,
                    "avail": available,
                    "used": real_used,
                    "total": capacity,
                    "path": pool_path,
                    "autostart": autostart,
                }
            )
        return storage

    def _discover_libvirt_networks(self) -> list[dict[str, Any]]:
        if not self._libvirt_enabled():
            return []
        try:
            names = [name.strip() for name in self._run_virsh("net-list", "--all", "--name").splitlines() if name.strip()]
        except Exception:
            return []
        bridges: list[dict[str, Any]] = []
        for name in names:
            active = False
            autostart = False
            try:
                info = self._run_virsh("net-info", name)
                active = bool(re.search(r"Active:\s+yes", info, re.IGNORECASE))
                autostart = bool(re.search(r"Autostart:\s+yes", info, re.IGNORECASE))
            except Exception:
                pass
            bridges.append(
                {
                    "name": name,
                    "node": self._default_node_name,
                    "type": "bridge",
                    "active": active,
                    "address": "",
                    "netmask": "",
                    "cidr": "",
                    "bridge_ports": "",
                    "autostart": autostart,
                }
            )
        return bridges

    @staticmethod
    def _size_to_bytes(value: str, unit: str) -> int:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return 0
        normalized = str(unit or "").strip().lower()
        factors = {
            "b": 1,
            "bytes": 1,
            "kib": 1024,
            "mib": 1024 ** 2,
            "gib": 1024 ** 3,
            "tib": 1024 ** 4,
            "kb": 1000,
            "mb": 1000 ** 2,
            "gb": 1000 ** 3,
            "tb": 1000 ** 4,
        }
        factor = factors.get(normalized)
        if factor is None:
            return 0
        return int(numeric * factor)

    @staticmethod
    def _normalize_vm_record(item: Mapping[str, Any]) -> dict[str, Any]:
        vmid = int(item.get("vmid", 0) or 0)
        node = str(item.get("node") or item.get("host") or "").strip()
        name = str(item.get("name") or f"vm-{vmid}").strip() or f"vm-{vmid}"
        return {
            "vmid": vmid,
            "node": node,
            "name": name,
            "status": str(item.get("status") or "stopped").strip() or "stopped",
            "tags": str(item.get("tags") or "").strip(),
            "type": "qemu",
        }

    @_local_vm_operation
    def installer_shutdown_confirmed(self, vmid: int) -> bool:
        """Only distinguish a guest poweroff from a crash, pause or force stop."""
        if self._find_local_vm(vmid) is None or not self._libvirt_enabled():
            return False
        try:
            state = self._run_virsh("domstate", "--reason", self._libvirt_domain_name(vmid))
        except RuntimeError:
            return False
        return state.strip().lower() == "shut off (shutdown)"

    @_local_vm_operation
    def installer_disk_boot_running(self, vmid: int) -> bool:
        """A previous reconciliation can have booted before persisting success."""
        if self._find_local_vm(vmid) is None or not self._libvirt_enabled():
            return False
        try:
            name = self._libvirt_domain_name(vmid)
            if self._run_virsh("domstate", name).strip().lower() != "running":
                return False
            root = ET.fromstring(self._run_virsh("dumpxml", name))
        except (RuntimeError, ET.ParseError):
            return False
        disks = root.findall("./devices/disk")
        return any(disk.get("device") == "disk" for disk in disks) and not any(
            disk.get("device") == "cdrom" for disk in disks
        )

    def _libvirt_domain_running(self, vmid: int) -> bool | None:
        """Return True if domain is running, False if stopped/shut-off, None if domain doesn't exist."""
        try:
            state = self._run_virsh("domstate", self._libvirt_domain_name(vmid)).strip().lower()
            if state == "running":
                return True
            return False
        except Exception:
            return None

    def _stored_vm_records(self, payload: Any) -> dict[int, dict[str, Any]]:
        if not isinstance(payload, list):
            raise RuntimeError("VM inventory must be a JSON list")
        records = {}
        # Legacy deployments may have rows in either store. JSON takes precedence.
        rows = self._vm_repo.list() if self._vm_repo is not None else []
        for item in [*rows, *payload]:
            if not isinstance(item, dict):
                raise RuntimeError("Invalid VM inventory entry")
            record = self._normalize_vm_record(item)
            if record["vmid"] <= 0 or not record["node"]:
                raise RuntimeError("VM inventory entry is missing its ID or node")
            records[record["vmid"]] = record
        return records

    def _load_vms(self) -> list[dict[str, Any]]:
        try:
            records = self._stored_vm_records(self._vm_store.load())
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Cannot read VM inventory") from exc
        vms = [records[vmid] for vmid in sorted(records)]
        for vm in vms:
            # A guest may power itself off. Observing it must never rewrite the inventory.
            if vm["status"] == "running" and self._libvirt_domain_running(vm["vmid"]) is False:
                vm["status"] = "stopped"
        return vms

    def _update_vm_inventory(self, vmid: int, record: dict[str, Any] | None, *, create: bool = False) -> None:
        def update(payload: list[dict[str, Any]]) -> None:
            records = self._stored_vm_records(payload)
            if create and vmid in records:
                raise RuntimeError(f"VM {vmid} already exists in beagle provider state")
            if not create and vmid not in records:
                raise RuntimeError(f"VM {vmid} not found in beagle provider state")
            if record is None:
                del records[vmid]
                if self._vm_repo is not None:
                    self._vm_repo.delete(vmid)
            else:
                records[vmid] = record
                if self._vm_repo is not None:
                    self._vm_repo.save(record)
            payload[:] = [records[key] for key in sorted(records)]

        self._vm_store.update(update)

    @staticmethod
    def _option_dict(options: Mapping[str, Any] | Iterable[tuple[str, Any]]) -> dict[str, Any]:
        items = options.items() if isinstance(options, Mapping) else options
        normalized: dict[str, Any] = {}
        for key, value in items:
            option_name = str(key or "").strip()
            if not option_name:
                continue
            if option_name.startswith("--"):
                option_name = option_name[2:]
            normalized[option_name if option_name.startswith("beagle-") else option_name.replace("-", "_")] = value
        return normalized

    def _find_vm(self, vmid: int) -> dict[str, Any] | None:
        for item in self._load_vms():
            if int(item.get("vmid", 0) or 0) == int(vmid):
                return item
        return None

    def _replace_vm(self, record: dict[str, Any], *, create: bool = False) -> dict[str, Any]:
        normalized = self._normalize_vm_record(record)
        self._update_vm_inventory(normalized["vmid"], normalized, create=create)
        return normalized

    def _read_vm_config(self, node: str, vmid: int) -> dict[str, Any]:
        payload = self._read_json_file(self._vm_config_path(node, vmid), {})
        return payload if isinstance(payload, dict) else {}

    def _write_vm_config(self, node: str, vmid: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self._write_json_file(self._vm_config_path(node, vmid), payload)

    def _incoming_path(self, vmid: int) -> Path:
        return self._state_dir / "incoming-migrations" / f"{int(vmid)}.json"

    def has_incoming_migration(self, vmid: int) -> bool:
        return self._incoming_path(vmid).exists()

    def _departure_path(self, vmid: int) -> Path:
        return self._state_dir / "outgoing-migrations" / f"{int(vmid)}.json"

    def _find_local_vm(self, vmid: int) -> dict[str, Any] | None:
        departure = self.departure(vmid)
        if departure:
            raise VmLocationConflict(f"VM {vmid} is migrating or managed by {departure['target']}")
        return self._find_vm(vmid)

    def departure(self, vmid: int) -> dict[str, Any]:
        try:
            return JsonStateStore(self._departure_path(vmid), default_factory=dict).load()
        except FileNotFoundError:
            return {}  # Completed concurrently with the inventory read.

    def record_departure(self, identity: dict[str, Any], source: str, *, repair: bool = False) -> None:
        vmid = identity["vmid"]
        with self.registration_lock(vmid):
            if self.departure(vmid):
                raise RuntimeError(f"VM {vmid} already has an outgoing migration")
            JsonStateStore(self._departure_path(vmid), default_factory=dict).save(
                {**identity, "source": source, "forwarded": False, "repair": repair}
            )

    def settle_departure(self, vmid: int, migration_id: str, *, forwarded: bool) -> None:
        with self.registration_lock(vmid):
            departure = self.departure(vmid)
            if departure.get("migration_id") != migration_id:
                return
            if forwarded:
                JsonStateStore(self._departure_path(vmid), default_factory=dict).save({**departure, "forwarded": True})
            else:
                self._departure_path(vmid).unlink()

    def pending_departures(self):
        for path in (self._state_dir / "outgoing-migrations").glob("*.json"):
            offer = self.departure(int(path.stem))
            if offer and not offer["forwarded"]:
                yield offer

    def migration_source_state(self, vmid: int, domain_uuid: str) -> str:
        # Distinguish a missing domain from an unavailable libvirt daemon.
        if self._libvirt_domain_name(vmid) not in self._run_virsh("list", "--all", "--name").splitlines():
            return "absent"
        if self._run_virsh("domuuid", self._libvirt_domain_name(vmid)).strip() != domain_uuid:
            return "conflict"
        if domain_uuid in self._run_virsh("list", "--inactive", "--uuid").splitlines():
            return "idle"
        job = self._run_virsh("domjobinfo", self._libvirt_domain_name(vmid))
        return "idle" if re.search(r"^Job type:\s+None\s*$", job, re.I | re.M) else "busy"

    @contextmanager
    def registration_lock(self, vmid: int, *, outgoing: bool = False, blocking: bool = True, shared: bool = False):
        # Locks are separate from atomically replaced JSON files.
        directory = self._state_dir / "registration-locks"
        directory.mkdir(mode=0o700, exist_ok=True)
        suffix = "-outgoing" if outgoing else ""
        with (directory / f"{int(vmid)}{suffix}.lock").open("a") as lock:
            mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(lock, mode if blocking else mode | fcntl.LOCK_NB)
            yield

    def migration_local_disks(self, vmid: int) -> list[str]:
        """Select writable local volumes for a managed drain; leave shared media attached."""
        domain = ET.fromstring(self._run_virsh("dumpxml", self._libvirt_domain_name(vmid)))
        disks = []
        for disk in domain.findall("./devices/disk"):
            if disk.get("device") != "disk" or disk.find("readonly") is not None or disk.find("shareable") is not None:
                continue
            source, target = disk.find("source"), disk.find("target")
            if source is None or target is None or not target.get("dev"):
                raise RuntimeError("Cannot identify a writable migration volume")
            if source.get("protocol"):
                continue
            path = source.get("file") or source.get("dev")
            if not path:
                raise RuntimeError("The VM has a writable volume with an unknown storage location")
            filesystem = subprocess.run(
                ["findmnt", "--noheadings", "--output", "FSTYPE", "--target", path],
                capture_output=True, text=True, check=True, timeout=10,
            ).stdout.strip()
            if filesystem not in _SHARED_DISK_FILESYSTEMS:
                disks.append(target.get("dev"))
        return disks

    @staticmethod
    def shared_file_identity(filename: str) -> dict[str, Any]:
        path = Path(filename)
        if not path.is_absolute() or not path.is_file():
            raise RuntimeError("Offline migration requires an accessible shared file for each attached disk")
        mount = subprocess.run(
            ["findmnt", "--json", "--output", "FSTYPE,SOURCE", "--target", str(path)],
            capture_output=True, text=True, check=True, timeout=10,
        )
        filesystem = json.loads(mount.stdout)["filesystems"][0]
        if filesystem["fstype"] not in _SHARED_DISK_FILESYSTEMS:
            raise RuntimeError("Stopped VM disks must be on verified shared storage. Use a disk backup and restore for local volumes.")
        stat = path.stat()
        return {"path": filename, "source": filesystem["source"], "fstype": filesystem["fstype"],
                "inode": stat.st_ino, "size": stat.st_size}

    def offline_shared_files(self, vmid: int) -> list[dict[str, Any]]:
        domain = ET.fromstring(self._run_virsh("dumpxml", "--inactive", self._libvirt_domain_name(vmid)))
        files = {}
        for disk in domain.findall("./devices/disk"):
            source = disk.find("source")
            if source is None and disk.get("device") in {"cdrom", "floppy"}:
                continue
            if source is None or disk.get("type") != "file" or not source.get("file"):
                raise RuntimeError("Offline migration currently verifies file-backed disks and their backing chains")
            filename = source.get("file")
            files[filename] = self.shared_file_identity(filename)
            info = subprocess.run(
                ["qemu-img", "info", "--output=json", "--backing-chain", filename],
                capture_output=True, text=True, check=True, timeout=30,
            )
            for layer in json.loads(info.stdout):
                if layer.get("format") not in {"raw", "qcow2"} or layer.get("format-specific", {}).get("data", {}).get("data-file"):
                    raise RuntimeError("Cannot verify all storage dependencies of the stopped VM")
                layer_path = layer["filename"]
                if layer_path not in files:
                    files[layer_path] = self.shared_file_identity(layer_path)
        return list(files.values())

    @contextmanager
    def _registered_vm(self, vmid, source, target, domain_uuid, migration_id, *, read_only=False):
        # A route lookup racing an onward migration must fail immediately.
        # The reverse handoff can itself be waiting for our RPC response.
        with self.registration_lock(vmid, outgoing=True, shared=read_only, blocking=not read_only), \
                self.registration_lock(vmid, shared=read_only, blocking=not read_only):
            record = self._find_local_vm(vmid)
            receipt = {"source": source, "uuid": domain_uuid, "migration_id": migration_id}
            config = self._read_vm_config(target, vmid)
            if not record or record["node"] != target or config.get("beagle-migration-registration") != receipt:
                raise VmLocationConflict("Destination has no matching migration registration for this VM")
            self._require_persistent_domain(vmid, domain_uuid)
            yield record, config

    def registered_stream_route(self, vmid, source, target, domain_uuid, migration_id, build_route):
        with self._registered_vm(vmid, source, target, domain_uuid, migration_id, read_only=True) as (record, config):
            if self._run_virsh("domstate", self._libvirt_domain_name(vmid)).strip().lower() != "running":
                raise VmLocationConflict("Migrated desktop is not running")
            # Do not reuse the previous occupant's interface cache or the
            # address in the source host's provisioning description.
            guest_ip = self._libvirt_guest_ipv4(vmid)
            if not guest_ip:
                raise VmLocationConflict("Migrated desktop has no current guest address")
            return build_route(record, config, guest_ip)

    def request_registered_restart(self, vmid: int, source: str, target: str, domain_uuid: str, migration_id: str) -> str:
        # The source can retry a lost acknowledgement. Reuse its first power
        # request for this handover rather than rebooting the guest again.
        with self._registered_vm(vmid, source, target, domain_uuid, migration_id) as (record, config):
            previous = config.get("beagle-migration-power", {})
            if previous.get("migration_id") == migration_id:
                if previous.get("result") == "pending":
                    raise RuntimeError("The previous power request needs confirmation on the destination")
                return previous["result"]
            name = self._libvirt_domain_name(vmid)
            state = self._run_virsh("domstate", name).strip().lower()
            if state not in {"running", "shut off"}:
                raise RuntimeError(f"Destination domain cannot restart in state {state}")
            if state == "shut off" and "beagle-rental" in str(config.get("tags", "")).split(";"):
                subprocess.run(["/usr/bin/systemctl", "--no-ask-password", "start", "beagle-rental-network.service"],
                               check=True, timeout=30)
            store = JsonStateStore(self._vm_config_path(target, vmid), default_factory=dict)
            config["beagle-migration-power"] = {"migration_id": migration_id, "result": "pending"}
            store.save(config)
            self._run_virsh("reboot" if state == "running" else "start", name)
            result = "reboot_requested" if state == "running" else "started"
            config["beagle-migration-power"]["result"] = result
            store.save(config)
            self._replace_vm({**record, "status": "running"})
            return result

    def _migration_metadata(self, vmid: int, record: dict[str, Any], domain_uuid: str) -> dict[str, Any]:
        config = JsonStateStore(self._vm_config_path(record["node"], vmid), default_factory=dict).load()
        if not isinstance(config, dict) or not config:
            raise RuntimeError(f"VM {vmid} is missing its provider configuration")
        return {"vmid": vmid, "domain_uuid": domain_uuid, "record": record, "config": config}

    def migration_registration(self, vmid: int) -> dict[str, Any]:
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {vmid} is missing from the source inventory")
        domain_uuid = str(uuid.UUID(self._run_virsh("domuuid", self._libvirt_domain_name(vmid)).strip()))
        return self._migration_metadata(vmid, record, domain_uuid)

    def prior_migration_registration(self, vmid: int, target: str, domain_uuid: str) -> dict[str, Any]:
        record = self._find_vm(vmid)
        if record is None or record["node"] != target:
            raise ValueError(f"VM {vmid} has no recorded migration to {target}")
        if self.migration_source_state(vmid, domain_uuid) != "absent":
            raise ValueError(f"VM {vmid} still has a source domain")
        return self._migration_metadata(vmid, record, domain_uuid)

    def _can_replace_location(self, record, source: str, target: str, domain_uuid: str) -> bool:
        if record is None:
            return True
        departure = self.departure(record["vmid"])
        if departure:
            # The guest can return via a third cluster member. Its UUID still
            # has to match the guest which originally left this host.
            return record["node"] == departure["target"] and departure["domain_uuid"] == domain_uuid
        return record["node"] == source and record["node"] not in {target, self._default_node_name}

    def _require_persistent_domain(self, vmid: int, domain_uuid: str) -> None:
        if self._libvirt_domain_uuid(vmid) != domain_uuid:
            raise RuntimeError("The destination domain does not match the confirmed migration UUID")
        if domain_uuid not in self._run_virsh("list", "--all", "--persistent", "--uuid").splitlines():
            raise RuntimeError("The destination domain is not persistent")

    def inspect_migration_repair(self, vmid: int, source: str, target: str, domain_uuid: str) -> str:
        with self.registration_lock(vmid):
            self._require_persistent_domain(vmid, domain_uuid)
            record = self._find_vm(vmid)
            if self._can_replace_location(record, source, target, domain_uuid):
                return ""
            receipt = self._read_vm_config(target, vmid).get("beagle-migration-registration", {})
            if record["node"] == target and receipt.get("source") == source and receipt.get("uuid") == domain_uuid:
                return receipt["migration_id"]
            raise RuntimeError("Destination already has a separately managed VM")

    def stage_migration(self, source: str, target: str, transfer: dict[str, Any], *, repair: bool = False) -> None:
        vmid = int(transfer["vmid"])
        domain_uuid = str(uuid.UUID(transfer["domain_uuid"]))
        migration_id = str(uuid.UUID(transfer["migration_id"]))
        if not target or target in {".", ".."} or Path(target).name != target:
            raise ValueError("Invalid destination node")
        if not isinstance(transfer.get("record"), dict):
            raise ValueError("Invalid incoming VM inventory record")
        if vmid < 1 or not isinstance(transfer.get("config"), dict) or not transfer["config"]:
            raise ValueError("Invalid incoming VM configuration")
        record = self._normalize_vm_record(transfer["record"])
        if record["vmid"] != vmid or int(transfer["config"].get("vmid", vmid)) != vmid:
            raise ValueError("Incoming VM identity does not match its configuration")
        record["node"] = target
        config = {**transfer["config"], "node": target, "vmid": vmid}
        with self.registration_lock(vmid):
            store = JsonStateStore(self._incoming_path(vmid), default_factory=dict)
            pending = store.load()
            if pending and (pending["source"], pending["domain_uuid"], pending["target"]) != (source, domain_uuid, target):
                raise RuntimeError(f"VM {vmid} is reserved for another migration")
            existing = self._find_vm(vmid)
            if not self._can_replace_location(existing, source, target, domain_uuid):
                raise RuntimeError(f"VM {vmid} already exists in the destination inventory")
            names = self._run_virsh("list", "--all", "--name").splitlines()
            if repair:
                self._require_persistent_domain(vmid, domain_uuid)
            elif self._libvirt_domain_name(vmid) in names:
                raise RuntimeError(f"VM {vmid} already has a destination domain")
            store.save({"source": source, "target": target, "domain_uuid": domain_uuid, "migration_id": migration_id,
                        "record": record, "config": config})

    def finish_migration(self, vmid: int, *, source: str, domain_uuid: str, migration_id: str, cancel: bool = False) -> bool:
        with self.registration_lock(vmid):
            path = self._incoming_path(vmid)
            if not path.exists():
                existing = self._find_vm(vmid)
                if existing and self._libvirt_domain_uuid(vmid) == domain_uuid:
                    config = self._read_vm_config(existing["node"], vmid)
                    return config.get("beagle-migration-registration") == {"source": source, "uuid": domain_uuid, "migration_id": migration_id}
                return False
            offer = JsonStateStore(path, default_factory=dict).load()
            if (source, domain_uuid, migration_id) != (offer["source"], offer["domain_uuid"], offer["migration_id"]):
                raise RuntimeError("Incoming migration belongs to a different source or domain")
            # A transient domain can exist during a migration which later fails.
            persistent = self._run_virsh("list", "--all", "--persistent", "--uuid").splitlines()
            if domain_uuid not in persistent:
                if cancel and self._libvirt_domain_name(vmid) not in self._run_virsh("list", "--all", "--name").splitlines():
                    path.unlink()
                return False
            if self._libvirt_domain_uuid(vmid) != domain_uuid:
                raise RuntimeError("Destination domain name and UUID do not match")
            existing = self._find_vm(vmid)
            receipt = {"source": source, "uuid": domain_uuid, "migration_id": migration_id}
            config_path = self._vm_config_path(offer["target"], vmid)
            retry = (existing and existing["node"] == offer["target"] and
                     self._read_vm_config(offer["target"], vmid).get("beagle-migration-registration") == receipt)
            if not retry and not self._can_replace_location(existing, source, offer["target"], domain_uuid):
                raise RuntimeError(f"VM {vmid} already belongs to another node")
            config = {**offer["config"], "beagle-migration-registration": receipt}
            # Write configuration before making the VM visible in the registry.
            JsonStateStore(config_path, default_factory=dict).save(config)
            record = offer["record"]
            running = self._libvirt_domain_running(vmid)
            if running is not None:
                record["status"] = "running" if running else "stopped"
            self._replace_vm(record, create=existing is None)
            # A VM which has returned is locally managed again.
            self._departure_path(vmid).unlink(missing_ok=True)
            path.unlink()
            return True

    def pending_migrations(self):
        for path in (self._state_dir / "incoming-migrations").glob("*.json"):
            try:
                offer = JsonStateStore(path, default_factory=dict).load()
            except FileNotFoundError:
                continue
            if offer:
                yield int(path.stem), offer["source"], offer["domain_uuid"], offer["migration_id"]

    def _read_guest_interfaces(self, vmid: int) -> list[dict[str, Any]]:
        payload = self._read_json_file(self._guest_interfaces_path(vmid), [])
        return payload if isinstance(payload, list) else []

    def _write_guest_interfaces(self, vmid: int, payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._write_json_file(self._guest_interfaces_path(vmid), payload)

    def _next_counter(self, name: str) -> int:
        counters = self._read_json_file(self._counters_path(), {})
        if not isinstance(counters, dict):
            counters = {}
        current_value = int(counters.get(name, 0) or 0) + 1
        counters[name] = current_value
        self._write_json_file(self._counters_path(), counters)
        return current_value

    @staticmethod
    def _first_guest_ipv4_from_interfaces(interfaces: list[dict[str, Any]]) -> str:
        for interface in interfaces:
            if not isinstance(interface, dict):
                continue
            addresses = interface.get("ip-addresses")
            if not isinstance(addresses, list):
                continue
            for address in addresses:
                if not isinstance(address, dict):
                    continue
                if str(address.get("ip-address-type") or "").strip().lower() != "ipv4":
                    continue
                candidate = str(address.get("ip-address") or "").strip()
                if not candidate or candidate.startswith("127.") or candidate.startswith("169.254."):
                    continue
                return candidate
        return ""

    # ------------------------------------------------------------------
    # libvirt / KVM backend helpers
    # ------------------------------------------------------------------

    def _run_virsh(self, *args: str, input_data: str | None = None) -> str:
        cmd = ["virsh", "--connect", "qemu:///system"] + list(args)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            input=input_data,
            env={**os.environ, "LC_ALL": "C"},
            timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"virsh {' '.join(args)} failed (rc={result.returncode}): {result.stderr.strip()}"
            )
        return result.stdout.strip()

    @staticmethod
    def _locked_image_path_from_error(error_text: str) -> str:
        text = str(error_text or "")
        match = re.search(r'Is another process using the image \[(?P<path>[^\]]+)\]\?', text)
        return str(match.group("path")).strip() if match else ""

    @staticmethod
    def _qemu_nbd_processes_for_image(image_path: str) -> list[tuple[int, str]]:
        try:
            result = subprocess.run(
                ["ps", "-eo", "pid=,args="],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except Exception:
            return []
        if result.returncode != 0:
            return []
        matches: list[tuple[int, str]] = []
        image_escaped = re.escape(str(image_path))
        pattern = re.compile(
            rf"\bqemu-nbd\b.*--connect=(?P<dev>/dev/nbd\d+)\s+{image_escaped}(?:\s|$)"
        )
        for raw_line in result.stdout.splitlines():
            line = str(raw_line or "").strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            pid_raw, args = parts[0], parts[1]
            try:
                pid = int(pid_raw)
            except Exception:
                continue
            match = pattern.search(args)
            if match:
                matches.append((pid, str(match.group("dev") or "").strip()))
        return matches

    def _recover_qcow2_write_lock(self, error_text: str) -> bool:
        image_path = self._locked_image_path_from_error(error_text)
        if not image_path:
            return False
        holders = self._qemu_nbd_processes_for_image(image_path)
        if not holders:
            return False

        recovered = False
        for pid, nbd_device in holders:
            if nbd_device:
                try:
                    subprocess.run(
                        ["qemu-nbd", "--disconnect", nbd_device],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    recovered = True
                except Exception:
                    pass
            try:
                subprocess.run(
                    ["kill", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                recovered = True
            except Exception:
                pass
        if recovered:
            time.sleep(1.0)
        return recovered

    def _libvirt_enabled(self) -> bool:
        if not shutil.which("virsh"):
            return False
        try:
            self._run_virsh("list", "--all")
            return True
        except Exception:
            return False

    def _libvirt_domain_name(self, vmid: int) -> str:
        return f"beagle-{int(vmid)}"

    def _libvirt_domain_uuid(self, vmid: int) -> str:
        try:
            return self._run_virsh("domuuid", self._libvirt_domain_name(vmid)).strip()
        except Exception:
            return ""

    def _libvirt_domain_exists(self, vmid: int) -> bool:
        try:
            self._run_virsh("domstate", self._libvirt_domain_name(vmid))
            return True
        except Exception:
            return False

    def _libvirt_pool_exists(self, pool_name: str) -> bool:
        target = str(pool_name or "").strip()
        if not target:
            return False
        try:
            names = [name.strip() for name in self._run_virsh("pool-list", "--all", "--name").splitlines() if name.strip()]
        except Exception:
            return False
        return target in names

    def _ensure_local_pool(self) -> bool:
        if self._libvirt_pool_exists("local"):
            return True
        local_path = self._libvirt_images_dir
        local_path.mkdir(parents=True, exist_ok=True)
        try:
            self._run_virsh("pool-define-as", "local", "dir", "--target", str(local_path))
        except Exception:
            # Pool may already exist in partially-defined state.
            pass
        try:
            self._run_virsh("pool-build", "local")
        except Exception:
            pass
        try:
            self._run_virsh("pool-start", "local")
        except Exception:
            pass
        try:
            self._run_virsh("pool-autostart", "local")
        except Exception:
            pass
        return self._libvirt_pool_exists("local")

    def _resolve_disk_pool_name(self, preferred_pool: str) -> str:
        requested = str(preferred_pool or "local").strip() or "local"
        if self._libvirt_pool_exists(requested):
            return requested
        if requested == "local" and self._ensure_local_pool():
            return "local"
        if self._libvirt_pool_exists("local"):
            return "local"
        available = [
            str(item.get("storage") or "").strip()
            for item in self._discover_libvirt_storage()
            if str(item.get("storage") or "").strip()
        ]
        if available:
            return available[0]
        raise RuntimeError(
            f"no usable libvirt storage pool found (requested '{requested}')"
        )

    def _libvirt_network_exists(self, network_name: str) -> bool:
        target = str(network_name or "").strip()
        if not target:
            return False
        try:
            names = [name.strip() for name in self._run_virsh("net-list", "--all", "--name").splitlines() if name.strip()]
        except Exception:
            return False
        return target in names

    def _ensure_beagle_network(self) -> bool:
        if self._libvirt_network_exists("beagle"):
            return True
        xml = "".join(
            [
                "<network>",
                "<name>beagle</name>",
                "<forward mode='nat'/>",
                "<bridge name='virbr10' stp='on' delay='0'/>",
                "<ip address='192.168.123.1' netmask='255.255.255.0'>",
                "<dhcp><range start='192.168.123.100' end='192.168.123.254'/></dhcp>",
                "</ip>",
                "</network>",
            ]
        )
        with tempfile.NamedTemporaryFile(mode="w", suffix=".xml", delete=False, encoding="utf-8") as f:
            f.write(xml)
            tmp_path = f.name
        try:
            try:
                self._run_virsh("net-define", tmp_path)
            except Exception:
                pass
        finally:
            os.unlink(tmp_path)
        try:
            self._run_virsh("net-start", "beagle")
        except Exception:
            pass
        try:
            self._run_virsh("net-autostart", "beagle")
        except Exception:
            pass
        return self._libvirt_network_exists("beagle")

    def _resolve_network_name(self, preferred_network: str) -> str:
        requested = str(preferred_network or "default").strip() or "default"
        if self._libvirt_network_exists(requested):
            return requested
        if requested == "beagle" and self._ensure_beagle_network():
            return "beagle"
        if self._libvirt_network_exists("default"):
            return "default"
        available = [
            str(item.get("name") or "").strip()
            for item in self._discover_libvirt_networks()
            if str(item.get("name") or "").strip()
        ]
        if available:
            return available[0]
        raise RuntimeError(
            f"no usable libvirt network found (requested '{requested}')"
        )

    def _libvirt_pool_path(self, pool: str) -> str:
        try:
            out = self._run_virsh("pool-dumpxml", pool)
            m = re.search(r"<path>([^<]+)</path>", out)
            if m:
                return m.group(1).strip()
        except Exception:
            pass
        return str(self._libvirt_images_dir)

    @staticmethod
    def _parse_storage_spec(spec: str) -> tuple[str, str]:
        """Parse 'local:40' or 'local:iso/file.iso,media=cdrom' -> (pool, path_or_size)."""
        if ":" in spec:
            pool, rest = spec.split(":", 1)
            path_part = rest.split(",")[0]
            return pool.strip(), path_part.strip()
        return "local", spec.strip()

    def _generate_domain_xml(self, vmid: int, config: dict[str, Any], *, domain_uuid: str = "") -> str:
        domain_name = self._libvirt_domain_name(vmid)
        memory_mib = int(config.get("memory", 2048) or 2048)
        cores = int(config.get("cores", 2) or 2)

        # Network interface
        net0 = str(config.get("net0", "") or "")
        network_name = "default"
        net_model = "virtio"
        if "bridge=" in net0:
            bm = re.search(r"bridge=([^\s,]+)", net0)
            if bm:
                network_name = bm.group(1)
        network_name = self._resolve_network_name(network_name)
        if net0.startswith("e1000"):
            net_model = "e1000"
        mac_address = ""
        mac_match = re.search(r"macaddr=([0-9A-Fa-f:]{17})", net0)
        if mac_match:
            mac_address = mac_match.group(1).lower()

        # Main disk
        scsi0 = str(config.get("scsi0", "") or "")
        if scsi0:
            pool_name, _ = self._parse_storage_spec(scsi0)
        else:
            pool_name = "local"
        pool_path = self._libvirt_pool_path(pool_name)
        disk_path = f"{pool_path}/{self._disk_volume_name(vmid, config)}"

        # CDROM helper
        def _iso_path(ide_spec: str) -> str:
            if not ide_spec:
                return ""
            p_name, path_part = self._parse_storage_spec(ide_spec)
            try:
                p_root = self._libvirt_pool_path(p_name)
            except Exception:
                p_root = pool_path
            filename = path_part.split("/")[-1]
            return f"{p_root}/{filename}"

        ubuntu_iso = _iso_path(str(config.get("ide2", "") or ""))
        seed_iso = _iso_path(str(config.get("ide3", "") or ""))

        # Kernel/initrd args
        args_str = str(config.get("args", "") or "")
        kernel_path = ""
        initrd_path = ""
        append_str = ""
        if args_str:
            km = re.search(r"-kernel\s+(\S+)", args_str)
            im = re.search(r"-initrd\s+(\S+)", args_str)
            am = re.search(r"-append\s+'([^']+)'", args_str) or re.search(r'-append\s+"([^"]+)"', args_str)
            if km:
                kernel_path = km.group(1)
            if im:
                initrd_path = im.group(1)
            if am:
                append_str = am.group(1)

        nvram_dir = "/var/lib/libvirt/qemu/nvram"
        nvram_path = f"{nvram_dir}/{domain_name}_VARS.fd"

        disk_boot_order = "3" if ubuntu_iso else "1"

        lines = [
            "<domain type='kvm' xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'>",
            f"  <name>{domain_name}</name>",
        ]
        if str(domain_uuid or "").strip():
            lines.append(f"  <uuid>{str(domain_uuid).strip()}</uuid>")
        lines += [
            f"  <memory unit='MiB'>{memory_mib}</memory>",
            f"  <currentMemory unit='MiB'>{memory_mib}</currentMemory>",
            f"  <vcpu placement='static'>{cores}</vcpu>",
            "  <os>",
            "    <type arch='x86_64' machine='q35'>hvm</type>",
            "    <loader readonly='yes' type='pflash'>/usr/share/OVMF/OVMF_CODE_4M.fd</loader>",
            f"    <nvram template='/usr/share/OVMF/OVMF_VARS_4M.fd'>{nvram_path}</nvram>",
            "  </os>",
            "  <features><acpi/><apic/></features>",
            "  <cpu mode='host-passthrough' check='none' migratable='on'/>",
            "  <clock offset='utc'>",
            "    <timer name='rtc' tickpolicy='catchup'/>",
            "    <timer name='pit' tickpolicy='delay'/>",
            "    <timer name='hpet' present='no'/>",
            "  </clock>",
            "  <on_poweroff>destroy</on_poweroff>",
            "  <on_reboot>restart</on_reboot>",
            "  <on_crash>destroy</on_crash>",
            "  <devices>",
            "    <emulator>/usr/bin/qemu-system-x86_64</emulator>",
            "    <disk type='file' device='disk'>",
            "      <driver name='qemu' type='qcow2' cache='none' discard='unmap'/>",
            f"      <source file='{disk_path}'/>",
            "      <target dev='vda' bus='virtio'/>",
            f"      <boot order='{disk_boot_order}'/>",
            "    </disk>",
        ]

        if ubuntu_iso:
            lines += [
                "    <disk type='file' device='cdrom'>",
                "      <driver name='qemu' type='raw'/>",
                f"      <source file='{ubuntu_iso}'/>",
                "      <target dev='sda' bus='sata'/>",
                "      <readonly/>",
                "      <boot order='1'/>",
                "    </disk>",
            ]

        if seed_iso:
            lines += [
                "    <disk type='file' device='cdrom'>",
                "      <driver name='qemu' type='raw'/>",
                f"      <source file='{seed_iso}'/>",
                "      <target dev='sdb' bus='sata'/>",
                "      <readonly/>",
                "    </disk>",
            ]

        lines += [
            f"    <interface type='network'>",
            f"      <source network='{network_name}'/>",
        ]
        if mac_address:
            lines += [
                f"      <mac address='{mac_address}'/>",
            ]
        rental_ip = config.get("beagle-rental-ip")
        if "beagle-rental" in str(config.get("tags", "")).split(";"):
            if not rental_ip or network_name != "beagle":
                raise RuntimeError("rental desktop requires a reserved address on the Beagle network")
            lines += [
                f"      <target dev='bgr{int(vmid)}'/>",
                "      <port isolated='yes'/>",
                "      <filterref filter='clean-traffic'>",
                f"        <parameter name='IP' value='{rental_ip}'/>",
                "      </filterref>",
            ]
        spice_listen = "127.0.0.1" if rental_ip else "0.0.0.0"
        lines += [
            f"      <model type='{net_model}'/>",
            "    </interface>",
            "    <controller type='usb' model='qemu-xhci' ports='15'/>",
            "    <serial type='pty'><target type='isa-serial' port='0'/></serial>",
            "    <console type='pty'><target type='serial' port='0'/></console>",
            "    <channel type='unix'>",
            "      <target type='virtio' name='org.qemu.guest_agent.0'/>",
            "    </channel>",
            "    <channel type='spicevmc'>",
            "      <target type='virtio' name='com.redhat.spice.0'/>",
            "    </channel>",
            "    <graphics type='vnc' port='-1' autoport='yes' listen='127.0.0.1'>",
            "      <listen type='address' address='127.0.0.1'/>",
            "    </graphics>",
            f"    <graphics type='spice' port='-1' autoport='yes' listen='{spice_listen}'>",
            f"      <listen type='address' address='{spice_listen}'/>",
            "    </graphics>",
            "    <video><model type='virtio' vram='65536' heads='1' primary='yes'/></video>",
            "    <sound model='ich9'><audio id='1'/></sound>",
            "    <audio id='1' type='spice'/>",
            "    <redirdev bus='usb' type='spicevmc'/>",
            "    <redirdev bus='usb' type='spicevmc'/>",
            "    <rng model='virtio'><backend model='random'>/dev/urandom</backend></rng>",
            "    <memballoon model='virtio'/>",
            "  </devices>",
        ]

        if kernel_path and initrd_path:
            lines += [
                "  <qemu:commandline>",
                f"    <qemu:arg value='-kernel'/>",
                f"    <qemu:arg value='{kernel_path}'/>",
                f"    <qemu:arg value='-initrd'/>",
                f"    <qemu:arg value='{initrd_path}'/>",
                f"    <qemu:arg value='-append'/>",
                f"    <qemu:arg value='{append_str}'/>",
                "  </qemu:commandline>",
            ]

        # libvirt AppArmor profiles do not include qemu:commandline kernel/initrd
        # paths; disable LSM labeling for this transient install domain only.
        if (kernel_path and initrd_path) or not config.get("beagle-rental-ip"):
            lines.append("  <seclabel type='none'/>")
        lines.append("</domain>")
        return "\n".join(lines)

    def _disk_volume_name(self, vmid: int, config: dict[str, Any]) -> str:
        allocation = str(config.get("beagle-rental-disk-id") or "")
        if allocation and not re.fullmatch(r"[a-f0-9]{32}", allocation):
            raise ValueError("invalid rental disk allocation")
        suffix = f"-{allocation}" if allocation else ""
        return f"{self._libvirt_domain_name(vmid)}{suffix}-disk.qcow2"

    def _ensure_libvirt_disk(self, vmid: int, config: dict[str, Any]) -> None:
        scsi0 = str(config.get("scsi0", "") or "")
        pool_name = "local"
        size_gb = 32
        if scsi0:
            pool_name, size_or_path = self._parse_storage_spec(scsi0)
            try:
                size_gb = int(size_or_path)
            except (ValueError, TypeError):
                size_gb = 32
        pool_name = self._resolve_disk_pool_name(pool_name)
        vol_name = self._disk_volume_name(vmid, config)
        try:
            self._run_virsh("vol-info", "--pool", pool_name, vol_name)
            return
        except Exception:
            pass
        self._run_virsh("vol-create-as", pool_name, vol_name, f"{size_gb}G", "--format", "qcow2")

    def _reserve_rental_ip(self, vmid: int, config: dict[str, Any]) -> str:
        # Only the hypervisor's DHCP reservation is authoritative. A guest with
        # root access cannot select a different tenant's source address.
        if self._resolve_network_name("beagle") != "beagle":
            raise RuntimeError("rental networking requires the Beagle libvirt network")
        mac = self._beagle_network_mac(vmid, config)
        first = vmid % 98
        for offset in range(98):
            network = ET.fromstring(self._run_virsh("net-dumpxml", "beagle"))
            if network.find("bridge[@name='virbr10']") is None:
                raise RuntimeError("rental networking requires the Beagle virbr10 bridge")
            subnet = network.find("ip[@address='192.168.123.1']")
            if subnet is None:
                raise RuntimeError("rental networking requires the Beagle IPv4 subnet")
            reservations = {h.get("ip"): h.get("mac", "").lower() for h in subnet.findall("dhcp/host")}
            existing = next((address for address, owner in reservations.items() if owner == mac), "")
            if existing:
                return existing
            address = f"192.168.123.{2 + ((first + offset) % 98)}"
            if address in reservations:
                continue
            host = ET.Element("host", mac=mac, name=self._libvirt_domain_name(vmid), ip=address)
            try:
                self._run_virsh("net-update", "beagle", "add-last", "ip-dhcp-host",
                                ET.tostring(host, encoding="unicode"), "--live", "--config")
                return address
            except RuntimeError:
                # A concurrent provisioning call may have reserved this address.
                refreshed = ET.fromstring(self._run_virsh("net-dumpxml", "beagle"))
                if not any(h.get("ip") == address for h in refreshed.findall("ip/dhcp/host")):
                    raise
        raise RuntimeError("Beagle rental address pool is full")

    def _provision_libvirt_vm(self, vmid: int) -> None:
        record = self._find_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, vmid)
        if "beagle-rental" in str(config.get("tags", "")).split(";"):
            config["beagle-rental-ip"] = self._reserve_rental_ip(vmid, config)
            self._write_vm_config(node, vmid, config)
            subprocess.run(["/usr/bin/systemctl", "--no-ask-password", "start", "beagle-rental-network.service"],
                           check=True, timeout=30)
        self._ensure_libvirt_disk(vmid, config)
        existing_uuid = self._libvirt_domain_uuid(vmid) if self._libvirt_domain_exists(vmid) else ""
        xml = self._generate_domain_xml(vmid, config, domain_uuid=existing_uuid)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".xml", delete=False, encoding="utf-8") as f:
            f.write(xml)
            tmp_path = f.name
        try:
            self._run_virsh("define", tmp_path)
        finally:
            os.unlink(tmp_path)

    def _libvirt_guest_ipv4(self, vmid: int) -> str:
        domain_name = self._libvirt_domain_name(vmid)
        try:
            out = self._run_virsh("domifaddr", domain_name, "--source", "agent")
        except Exception:
            try:
                out = self._run_virsh("domifaddr", domain_name, "--source", "lease")
            except Exception:
                return ""
        for line in out.splitlines():
            m = re.search(r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})/", line)
            if m:
                ip = m.group(1)
                if not ip.startswith("127.") and not ip.startswith("169.254."):
                    return ip
        return ""

    # ------------------------------------------------------------------

    def next_vmid(self) -> int:
        existing = [int(item.get("vmid", 0) or 0) for item in self._load_vms()]
        reserved = [offer[0] for offer in self.pending_migrations()]
        return max([99, *existing, *reserved]) + 1

    def list_storage_inventory(self) -> list[dict[str, Any]]:
        return self._load_storage()

    def list_nodes(self) -> list[dict[str, Any]]:
        return self._load_nodes()

    def list_bridges(self, node: str = "") -> list[dict[str, Any]]:
        bridges = self._load_bridges()
        if node:
            bridges = [b for b in bridges if b.get("node") == node]
        return bridges

    def get_guest_network_interfaces(
        self,
        vmid: int,
        *,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        del timeout_seconds
        if self._libvirt_enabled() and self._libvirt_domain_exists(vmid):
            ip = self._libvirt_guest_ipv4(vmid)
            if ip:
                ifaces = [
                    {
                        "name": "eth0",
                        "ip-addresses": [
                            {"ip-address-type": "ipv4", "ip-address": ip, "prefix": 24}
                        ],
                    }
                ]
                self._write_guest_interfaces(vmid, ifaces)
                return ifaces
        return self._read_guest_interfaces(vmid)

    def list_vms(
        self,
        *,
        refresh: bool = False,
        cache_key: str = "",
        cache_ttl_seconds: float = 0,
        vm_summary_factory: Callable[[dict[str, Any]], Any] | None = None,
    ) -> list[Any]:
        cached = None if refresh else self._get_cached(cache_key, cache_ttl_seconds)
        if isinstance(cached, list):
            return cached
        payload: list[Any] = []
        for item in self._load_vms():
            payload.append(vm_summary_factory(item) if vm_summary_factory is not None else item)
        return self._put_cached(cache_key, payload)

    def get_vm_config(
        self,
        node: str,
        vmid: int,
        *,
        cache_key: str = "",
        cache_ttl_seconds: float = 0,
    ) -> dict[str, Any]:
        cached = self._get_cached(cache_key, cache_ttl_seconds)
        if isinstance(cached, dict):
            return cached
        target_node = str(node or "").strip()
        record = self._find_vm(vmid)
        if not target_node and record is not None:
            target_node = str(record.get("node") or "").strip()
        payload = self._read_vm_config(target_node, vmid) if target_node else {}
        if not isinstance(payload, dict):
            payload = {}
        if record is not None:
            payload.setdefault("name", record.get("name") or f"vm-{int(vmid)}")
            payload.setdefault("tags", record.get("tags") or "")
            payload.setdefault("description", "")
            payload.setdefault("vmid", int(vmid))
            payload.setdefault("node", record.get("node") or target_node)
            payload.setdefault("ostype", "l26")
        return self._put_cached(cache_key, payload)

    def create_vm(
        self,
        vmid: int,
        options: Mapping[str, Any] | Iterable[tuple[str, Any]],
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        with self.registration_lock(vmid):
            if self._incoming_path(vmid).exists():
                raise RuntimeError(f"VM {vmid} is reserved for an incoming migration")
            return self._create_vm_record(vmid, self._option_dict(options))

    def _create_vm_record(self, vmid: int, normalized: dict[str, Any]) -> str:
        if self._find_vm(vmid) is not None:
            raise RuntimeError(f"VM {int(vmid)} already exists in beagle provider state")
        node = str(normalized.get("node") or self._default_node_name).strip() or self._default_node_name
        name = str(normalized.get("name") or f"vm-{int(vmid)}").strip() or f"vm-{int(vmid)}"
        tags = str(normalized.get("tags") or "").strip()
        status = str(normalized.get("status") or "stopped").strip() or "stopped"
        config = {
            **normalized,
            "vmid": int(vmid),
            "node": node,
            "name": name,
            "tags": tags,
            "description": str(normalized.get("description") or ""),
        }
        if "beagle-rental" in tags.split(";"):
            config["beagle-rental-disk-id"] = uuid.uuid4().hex
        self._write_vm_config(node, vmid, config)
        guest_interfaces = normalized.get("guest_interfaces")
        if isinstance(guest_interfaces, list):
            self._write_guest_interfaces(vmid, guest_interfaces)
        self._replace_vm(
            {
                "vmid": int(vmid),
                "node": node,
                "name": name,
                "status": status,
                "tags": tags,
            },
            create=True,
        )
        return f"created beagle skeleton vm {int(vmid)} on {node}"

    @_local_vm_operation
    def set_vm_options(
        self,
        vmid: int,
        options: Mapping[str, Any] | Iterable[tuple[str, Any]],
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        normalized = self._option_dict(options)
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, vmid)
        config.update(normalized)
        if "name" in normalized:
            record["name"] = str(normalized.get("name") or record["name"]).strip() or record["name"]
            config["name"] = record["name"]
        if "tags" in normalized:
            record["tags"] = str(normalized.get("tags") or "").strip()
        if "status" in normalized:
            record["status"] = str(normalized.get("status") or record["status"]).strip() or record["status"]
        if "guest_interfaces" in normalized and isinstance(normalized["guest_interfaces"], list):
            self._write_guest_interfaces(vmid, normalized["guest_interfaces"])
        self._write_vm_config(node, vmid, config)
        self._replace_vm(record)
        return f"updated beagle skeleton vm {int(vmid)} options"

    @_local_vm_operation
    def delete_vm_options(
        self,
        vmid: int,
        option_names: Iterable[str],
        *,
        timeout: float | None | object = None,
    ) -> None:
        del timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, vmid)
        for name in option_names:
            normalized_name = str(name or "").strip()
            if not normalized_name:
                continue
            config.pop(normalized_name, None)
            config.pop(normalized_name.replace("-", "_"), None)
        self._write_vm_config(node, vmid, config)

    @_local_vm_operation
    def delete_vm(
        self,
        vmid: int,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        target_vmid = int(vmid)
        record = self._find_local_vm(target_vmid)
        if record is None:
            raise RuntimeError(f"VM {target_vmid} not found in beagle provider state")
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, target_vmid)
        rental = bool(config.get("beagle-rental-disk-id"))
        active = self._storage_backend_active(config)
        if active:
            domain_name = self._libvirt_domain_name(target_vmid)
            if self._libvirt_domain_exists(target_vmid):
                try:
                    self._run_virsh("destroy", domain_name)
                except RuntimeError:
                    if rental and self._libvirt_domain_running(target_vmid) is not False:
                        raise
                # Inactive libvirt domains with snapshots cannot be undefined
                # until their metadata is removed. Keep shared CDs intact.
                options = ("--nvram", "--snapshots-metadata")
                if not rental:
                    options += ("--remove-all-storage",)
                try:
                    self._run_virsh("undefine", domain_name, *options)
                except RuntimeError:
                    if self._libvirt_domain_exists(target_vmid):
                        raise
            if rental:
                # The installation CD may be shared. Remove only this allocation's volume.
                pool, _ = self._parse_storage_spec(str(config.get("scsi0") or "local:32"))
                pool = self._resolve_disk_pool_name(pool)
                volume = self._disk_volume_name(target_vmid, config)
                listing = self._run_virsh("vol-list", "--pool", pool)
                if any(row.split(maxsplit=1)[:1] == [volume] for row in listing.splitlines()):
                    self._run_virsh("vol-delete", "--pool", pool, volume)

        if active and config.get("beagle-rental-ip"):
            network = ET.fromstring(self._run_virsh("net-dumpxml", "beagle"))
            mac = self._beagle_network_mac(target_vmid, config)
            for entry in network.findall("ip/dhcp/host"):
                if entry.get("mac", "").lower() == mac and entry.get("ip") == config["beagle-rental-ip"]:
                    self._run_virsh("net-update", "beagle", "delete", "ip-dhcp-host",
                                    ET.tostring(entry, encoding="unicode"), "--live", "--config")
                    break

        self._update_vm_inventory(target_vmid, None)

        self._vm_config_path(node, target_vmid).unlink(missing_ok=True)
        self._guest_interfaces_path(target_vmid).unlink(missing_ok=True)
        self._scheduled_restart_path(target_vmid).unlink(missing_ok=True)
        shutil.rmtree(self._guest_exec_dir() / str(target_vmid), ignore_errors=True)

        return f"deleted beagle vm {target_vmid}"

    @_local_vm_operation
    def set_vm_description(
        self,
        vmid: int,
        description: str,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, vmid)
        config["description"] = str(description or "")
        self._write_vm_config(node, vmid, config)
        return f"updated beagle skeleton vm {int(vmid)} description"

    def set_vm_boot_order(
        self,
        vmid: int,
        order: str,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        return self.set_vm_options(vmid, {"boot": str(order or "")})

    @staticmethod
    def _beagle_reservation_ip_for_vmid(vmid: int) -> str:
        # Deterministic address inside the static band 192.168.123.2-99, which
        # sits OUTSIDE the dynamic DHCP range (.100-.254), so a pinned VM can
        # never collide with a dynamically allocated lease.
        octet = 2 + (int(vmid) % 98)
        return f"192.168.123.{octet}"

    def _beagle_network_mac(self, vmid: int, config: dict[str, Any] | None = None) -> str:
        if config is not None:
            net0 = str(config.get("net0", "") or "")
            match = re.search(r"macaddr=([0-9A-Fa-f:]{17})", net0)
            if match:
                return match.group(1).lower()
        value = int(vmid) & 0xFFFFFF
        return "52:54:00:%02x:%02x:%02x" % (
            (value >> 16) & 0xFF,
            (value >> 8) & 0xFF,
            value & 0xFF,
        )

    def _beagle_existing_reservation_ip(self, mac: str) -> str:
        try:
            xml = self._run_virsh("net-dumpxml", "beagle")
        except Exception:
            return ""
        mac_lower = str(mac or "").lower()
        for host in re.findall(r"<host\b[^>]*/?>", xml):
            mac_match = re.search(r"mac=([\x27\"])([^\x27\"]+)\1", host)
            ip_match = re.search(r"ip=([\x27\"])([^\x27\"]+)\1", host)
            if mac_match and ip_match and mac_match.group(2).lower() == mac_lower:
                return ip_match.group(2)
        return ""

    def _ensure_beagle_dhcp_reservation(self, vmid: int) -> str:
        """Pin a beagle VM to a stable DHCP IP so its LAN stream address does not
        drift across reboots. A dynamic lease change would otherwise silently
        break thin clients that target the VM by its previous address. Returns
        the reserved IP, or an empty string when no reservation is applicable."""
        if not self._libvirt_enabled():
            return ""
        if not self._libvirt_network_exists("beagle"):
            return ""
        config: dict[str, Any] = {}
        record = self._find_local_vm(vmid)
        if record is not None:
            node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
            try:
                config = self.get_vm_config(node, vmid)
            except Exception:
                config = {}
        net0 = str(config.get("net0", "") or "")
        bridge_match = re.search(r"bridge=([^\s,]+)", net0)
        if bridge_match:
            try:
                if self._resolve_network_name(bridge_match.group(1)) != "beagle":
                    return ""
            except Exception:
                return ""
        mac = self._beagle_network_mac(vmid, config)
        existing = self._beagle_existing_reservation_ip(mac)
        if existing:
            return existing
        # Prefer the VM current lease so already-enrolled clients stay valid;
        # fall back to a deterministic static-band address for fresh VMs.
        ip = ""
        try:
            lease_ip = self._libvirt_guest_ipv4(vmid)
        except Exception:
            lease_ip = ""
        if lease_ip.startswith("192.168.123."):
            ip = lease_ip
        if not ip:
            ip = self._beagle_reservation_ip_for_vmid(vmid)
        host_xml = "<host mac=\x27%s\x27 name=\x27%s\x27 ip=\x27%s\x27/>" % (
            mac,
            self._libvirt_domain_name(vmid),
            ip,
        )
        for scope in (("--live", "--config"), ("--config",)):
            try:
                self._run_virsh("net-update", "beagle", "add-last", "ip-dhcp-host", host_xml, *scope)
                return ip
            except Exception:
                continue
        return ip

    @_local_vm_operation
    def start_vm(
        self,
        vmid: int,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        if self._libvirt_enabled():
            domain_name = self._libvirt_domain_name(vmid)
            try:
                state = self._run_virsh("domstate", domain_name).strip().lower()
            except Exception:
                state = ""
            if "running" in state:
                record["status"] = "running"
                self._replace_vm(record)
                return f"started beagle vm {int(vmid)}"

            # Keep libvirt XML aligned with the latest provider config (boot order,
            # installer media cleanup, qemu args) before every start.
            self._provision_libvirt_vm(vmid)
            try:
                self._ensure_beagle_dhcp_reservation(vmid)
            except Exception:
                pass
            try:
                self._run_virsh("start", domain_name)
            except RuntimeError as exc:
                error_text = str(exc)
                if "domain is already active" in error_text.lower():
                    record["status"] = "running"
                    self._replace_vm(record)
                    return f"started beagle vm {int(vmid)}"
                if self._recover_qcow2_write_lock(str(exc)):
                    self._run_virsh("start", domain_name)
                else:
                    raise
        record["status"] = "running"
        self._replace_vm(record)
        return f"started beagle vm {int(vmid)}"

    @_local_vm_operation
    def reboot_vm(
        self,
        vmid: int,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        if self._libvirt_enabled() and self._libvirt_domain_exists(vmid):
            self._run_virsh("reboot", self._libvirt_domain_name(vmid))
        record["status"] = "running"
        self._replace_vm(record)
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, vmid)
        config["last_reboot_at"] = int(time.time())
        self._write_vm_config(node, vmid, config)
        return f"rebooted beagle vm {int(vmid)}"

    @_local_vm_operation
    def stop_vm(
        self,
        vmid: int,
        *,
        skiplock: bool = False,
        timeout: float | None | object = None,
    ) -> str:
        del skiplock, timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        if self._libvirt_enabled() and self._libvirt_domain_exists(vmid):
            try:
                self._run_virsh("destroy", self._libvirt_domain_name(vmid))
            except Exception:
                pass
        record["status"] = "stopped"
        self._replace_vm(record)
        return f"stopped beagle vm {int(vmid)}"

    @_local_vm_operation
    def resume_vm(
        self,
        vmid: int,
        *,
        timeout: float | None | object = None,
    ) -> str:
        """Resume a paused/suspended VM. Handles the case where QEMU -S flag leaves VMs paused."""
        del timeout
        record = self._find_local_vm(vmid)
        if record is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        if self._libvirt_enabled() and self._libvirt_domain_exists(vmid):
            domain_name = self._libvirt_domain_name(vmid)
            try:
                # Check domain state; if paused, resume it
                state = self._run_virsh("domstate", domain_name).strip().lower()
                if "paused" in state or "suspended" in state:
                    self._run_virsh("resume", domain_name)
            except Exception:
                # Ignore if VM is not paused or doesn't exist
                pass
        return f"resumed beagle vm {int(vmid)}"

    @_local_vm_operation
    def guest_exec_bash(
        self,
        vmid: int,
        command: str,
        *,
        timeout_seconds: int | None = None,
        request_timeout: float | None = None,
    ) -> dict[str, Any]:
        del request_timeout
        target_vmid = int(vmid)
        if self._find_local_vm(target_vmid) is None:
            raise RuntimeError(f"VM {target_vmid} not found in beagle provider state")

        if self._libvirt_enabled():
            request = {
                "execute": "guest-exec",
                "arguments": {
                    "path": "/bin/bash",
                    "arg": ["-lc", str(command or "")],
                    "capture-output": True,
                },
            }
            try:
                response = self._run_virsh(
                    "qemu-agent-command",
                    self._libvirt_domain_name(target_vmid),
                    json.dumps(request),
                    input_data=None,
                )
                payload = json.loads(response or "{}")
                result = payload.get("return") if isinstance(payload, dict) else None
                if isinstance(result, dict) and result.get("pid") is not None:
                    return {"pid": int(result.get("pid") or 0)}
            except Exception:
                pass

        del timeout_seconds
        pid = self._next_counter(f"guest-exec-{target_vmid}")
        status_payload = {
            "exited": True,
            "exitcode": 0,
            "out-data": "",
            "err-data": "",
            "provider": "beagle",
            "command": str(command or ""),
            "pid": pid,
            "vmid": target_vmid,
        }
        self._write_json_file(self._guest_exec_status_path(target_vmid, pid), status_payload)
        return {"pid": pid}

    def guest_exec_status(
        self,
        vmid: int,
        pid: int,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        target_vmid = int(vmid)
        if self._libvirt_enabled() and self._libvirt_domain_exists(target_vmid):
            request = {
                "execute": "guest-exec-status",
                "arguments": {"pid": int(pid)},
            }
            try:
                response = self._run_virsh(
                    "qemu-agent-command",
                    self._libvirt_domain_name(target_vmid),
                    json.dumps(request),
                    input_data=None,
                )
                payload = json.loads(response or "{}")
                result = payload.get("return") if isinstance(payload, dict) else None
                if isinstance(result, dict):
                    return result
            except Exception:
                pass

        del timeout
        payload = self._read_json_file(self._guest_exec_status_path(target_vmid, pid), {})
        return payload if isinstance(payload, dict) else {}

    def guest_exec_script_text(
        self,
        vmid: int,
        script: str,
        *,
        poll_attempts: int = 300,
        poll_interval_seconds: float = 2.0,
    ) -> tuple[int, str, str]:
        payload = self.guest_exec_bash(vmid, script)
        pid = int(payload.get("pid") or 0)
        if pid <= 0:
            return 1, "", "guest exec did not return a pid"

        last_status: dict[str, Any] = {}
        attempts = max(int(poll_attempts or 0), 1)
        interval = max(float(poll_interval_seconds or 0), 0.0)
        for _attempt in range(attempts):
            last_status = self.guest_exec_status(vmid, pid)
            if bool(last_status.get("exited")):
                break
            if interval > 0:
                time.sleep(interval)
        else:
            return 124, "", "guest exec timed out"

        exitcode = int(last_status.get("exitcode") or 0)

        def _decode(value: Any) -> str:
            text = str(value or "")
            if not text:
                return ""
            try:
                return base64.b64decode(text.encode("ascii"), validate=True).decode("utf-8", errors="replace")
            except Exception:
                return text

        return exitcode, _decode(last_status.get("out-data")), _decode(last_status.get("err-data"))

    @_local_vm_operation
    def schedule_vm_restart_after_stop(
        self,
        vmid: int,
        *,
        wait_timeout_seconds: int,
    ) -> int:
        if self._find_local_vm(vmid) is None:
            raise RuntimeError(f"VM {int(vmid)} not found in beagle provider state")
        pid = self._next_counter(f"scheduled-restart-{int(vmid)}")
        self._write_json_file(
            self._scheduled_restart_path(vmid),
            {
                "pid": pid,
                "vmid": int(vmid),
                "provider": "beagle",
                "wait_timeout_seconds": int(wait_timeout_seconds),
                "scheduled_at": int(time.time()),
            },
        )
        return pid

    def _storage_backend_active(self, config: dict[str, Any]) -> bool:
        active = self._libvirt_enabled()
        if not active and config.get("beagle-rental-disk-id"):
            raise RuntimeError("libvirt is unavailable for this VM allocation")
        return active

    def _snapshot_domain_available(self, vmid: int, config: dict[str, Any]) -> bool:
        if not self._storage_backend_active(config):
            return False
        if not self._libvirt_domain_exists(vmid):
            raise RuntimeError(f"libvirt domain for VM {vmid} not found")
        return True

    @_local_vm_operation
    def snapshot_vm(
        self,
        vmid: int,
        snapshot_name: str,
        *,
        description: str = "",
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        target_vmid = int(vmid)
        record = self._find_local_vm(target_vmid)
        if record is None:
            raise RuntimeError(f"VM {target_vmid} not found in beagle provider state")
        snap_name = str(snapshot_name or "").strip() or f"snap-{int(time.time())}"
        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, target_vmid)
        snapshot = {
            "name": snap_name,
            "description": str(description or ""),
            "created_at": int(time.time()),
            "provider": "beagle",
        }
        if self._snapshot_domain_available(target_vmid, config):
            args = ["snapshot-create-as", self._libvirt_domain_name(target_vmid), snap_name]
            desc = str(description or "").strip()
            if desc:
                args.extend(["--description", desc])
            args.append("--atomic")
            try:
                self._run_virsh(*args)
            except RuntimeError as exc:
                # UEFI/pflash VMs don't support internal snapshots — fall back to
                # disk-only (external) snapshot which works regardless of firmware.
                if "pflash" in str(exc) or "not supported" in str(exc).lower():
                    disk_args = [
                        "snapshot-create-as",
                        self._libvirt_domain_name(target_vmid),
                        snap_name,
                        "--disk-only",
                        "--atomic",
                    ]
                    if desc:
                        disk_args.extend(["--description", desc])
                    self._run_virsh(*disk_args)
                    snapshot["snapshot_type"] = "disk-only"
                else:
                    raise

        # Never publish a restore point before libvirt has committed it.
        snapshots = config.get("_snapshots")
        config["_snapshots"] = [*snapshots, snapshot] if isinstance(snapshots, list) else [snapshot]
        self._write_vm_config(node, target_vmid, config)
        return f"created snapshot {snap_name} for beagle vm {target_vmid}"

    @_local_vm_operation
    def delete_vm_snapshot(
        self,
        vmid: int,
        snapshot_name: str,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        target_vmid = int(vmid)
        record = self._find_local_vm(target_vmid)
        if record is None:
            raise RuntimeError(f"VM {target_vmid} not found in beagle provider state")

        snap_name = str(snapshot_name or "").strip()
        if not snap_name:
            raise RuntimeError("snapshot_name is required")

        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, target_vmid)
        snapshots = config.get("_snapshots")
        updated_snapshots: list[dict[str, Any]] = []
        found = False
        if isinstance(snapshots, list):
            for item in snapshots:
                if not isinstance(item, dict):
                    continue
                if str(item.get("name") or "").strip() == snap_name:
                    found = True
                    continue
                updated_snapshots.append(dict(item))

        if self._snapshot_domain_available(target_vmid, config):
            # --metadata would forget a snapshot while leaving it in qcow2.
            # Keep our record until the hypervisor confirms deletion.
            self._run_virsh("snapshot-delete", self._libvirt_domain_name(target_vmid), snap_name)
        elif not found:
            raise RuntimeError(f"snapshot {snap_name!r} not found for VM {target_vmid}")

        config["_snapshots"] = updated_snapshots
        self._write_vm_config(node, target_vmid, config)
        return f"deleted snapshot {snap_name} for beagle vm {target_vmid}"

    @_local_vm_operation
    def reset_vm_to_snapshot(
        self,
        vmid: int,
        snapshot_name: str,
        *,
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        target_vmid = int(vmid)
        record = self._find_local_vm(target_vmid)
        if record is None:
            raise RuntimeError(f"VM {target_vmid} not found in beagle provider state")

        snap_name = str(snapshot_name or "").strip()
        if not snap_name:
            raise RuntimeError("snapshot_name is required")

        node = str(record.get("node") or self._default_node_name).strip() or self._default_node_name
        config = self.get_vm_config(node, target_vmid)
        snapshots = config.get("_snapshots")
        known_snapshots = {
            str(item.get("name") or "").strip()
            for item in (snapshots or [])
            if isinstance(item, dict)
        }

        if self._snapshot_domain_available(target_vmid, config):
            if str(record.get("status") or "").strip().lower() == "running":
                try:
                    self._run_virsh("destroy", self._libvirt_domain_name(target_vmid))
                except Exception:
                    pass
            self._run_virsh(
                "snapshot-revert",
                self._libvirt_domain_name(target_vmid),
                snap_name,
                "--force",
            )
        elif snap_name not in known_snapshots:
            raise RuntimeError(f"snapshot {snap_name!r} not found for VM {target_vmid}")

        record["status"] = "stopped"
        self._replace_vm(record)
        return f"reset beagle vm {target_vmid} to snapshot {snap_name}"

    @_local_vm_operation
    def clone_vm(
        self,
        source_vmid: int,
        target_vmid: int,
        *,
        name: str = "",
        timeout: float | None | object = None,
    ) -> str:
        del timeout
        src_vmid = int(source_vmid)
        dst_vmid = int(target_vmid)
        source_record = self._find_local_vm(src_vmid)
        if source_record is None:
            raise RuntimeError(f"VM {src_vmid} not found in beagle provider state")
        if self._find_vm(dst_vmid) is not None:
            raise RuntimeError(f"VM {dst_vmid} already exists in beagle provider state")

        node = str(source_record.get("node") or self._default_node_name).strip() or self._default_node_name
        source_config = self.get_vm_config(node, src_vmid)
        if "beagle-rental" in str(source_config.get("tags", "")).split(";"):
            raise ValueError("a new rental requires provisioning with its own desktop and device credentials")
        clone_config = dict(source_config)
        clone_config["vmid"] = dst_vmid
        clone_config["node"] = node
        clone_config["name"] = str(name or f"{source_record.get('name', f'vm-{src_vmid}')}-clone").strip()
        clone_config["status"] = "stopped"
        clone_config.pop("last_reboot_at", None)

        self.create_vm(dst_vmid, clone_config)
        interfaces = self._read_guest_interfaces(src_vmid)
        if isinstance(interfaces, list) and interfaces:
            self._write_guest_interfaces(dst_vmid, interfaces)

        if self._libvirt_enabled() and self._libvirt_domain_exists(src_vmid):
            source_scsi = str(source_config.get("scsi0") or "")
            preferred_pool, _ = self._parse_storage_spec(source_scsi) if source_scsi else ("local", "")
            pool_name = self._resolve_disk_pool_name(preferred_pool)
            src_vol = f"{self._libvirt_domain_name(src_vmid)}-disk.qcow2"
            dst_vol = f"{self._libvirt_domain_name(dst_vmid)}-disk.qcow2"
            try:
                self._run_virsh("vol-clone", "--pool", pool_name, src_vol, dst_vol)
            except Exception:
                self._ensure_libvirt_disk(dst_vmid, clone_config)
            self._provision_libvirt_vm(dst_vmid)

        return f"cloned beagle vm {src_vmid} to {dst_vmid}"

    def get_console_proxy(
        self,
        vmid: int,
        *,
        token: str = "",
        timeout: float | None | object = None,
    ) -> dict[str, Any]:
        del timeout
        target_vmid = int(vmid)
        if self._find_local_vm(target_vmid) is None:
            raise RuntimeError(f"VM {target_vmid} not found in beagle provider state")

        response: dict[str, Any] = {
            "provider": "beagle",
            "vmid": target_vmid,
            "available": False,
            "scheme": "vnc",
            "host": "127.0.0.1",
            "port": 0,
            "token": str(token or f"vm-{target_vmid}"),
        }

        if not self._libvirt_enabled() or not self._libvirt_domain_exists(target_vmid):
            return response

        display = self._run_virsh("vncdisplay", self._libvirt_domain_name(target_vmid)).strip()
        port = 0
        if display.startswith(":") and display[1:].isdigit():
            port = 5900 + int(display[1:])
        elif ":" in display:
            tail = display.rsplit(":", 1)[-1]
            if tail.isdigit():
                port = 5900 + int(tail)

        if port > 0:
            response["available"] = True
            response["port"] = int(port)
        return response

    def get_guest_ipv4(
        self,
        vmid: int,
        *,
        cache_key: str = "",
        cache_ttl_seconds: float = 0,
        enable_lookup: bool = True,
        timeout_seconds: float | None = None,
    ) -> str:
        del enable_lookup, timeout_seconds
        cached = self._get_cached(cache_key, cache_ttl_seconds)
        if isinstance(cached, str):
            return cached
        ipv4 = self._first_guest_ipv4_from_interfaces(self.get_guest_network_interfaces(vmid))
        return str(self._put_cached(cache_key, ipv4))
