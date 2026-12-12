"""BeagleOS Backup Service — policies, scheduling, BackupTarget integration,
restore, single-file-restore, and cross-site replication.

Plan 16 coverage:
  Schritt 2 — Backup-Service with scheduling (original implementation)
  Schritt 3 — BackupTarget protocol integration (local / NFS / S3)
  Schritt 4 — Live-Restore (restore_snapshot)
  Schritt 5 — Single-File-Restore (list_snapshot_files / read_snapshot_file)
  Schritt 6 — Cross-Site-Replication (replicate_to_remote)
"""
from __future__ import annotations

import json
import fcntl
import os
import xml.etree.ElementTree as ET
import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, BinaryIO, Callable
from uuid import uuid4

from core.persistence.json_state_store import JsonStateStore


class BackupService:
    _replication_dir = Path("/var/backups/beagle/replicated")

    def __init__(
        self,
        *,
        state_file: Path,
        utcnow: Callable[[], str],
    ) -> None:
        self._state_file = Path(state_file)
        self._utcnow = utcnow
        self._store = JsonStateStore(
            self._state_file,
            default_factory=lambda: {"pool_policies": {}, "vm_policies": {}, "jobs": [], "replication": {}},
        )

    def _default_policy(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "schedule": "daily",
            "retention_days": 7,
            # target_type: "local" | "nfs" | "s3"
            "target_type": "local",
            "target_path": "/var/backups/beagle",
            # incremental: use tar --listed-incremental for level-1 backups after first full
            "incremental": False,
            # NFS
            "nfs_mount_point": "",
            # S3
            "s3_bucket": "",
            "s3_prefix": "beagle-backup/",
            "s3_endpoint_url": "",
            "s3_access_key": "",
            "s3_secret_key": "",
            "s3_encryption_key": "",
            # meta
            "last_backup": "",
        }

    def _load(self) -> dict[str, Any]:
        return self._normalize_state(self._store.load())

    @staticmethod
    def _normalize_state(raw: dict[str, Any]) -> dict[str, Any]:
        state = raw if isinstance(raw, dict) else {}
        for field in ("pool_policies", "vm_policies", "replication"):
            if not isinstance(state.get(field), dict):
                state[field] = {}
        if not isinstance(state.get("jobs"), list):
            state["jobs"] = []
        return state

    def _update(self, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        def apply(state):
            change(self._normalize_state(state))

        return self._store.update(apply)

    def _save(self, state: dict[str, Any]) -> None:
        self._store.save(state)

    @staticmethod
    def _normalize_schedule(value: Any) -> str:
        schedule = str(value or "daily").strip().lower()
        if schedule not in {"hourly", "daily", "weekly"}:
            return "daily"
        return schedule

    @staticmethod
    def _normalize_retention_days(value: Any) -> int:
        try:
            days = int(value)
        except Exception:
            days = 7
        return max(1, min(days, 3650))

    @staticmethod
    def _normalize_target_path(value: Any) -> str:
        text = str(value or "").strip() or "/var/backups/beagle"
        if not text.startswith("/"):
            return "/var/backups/beagle"
        if ".." in text:
            return "/var/backups/beagle"
        return text[:512]

    @staticmethod
    def _normalize_target_type(value: Any) -> str:
        t = str(value or "local").strip().lower()
        return t if t in {"local", "nfs", "s3"} else "local"

    def _sanitize_policy(self, payload: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
        source = payload if isinstance(payload, dict) else {}
        policy = dict(current)
        if "enabled" in source:
            policy["enabled"] = bool(source.get("enabled"))
        if "schedule" in source:
            policy["schedule"] = self._normalize_schedule(source.get("schedule"))
        if "retention_days" in source:
            policy["retention_days"] = self._normalize_retention_days(source.get("retention_days"))
        if "target_path" in source:
            policy["target_path"] = self._normalize_target_path(source.get("target_path"))
        if "target_type" in source:
            policy["target_type"] = self._normalize_target_type(source.get("target_type"))
        # NFS
        if "nfs_mount_point" in source:
            mp = str(source.get("nfs_mount_point") or "").strip()
            policy["nfs_mount_point"] = mp[:512] if mp.startswith("/") else ""
        # S3 — store as-is (validated server-side when target is used)
        for s3_field in ("s3_bucket", "s3_prefix", "s3_endpoint_url", "s3_access_key", "s3_secret_key", "s3_encryption_key"):
            if s3_field in source:
                policy[s3_field] = str(source.get(s3_field) or "").strip()[:1024]
        if "incremental" in source:
            policy["incremental"] = bool(source.get("incremental"))
        # Preserve last_backup from source first (for GET reads), fall back to
        # current (for UPDATE where user payload does not include last_backup).
        policy["last_backup"] = str(
            source.get("last_backup") or current.get("last_backup") or ""
        )
        return policy

    def get_pool_policy(self, pool_id: str) -> dict[str, Any]:
        state = self._load()
        key = str(pool_id or "").strip()
        if not key:
            raise ValueError("pool_id is required")
        policy = state["pool_policies"].get(key)
        if not isinstance(policy, dict):
            policy = self._default_policy()
        return {"pool_id": key, **self._sanitize_policy(policy, self._default_policy())}

    def update_pool_policy(self, pool_id: str, payload: dict[str, Any] | None) -> dict[str, Any]:
        key = str(pool_id or "").strip()
        if not key:
            raise ValueError("pool_id is required")
        self._update_policy("pool_policies", key, payload)
        return self.get_pool_policy(key)

    def _update_policy(self, field: str, key: str, payload: dict[str, Any] | None) -> None:
        def update(state):
            policies = state[field]
            current = policies.get(key)
            if not isinstance(current, dict):
                current = self._default_policy()
            policies[key] = self._sanitize_policy(payload, current)

        self._update(update)

    def get_vm_policy(self, vmid: int) -> dict[str, Any]:
        state = self._load()
        key = str(int(vmid))
        policy = state["vm_policies"].get(key)
        if not isinstance(policy, dict):
            policy = self._default_policy()
        return {"vmid": int(vmid), **self._sanitize_policy(policy, self._default_policy())}

    def update_vm_policy(self, vmid: int, payload: dict[str, Any] | None) -> dict[str, Any]:
        self._update_policy("vm_policies", str(int(vmid)), payload)
        return self.get_vm_policy(vmid)

    def list_jobs(self, *, scope_type: str = "", scope_id: str = "") -> list[dict[str, Any]]:
        state = self._load()
        jobs: list[dict[str, Any]] = []
        for item in state.get("jobs", []):
            if not isinstance(item, dict):
                continue
            if scope_type and str(item.get("scope_type") or "") != scope_type:
                continue
            if scope_id and str(item.get("scope_id") or "") != scope_id:
                continue
            jobs.append(dict(item))
        jobs.sort(key=lambda value: str(value.get("created_at") or ""), reverse=True)
        return jobs[:100]

    def _find_job(self, job_id: str) -> dict[str, Any] | None:
        state = self._load()
        for job in state.get("jobs", []):
            if isinstance(job, dict) and str(job.get("job_id") or "") == str(job_id):
                return dict(job)
        return None

    def _find_policy_for_job(self, job: dict[str, Any]) -> dict[str, Any]:
        scope_type = str(job.get("scope_type") or "").lower()
        scope_id = str(job.get("scope_id") or "")
        if scope_type == "pool":
            return self.get_pool_policy(scope_id)
        vmid = int(scope_id) if scope_id.isdigit() else 0
        return self.get_vm_policy(vmid)

    # ------------------------------------------------------------------
    # BackupTarget integration (Schritt 3)
    # ------------------------------------------------------------------

    def _get_target(self, policy: dict[str, Any]) -> Any:
        """Resolve a BackupTarget from policy fields."""
        from core.backup_target import make_target  # noqa: PLC0415

        target_type = self._normalize_target_type(policy.get("target_type"))
        if target_type == "nfs":
            return make_target({"type": "nfs", "mount_point": str(policy.get("nfs_mount_point") or "/mnt/beagle-backup")})
        if target_type == "s3":
            return make_target(
                {
                    "type": "s3",
                    "bucket": str(policy.get("s3_bucket") or ""),
                    "prefix": str(policy.get("s3_prefix") or "beagle-backup/"),
                    "endpoint_url": policy.get("s3_endpoint_url") or None,
                    "access_key": policy.get("s3_access_key") or None,
                    "secret_key": policy.get("s3_secret_key") or None,
                    "encryption_key": policy.get("s3_encryption_key") or None,
                }
            )
        return make_target({"type": "local", "path": self._normalize_target_path(policy.get("target_path"))})

    def list_snapshots(self, *, scope_type: str = "", scope_id: str = "") -> list[dict[str, Any]]:
        """List snapshots from BackupTargets of all matching policies."""
        state = self._load()
        results: list[dict[str, Any]] = []
        for kind, policy_key in (("pool", "pool_policies"), ("vm", "vm_policies")):
            if scope_type and scope_type != kind:
                continue
            for sid, policy in (state.get(policy_key) or {}).items():
                if scope_id and sid != scope_id:
                    continue
                if not isinstance(policy, dict):
                    continue
                prefix = f"beagle-backup-{kind}-{sid}-"
                try:
                    snaps = self._get_target(policy).list_snapshots(prefix=prefix)
                    for s in snaps:
                        s["scope_type"] = kind
                        s["scope_id"] = sid
                    results.extend(snaps)
                except Exception as exc:  # noqa: BLE001
                    results.append({"scope_type": kind, "scope_id": sid, "error": str(exc)})
        return results

    @staticmethod
    def _schedule_due(last_backup: str, schedule: str, now_iso: str) -> bool:
        if not last_backup:
            return True
        if schedule == "hourly":
            return now_iso[:13] != last_backup[:13]
        if schedule == "weekly":
            return now_iso[:10] != last_backup[:10] and now_iso[:10] > last_backup[:10]
        return now_iso[:10] != last_backup[:10]

    def _run_backup_archive(
        self,
        *,
        scope_type: str,
        scope_id: str,
        target_path: str,
        incremental: bool = False,
    ) -> str:
        destination = Path(target_path)
        destination.mkdir(parents=True, exist_ok=True)
        prefix = f"beagle-backup-{scope_type}-{scope_id}"
        manifest = self._build_backup_manifest(scope_type=scope_type, scope_id=scope_id)
        if not manifest:
            raise RuntimeError("no readable backup source entries")

        # Keep partial archives out of the snapshot inventory. An unsuccessful
        # incremental write must also leave its last successful baseline intact.
        with (destination / f".{prefix}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            stamp = self._utcnow().replace(":", "-").replace(" ", "_")
            with tempfile.TemporaryDirectory(prefix=".beagle-backup-", dir=destination) as tmp:
                stage = Path(tmp)
                archive_name = f"{prefix}-{stamp}"
                cmd = ["tar"]
                if scope_type == "pool":
                    cmd += ["--ignore-failed-read", "--warning=no-file-changed", "--warning=no-file-removed"]
                baseline = destination / f"{prefix}.snar"
                working_baseline = stage / "baseline.snar"
                if incremental:
                    if baseline.is_file():
                        shutil.copyfile(baseline, working_baseline)
                        archive_name += "-incr"
                    else:
                        archive_name += "-full"
                    cmd.append(f"--listed-incremental={working_baseline}")
                else:
                    # The manifest already enumerates each readable entry below a directory.
                    cmd.append("--no-recursion")
                filename = archive_name + ".tar.gz"
                archive = stage / filename
                cmd += ["-czf", str(archive), "--null", "-T", "-"]
                if scope_type == "vm":
                    domain = self._normalize_domain_name(scope_id)
                    definition = Path("etc/libvirt/qemu") / f"{domain}.xml"
                    host_definition = Path("/") / definition
                    if host_definition.is_file() and not os.access(host_definition, os.R_OK):
                        # Libvirt permits an authorized operator to export the domain
                        # even when its private on-disk XML belongs to root.
                        exported = stage / definition
                        exported.parent.mkdir(parents=True)
                        with exported.open("wb") as handle:
                            result = subprocess.run(["virsh", "--connect", "qemu:///system", "dumpxml",
                                                     "--inactive", domain], stdout=handle,
                                                    stderr=subprocess.PIPE, timeout=20)
                        if result.returncode or ET.parse(exported).findtext("name") != domain:
                            raise RuntimeError(f"unable to export the definition of {domain}")
                        cmd += ["-C", str(stage), str(definition)]
                result = subprocess.run(cmd, input=manifest, capture_output=True, timeout=300)
                if result.returncode:
                    message = result.stderr.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(message[-500:] or "tar failed")
                archive.replace(destination / filename)
                if incremental:
                    working_baseline.replace(baseline)
                return str(destination / filename)

    @staticmethod
    def _normalize_domain_name(scope_id: str) -> str:
        sid = str(scope_id or "").strip()
        if sid.isdigit():
            return f"beagle-{sid}"
        return sid

    def _collect_vm_disk_sources(self, scope_id: str) -> list[str]:
        """Require disk evidence before reporting that a VM was backed up."""
        domain = self._normalize_domain_name(scope_id)
        xml_path = Path("/etc/libvirt/qemu") / f"{domain}.xml"
        disks: list[str] = []
        try:
            result = subprocess.run(
                ["virsh", "--connect", "qemu:///system", "domblklist", domain, "--details"],
                capture_output=True, text=True, timeout=20,
            )
        except (OSError, subprocess.SubprocessError):
            result = None

        def add_disk(kind: str, source: str) -> None:
            if kind != "file" or not source.startswith("/"):
                raise RuntimeError(f"VM {domain} has a disk without a supported local file source")
            disks.append(source)

        if result is not None and result.returncode == 0:
            for line in result.stdout.splitlines():
                parts = line.split(None, 3)
                if len(parts) >= 3 and parts[1] == "disk":
                    add_disk(parts[0], parts[3] if len(parts) == 4 else "")
        elif xml_path.is_file():
            for disk in ET.parse(xml_path).findall("./devices/disk[@device='disk']"):
                source = disk.find("source")
                add_disk(disk.get("type", ""), source.get("file", "") if source is not None else "")
        elif result is None and scope_id.isdigit():
            # Legacy standalone layouts can lack virsh and still store local images.
            for name in (f"{domain}.qcow2", f"{domain}-disk.qcow2"):
                candidate = Path("/var/lib/libvirt/images") / name
                if candidate.is_file():
                    disks.append(str(candidate))
        if not disks:
            raise RuntimeError(f"no VM disk found for {domain}")
        definitions = [str(xml_path)] if xml_path.is_file() and os.access(xml_path, os.R_OK) else []
        return definitions + list(dict.fromkeys(disks))

    def _collect_backup_roots(self, scope_type: str, scope_id: str) -> list[str]:
        roots = ["/etc/beagle"]
        if str(scope_type or "").strip().lower() == "vm":
            roots.extend(self._collect_vm_disk_sources(scope_id))
        return roots

    def _build_backup_manifest(self, *, scope_type: str, scope_id: str) -> bytes:
        """Build NUL-delimited manifest for tar from readable files/dirs."""
        manifest_parts: list[bytes] = []
        for root in self._collect_backup_roots(scope_type, scope_id):
            path = Path(str(root or "").strip())
            required_vm_file = scope_type == "vm" and str(path) != "/etc/beagle" and not path.is_dir()
            if required_vm_file and (not path.is_file() or not os.access(path, os.R_OK)):
                raise RuntimeError(f"VM backup source is missing or unreadable: {path}")
            if not path.exists():
                continue
            if path.is_dir():
                result = subprocess.run(
                    ["find", str(path), "-xdev", "-readable", "-print0"],
                    capture_output=True,
                    timeout=180,
                )
                data = result.stdout or b""
                if data:
                    manifest_parts.append(data)
                continue
            if path.is_file():
                try:
                    if path.stat().st_size >= 0:
                        manifest_parts.append((str(path) + "\0").encode("utf-8"))
                except Exception:
                    continue
        return b"".join(manifest_parts)

    @staticmethod
    def _sha256_stream(handle: BinaryIO) -> str:
        digest = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()

    @classmethod
    def _sha256_file(cls, path: str | Path) -> str:
        with Path(path).open("rb") as handle:
            return cls._sha256_stream(handle)

    @staticmethod
    def _validate_tar_member(member: tarfile.TarInfo) -> None:
        name = str(member.name or "").strip()
        if not name or name.startswith("/") or ".." in Path(name).parts:
            raise ValueError(f"unsafe backup archive member path: {name!r}")
        if member.issym() or member.islnk():
            linkname = str(member.linkname or "").strip()
            if not linkname or linkname.startswith("/") or ".." in Path(linkname).parts:
                raise ValueError(f"unsafe backup archive link target: {name!r} -> {linkname!r}")

    @classmethod
    def _safe_extract_archive(cls, handle: BinaryIO, destination: Path) -> int:
        with tarfile.open(fileobj=handle, mode="r:gz") as archive:
            members = archive.getmembers()
            for member in members:
                cls._validate_tar_member(member)
            archive.extractall(str(destination), members=members, filter="data")
            return len(members)

    def run_backup_now(self, *, scope_type: str, scope_id: str) -> dict[str, Any]:
        kind = str(scope_type or "").strip().lower()
        identifier = str(scope_id or "").strip()
        if kind not in {"pool", "vm"}:
            raise ValueError("scope_type must be pool or vm")
        if not identifier or identifier in {".", ".."} or Path(identifier).name != identifier or "\x00" in identifier:
            raise ValueError("scope_id must be a nonempty identifier")

        policy_field = "pool_policies" if kind == "pool" else "vm_policies"
        job: dict[str, Any] = {
            "job_id": str(uuid4()),
            "scope_type": kind,
            "scope_id": identifier,
            "status": "running",
            "created_at": self._utcnow(),
            "started_at": self._utcnow(),
        }

        def start(state):
            state["jobs"].append(job)
            if not isinstance(state[policy_field].get(identifier), dict):
                state[policy_field][identifier] = self._default_policy()

        initial = self._update(start)
        current = initial[policy_field][identifier]
        try:
            target_type = self._normalize_target_type(current.get("target_type"))
            use_incremental = bool(current.get("incremental", False)) and target_type == "local"
            if target_type == "s3":
                # Create archive in tmpdir, upload to S3, then clean up local copy
                with tempfile.TemporaryDirectory() as tmpdir:
                    local_archive = self._run_backup_archive(scope_type=kind, scope_id=identifier, target_path=tmpdir)
                    archive_sha256 = self._sha256_file(local_archive)
                    chunk_id = Path(local_archive).name
                    self._get_target(current).write_chunk(chunk_id, Path(local_archive).read_bytes())
                archive_ref = chunk_id
                job["archive_s3_location"] = self._s3_location(current)
            elif target_type == "nfs":
                write_path = self._normalize_target_path(current.get("nfs_mount_point") or current.get("target_path"))
                archive_ref = self._run_backup_archive(scope_type=kind, scope_id=identifier, target_path=write_path)
                archive_sha256 = self._sha256_file(archive_ref)
            else:
                archive_ref = self._run_backup_archive(
                    scope_type=kind,
                    scope_id=identifier,
                    target_path=self._normalize_target_path(current.get("target_path")),
                    incremental=use_incremental,
                )
                archive_sha256 = self._sha256_file(archive_ref)

            job["status"] = "success"
            job["archive"] = archive_ref
            job["archive_sha256"] = archive_sha256
        except Exception as exc:
            job["status"] = "error"
            job["error"] = str(exc)
        job["finished_at"] = self._utcnow()

        def finish(state):
            for item in state["jobs"]:
                if isinstance(item, dict) and item.get("job_id") == job["job_id"]:
                    item.update(job)
                    break
            if job["status"] == "success":
                state[policy_field][identifier]["last_backup"] = job["finished_at"]

        final = self._update(finish)
        return {
            "ok": job.get("status") == "success",
            "job": job,
            "policy": self._sanitize_policy(final[policy_field][identifier], self._default_policy()),
        }

    def run_scheduled_backups(self) -> list[dict[str, Any]]:
        state = self._load()
        now_iso = self._utcnow()
        triggered: list[dict[str, Any]] = []

        for kind, policy_map in (("pool", state.get("pool_policies", {})), ("vm", state.get("vm_policies", {}))):
            if not isinstance(policy_map, dict):
                continue
            for scope_id, policy in list(policy_map.items()):
                if not isinstance(policy, dict):
                    continue
                if not bool(policy.get("enabled", False)):
                    continue
                schedule = self._normalize_schedule(policy.get("schedule"))
                last_backup = str(policy.get("last_backup") or "")
                if not self._schedule_due(last_backup, schedule, now_iso):
                    continue
                result = self.run_backup_now(scope_type=kind, scope_id=str(scope_id))
                triggered.append(result.get("job", {}))
        return triggered

    # ------------------------------------------------------------------
    # Archive resolution helper
    # ------------------------------------------------------------------

    @staticmethod
    def _s3_location(policy: dict[str, Any]) -> dict[str, str]:
        return {
            "bucket": str(policy.get("s3_bucket") or ""),
            "prefix": str(policy.get("s3_prefix") or "beagle-backup/"),
            "endpoint": str(policy.get("s3_endpoint_url") or ""),
        }

    def _resolve_archive_local(self, job: dict[str, Any], policy: dict[str, Any]) -> tuple[str, bool]:
        """Return (local_path, is_temp) for the archive referenced in job.

        For S3 targets the archive is downloaded to a temp dir (is_temp=True).
        Caller must delete the temp directory when is_temp is True.
        """
        archive = str(job.get("archive") or "")
        if not archive:
            raise ValueError("Job has no archive reference")

        path = Path(archive)
        if path.is_absolute():
            # Local, mounted NFS and replicated jobs retain their original location,
            # even if the scope has since switched to an object store.
            if not path.is_file():
                raise FileNotFoundError(f"Archive not found: {archive!r}")
            return archive, False

        if path.name != archive or archive in {".", ".."}:
            raise ValueError("Invalid archive object name")
        if self._normalize_target_type(policy.get("target_type")) != "s3":
            raise ValueError("Select the original S3 backup target to read this archive")
        original = job.get("archive_s3_location")
        if original is not None and original != self._s3_location(policy):
            raise ValueError("The configured S3 location differs from this backup's original target")

        tmpdir = Path(tempfile.mkdtemp(prefix="beagle-restore-"))
        try:
            local_path = tmpdir / path.name
            local_path.write_bytes(self._get_target(policy).read_chunk(archive))
            return str(local_path), True
        except BaseException:
            shutil.rmtree(tmpdir, ignore_errors=True)
            raise

    # ------------------------------------------------------------------
    # Live-Restore (Schritt 4)
    # ------------------------------------------------------------------

    def restore_snapshot(self, job_id: str, *, restore_path: str | None = None) -> dict[str, Any]:
        """Restore a backup snapshot identified by job_id.

        restore_path: directory to extract into (default: /var/restores/beagle/<job_id>/).
        Returns: {ok, restored_to, files_count, error?}
        """
        job = self._find_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id!r}")
        if job.get("status") != "success":
            raise ValueError(f"Job {job_id!r} did not succeed (status={job.get('status')!r})")

        policy = self._find_policy_for_job(job)
        try:
            local_archive, is_temp = self._resolve_archive_local(job, policy)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        try:
            safe_dest = str(restore_path or f"/var/restores/beagle/{job_id}").strip()
            if ".." in safe_dest:
                raise ValueError("restore_path contains path traversal")
            dest = Path(safe_dest).resolve()
            expected = str(job.get("archive_sha256") or "").strip().lower()
            with Path(local_archive).open("rb") as handle:
                if expected:
                    if self._sha256_stream(handle) != expected:
                        return {"ok": False, "error": "archive_sha256 mismatch", "integrity_verified": False}
                    handle.seek(0)
                dest.mkdir(parents=True, exist_ok=True)
                files_count = self._safe_extract_archive(handle, dest)
            return {"ok": True, "restored_to": str(dest), "files_count": files_count,
                    "integrity_verified": bool(expected)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            if is_temp:
                shutil.rmtree(str(Path(local_archive).parent), ignore_errors=True)

    def verify_snapshot(self, job_id: str) -> dict[str, Any]:
        job = self._find_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id!r}")
        if job.get("status") != "success":
            raise ValueError(f"Job {job_id!r} did not succeed (status={job.get('status')!r})")
        expected = str(job.get("archive_sha256") or "").strip().lower()
        if not expected:
            return {"ok": False, "job_id": job_id, "error": "missing archive_sha256"}

        policy = self._find_policy_for_job(job)
        try:
            local_archive, is_temp = self._resolve_archive_local(job, policy)
        except Exception as exc:
            return {"ok": False, "job_id": job_id, "error": str(exc)}
        try:
            actual = self._sha256_file(local_archive)
            return {
                "ok": actual == expected,
                "job_id": job_id,
                "archive": str(job.get("archive") or ""),
                "expected_sha256": expected,
                "actual_sha256": actual,
            }
        finally:
            if is_temp:
                shutil.rmtree(str(Path(local_archive).parent), ignore_errors=True)

    # ------------------------------------------------------------------
    # Single-File-Restore (Schritt 5)
    # ------------------------------------------------------------------

    def list_snapshot_files(self, job_id: str) -> dict[str, Any]:
        """List all files inside a backup archive (tar.gz listing).

        Returns: {ok, files: [{path, size, is_dir}]}
        """
        job = self._find_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id!r}")
        if job.get("status") != "success":
            raise ValueError(f"Job {job_id!r} did not succeed (status={job.get('status')!r})")

        policy = self._find_policy_for_job(job)
        try:
            local_archive, is_temp = self._resolve_archive_local(job, policy)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "files": []}
        try:
            files: dict[str, dict[str, Any]] = {}
            with tarfile.open(local_archive, mode="r|gz") as archive:
                for member in archive:
                    # Older archives can repeat a file as a hard link to itself.
                    # Its first regular entry still carries the actual byte count.
                    linked = files.get(member.linkname) if member.islnk() else None
                    files[member.name] = {
                        "path": member.name,
                        "size": linked["size"] if linked else member.size,
                        "is_dir": member.isdir(),
                    }
            return {"ok": True, "files": list(files.values())}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "files": []}
        finally:
            if is_temp:
                shutil.rmtree(str(Path(local_archive).parent), ignore_errors=True)

    def read_snapshot_file(self, job_id: str, file_path: str) -> bytes:
        """Extract and return a single file's bytes from a backup archive."""
        job = self._find_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id!r}")
        if job.get("status") != "success":
            raise ValueError(f"Job {job_id!r} did not succeed")

        safe_path = str(file_path or "").strip()
        if not safe_path or ".." in safe_path or safe_path.startswith("/"):
            raise ValueError(f"Invalid file_path: {file_path!r}")

        policy = self._find_policy_for_job(job)
        local_archive, is_temp = self._resolve_archive_local(job, policy)
        try:
            result = subprocess.run(
                ["tar", "-xOf", local_archive, "--", safe_path],
                capture_output=True,
                timeout=120,
            )
            if result.returncode != 0:
                raise FileNotFoundError(
                    f"File not found in archive: {safe_path!r} "
                    f"({result.stderr.decode(errors='replace').strip()[:200]})"
                )
            return result.stdout
        finally:
            if is_temp:
                shutil.rmtree(str(Path(local_archive).parent), ignore_errors=True)

    # ------------------------------------------------------------------
    # Cross-Site Replication (Schritt 6)
    # ------------------------------------------------------------------

    def get_replication_config(self) -> dict[str, Any]:
        state = self._load()
        cfg = state.get("replication") or {}
        return {
            "enabled": bool(cfg.get("enabled", False)),
            "remote_url": str(cfg.get("remote_url") or "").strip(),
            "api_token_set": bool(cfg.get("api_token")),
            "auto_replicate": bool(cfg.get("auto_replicate", False)),
        }

    def update_replication_config(self, payload: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object")
        cfg = {}
        if "enabled" in payload:
            cfg["enabled"] = bool(payload["enabled"])
        if "remote_url" in payload:
            url = str(payload["remote_url"] or "").strip()
            if url and not url.startswith(("http://", "https://")):
                raise ValueError("remote_url must start with http:// or https://")
            cfg["remote_url"] = url[:2048]
        if "api_token" in payload:
            cfg["api_token"] = str(payload["api_token"] or "").strip()[:4096]
        if "auto_replicate" in payload:
            cfg["auto_replicate"] = bool(payload["auto_replicate"])
        self._update(lambda state: state["replication"].update(cfg))
        return self.get_replication_config()

    def replicate_to_remote(self, job_id: str) -> dict[str, Any]:
        """Send a backup archive to the configured remote Beagle instance.

        The remote must expose POST /api/v1/backups/ingest.
        Returns: {ok, remote_url, job_id, error?}
        """
        state = self._load()
        cfg = state.get("replication") or {}
        remote_url = str(cfg.get("remote_url") or "").strip()
        api_token = str(cfg.get("api_token") or "").strip()

        if not remote_url:
            raise ValueError("Replication remote_url is not configured")
        if not bool(cfg.get("enabled", False)):
            raise ValueError("Replication is disabled")

        job = self._find_job(job_id)
        if job is None:
            raise ValueError(f"Job not found: {job_id!r}")
        if job.get("status") != "success":
            raise ValueError(f"Job {job_id!r} did not succeed")

        policy = self._find_policy_for_job(job)
        local_archive, is_temp = self._resolve_archive_local(job, policy)
        try:
            with Path(local_archive).open("rb") as archive:
                digest = self._sha256_stream(archive)
                if job.get("archive_sha256") and digest != job["archive_sha256"]:
                    raise ValueError("archive_sha256 mismatch before replication")
                archive.seek(0)
                meta = {
                    "job_id": job_id,
                    "scope_type": str(job.get("scope_type") or ""),
                    "scope_id": str(job.get("scope_id") or ""),
                    "archive_name": Path(local_archive).name,
                    "archive_sha256": digest,
                    "created_at": str(job.get("created_at") or ""),
                }
                req = urllib.request.Request(
                    remote_url.rstrip("/") + "/api/v1/backups/ingest",
                    data=archive,
                    method="POST",
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(os.fstat(archive.fileno()).st_size),
                        "Authorization": f"Bearer {api_token}",
                        "X-Beagle-Backup-Meta": json.dumps(meta),
                    },
                )
                with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
                    body = json.loads(resp.read().decode())
            return {"ok": True, "remote_url": remote_url, "job_id": job_id, "remote_response": body}
        except urllib.error.HTTPError as exc:
            body_text = exc.read().decode(errors="replace")[:500]
            return {"ok": False, "error": f"HTTP {exc.code}: {body_text}", "remote_url": remote_url, "job_id": job_id}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "remote_url": remote_url, "job_id": job_id}
        finally:
            if is_temp:
                shutil.rmtree(str(Path(local_archive).parent), ignore_errors=True)

    def ingest_replicated_backup(self, *, archive_bytes: bytes, meta: dict[str, Any]) -> dict[str, Any]:
        return self.ingest_replicated_stream(source=io.BytesIO(archive_bytes), length=len(archive_bytes), meta=meta)

    def ingest_replicated_stream(self, *, source: BinaryIO, length: int, meta: dict[str, Any]) -> dict[str, Any]:
        """Read exactly one framed HTTP upload and publish it when complete."""
        if length <= 0:
            raise ValueError("Empty replicated archive")
        if not isinstance(meta, dict):
            raise ValueError("Invalid replication metadata")
        archive_name = str(meta.get("archive_name") or "").strip()
        if not archive_name or archive_name.startswith(".") or Path(archive_name).name != archive_name or "\x00" in archive_name:
            raise ValueError("Invalid archive_name in replication metadata")
        expected = str(meta.get("archive_sha256") or "").strip().lower()

        job_id = str(uuid4())
        directory = self._replication_dir / job_id
        archive = directory / archive_name
        now = self._utcnow()
        job = {
            "job_id": job_id,
            "scope_type": str(meta.get("scope_type") or ""),
            "scope_id": str(meta.get("scope_id") or ""),
            "status": "success",
            "archive": str(archive),
            "source": "replicated",
            "origin_job_id": str(meta.get("job_id") or ""),
            "created_at": now, "started_at": now, "finished_at": now,
        }
        accepted_id = job_id

        def register(state):
            nonlocal accepted_id
            if job["origin_job_id"]:
                for existing in state["jobs"]:
                    if not isinstance(existing, dict) or existing.get("source") != "replicated":
                        continue
                    if existing.get("origin_job_id") != job["origin_job_id"]:
                        continue
                    if not existing.get("archive_sha256"):
                        continue  # Older receivers did not record an archive hash.
                    if any(existing.get(key) != job[key] for key in ("archive_sha256", "scope_type", "scope_id")):
                        raise ValueError("Conflicting backup received for the same origin job")
                    if Path(existing["archive"]).is_file():
                        accepted_id = existing["job_id"]
                        return
            state["jobs"].append(job)

        directory.mkdir(mode=0o700, parents=True)
        try:
            remaining = length
            checksum = hashlib.sha256()
            with archive.open("xb") as output:
                while remaining:
                    block = source.read(min(remaining, 1024 * 1024))
                    if not block:
                        raise ValueError("Incomplete replicated archive")
                    output.write(block)
                    checksum.update(block)
                    remaining -= len(block)
            job["archive_sha256"] = checksum.hexdigest()
            if expected and job["archive_sha256"] != expected:
                raise ValueError("archive_sha256 mismatch on replication")
            self._update(register)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        if accepted_id != job_id:
            shutil.rmtree(directory, ignore_errors=True)
        return {"ok": True, "job_id": accepted_id}

    # ------------------------------------------------------------------
    # Retention enforcement (Schritt 7 — Plan 16 Testpflicht)
    # ------------------------------------------------------------------

    def prune_old_snapshots(
        self,
        *,
        scope_type: str = "",
        scope_id: str = "",
    ) -> list[dict[str, Any]]:
        """Delete backup jobs older than the policy's retention_days.

        Archives are deleted from their target store (best-effort; errors
        are silently skipped to avoid blocking pruning of other jobs).

        Returns the list of pruned job records so the caller can emit
        audit events (e.g. backup.snapshot_pruned).
        """
        from datetime import date as _date  # noqa: PLC0415

        state = self._load()
        now_iso = self._utcnow()
        now_date_str = now_iso[:10]  # YYYY-MM-DD

        pruned: list[dict[str, Any]] = []

        for job in state.get("jobs", []):
            if not isinstance(job, dict):
                continue
            jtype = str(job.get("scope_type") or "")
            jid = str(job.get("scope_id") or "")

            # Filter to requested scope
            if scope_type and jtype != scope_type:
                continue
            if scope_id and jid != scope_id:
                continue

            # Only prune completed (success) jobs; keep errors/running
            if job.get("status") != "success":
                continue

            # Determine retention_days from matching policy
            try:
                if jtype == "pool":
                    policy = self.get_pool_policy(jid)
                elif jid.isdigit():
                    policy = self.get_vm_policy(int(jid))
                else:
                    continue
            except Exception:  # noqa: BLE001
                continue

            retention_days = int(policy.get("retention_days") or 7)
            created_at = str(job.get("created_at") or "")[:10]

            if not created_at:
                continue

            try:
                age_days = (_date.fromisoformat(now_date_str) - _date.fromisoformat(created_at)).days
            except ValueError:
                continue

            if age_days < retention_days:
                continue

            # Job has exceeded retention — delete archive and mark pruned
            archive = str(job.get("archive") or "")
            if archive:
                try:
                    self._get_target(policy).delete_snapshot(archive)
                except Exception:  # noqa: BLE001
                    pass  # best-effort: don't block pruning

            pruned.append(dict(job))

        if pruned:
            removed_ids = {job["job_id"] for job in pruned}

            def forget_removed(current):
                current["jobs"] = [job for job in current["jobs"] if not isinstance(job, dict) or job.get("job_id") not in removed_ids]

            self._update(forget_removed)

        return pruned
