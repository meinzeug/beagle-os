from concurrent.futures import ThreadPoolExecutor
from threading import Event
import tarfile
import tempfile
import unittest
from pathlib import Path

import sys

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SERVICES_DIR = ROOT_DIR / "beagle-host" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from backup_service import BackupService


def _make_tar(archive_path: Path, content: dict[str, bytes]) -> None:
    """Create a tar.gz at archive_path with given {relative_path: bytes} content."""
    with tarfile.open(str(archive_path), "w:gz") as tf:
        for name, data in content.items():
            import io
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class BackupServiceTests(unittest.TestCase):
    def test_pool_policy_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            updated = service.update_pool_policy(
                "pool-a",
                {
                    "enabled": True,
                    "schedule": "weekly",
                    "retention_days": 30,
                    "target_path": "/var/backups/pools",
                },
            )
            self.assertEqual(updated["pool_id"], "pool-a")
            self.assertTrue(updated["enabled"])
            self.assertEqual(updated["schedule"], "weekly")
            self.assertEqual(updated["retention_days"], 30)

    def test_pool_policy_target_type_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            updated = service.update_pool_policy(
                "pool-s3",
                {
                    "target_type": "s3",
                    "s3_bucket": "my-bucket",
                    "s3_prefix": "backups/",
                },
            )
            self.assertEqual(updated["target_type"], "s3")
            self.assertEqual(updated["s3_bucket"], "my-bucket")
            self.assertEqual(updated["s3_prefix"], "backups/")

    def test_run_backup_now_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(101, {"enabled": True, "target_path": str(Path(tmp) / "archives")})
            archive = Path(tmp) / "archives" / "ok.tar.gz"
            archive.parent.mkdir(parents=True, exist_ok=True)
            _make_tar(archive, {"etc/beagle/config.json": b"ok"})
            service._run_backup_archive = lambda **_: str(archive)

            result = service.run_backup_now(scope_type="vm", scope_id="101")
            self.assertTrue(result["ok"])
            self.assertEqual(result["job"]["status"], "success")
            self.assertTrue(str(result["job"].get("archive", "")).endswith("ok.tar.gz"))
            self.assertRegex(str(result["job"].get("archive_sha256", "")), r"^[0-9a-f]{64}$")

    def test_parallel_backups_preserve_jobs_and_concurrent_policy_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = BackupService(state_file=root / "state.json", utcnow=lambda: "2026-12-12T12:00:00Z")
            started, release = Event(), Event()

            def create_archive(*, scope_id, **kwargs):
                if scope_id == "101":
                    started.set()
                    if not release.wait(5):
                        raise RuntimeError("Backup worker timed out")
                archive = root / (scope_id + ".tar.gz")
                _make_tar(archive, {"guest": scope_id.encode()})
                return str(archive)

            service._run_backup_archive = create_archive
            with ThreadPoolExecutor(max_workers=1) as pool:
                slow = pool.submit(service.run_backup_now, scope_type="vm", scope_id="101")
                try:
                    self.assertTrue(started.wait(5))
                    self.assertTrue(service.run_backup_now(scope_type="vm", scope_id="102")["ok"])
                    service.update_vm_policy(101, {"retention_days": 40})
                finally:
                    release.set()
                result = slow.result(timeout=5)
            self.assertTrue(result["ok"])
            self.assertEqual(result["policy"]["retention_days"], 40)
            self.assertEqual({job["scope_id"]: job["status"] for job in service.list_jobs()},
                             {"101": "success", "102": "success"})

    def test_existing_local_backup_remains_readable_after_policy_switch_to_s3(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = BackupService(state_file=root / "state.json", utcnow=lambda: "2026-12-12T12:00:00Z")
            archive = root / "archives/original.tar.gz"
            archive.parent.mkdir()
            _make_tar(archive, {"guest": b"original"})
            with patch.object(service, "_run_backup_archive", return_value=str(archive)):
                job = service.run_backup_now(scope_type="vm", scope_id="101")["job"]
            service.update_vm_policy(101, {"target_type": "s3", "s3_bucket": "new-destination"})
            with patch.object(service, "_get_target", side_effect=AssertionError("unexpected S3 access")):
                self.assertEqual(service.read_snapshot_file(job["job_id"], "guest"), b"original")
            self.assertTrue(archive.is_file())

    def test_remote_restore_preserves_location_and_cleans_failed_download(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = BackupService(state_file=root / "state.json", utcnow=lambda: "now")
            policy = {"target_type": "s3", "s3_bucket": "original"}
            job = {"archive": "archive.tar.gz", "archive_s3_location": service._s3_location(policy)}
            with self.assertRaisesRegex(ValueError, "original target"):
                service._resolve_archive_local(job, {**policy, "s3_bucket": "changed"})
            with self.assertRaisesRegex(ValueError, "object name"):
                service._resolve_archive_local({"archive": "dir/backup.tar.gz"}, policy)
            scratch = root / "download"
            scratch.mkdir()
            with patch("backup_service.tempfile.mkdtemp", return_value=str(scratch)), patch.object(service, "_get_target") as backend:
                backend.return_value.read_chunk.side_effect = OSError("offline")
                with self.assertRaisesRegex(OSError, "offline"):
                    service._resolve_archive_local(job, policy)
            self.assertFalse(scratch.exists())

    def test_build_backup_manifest_includes_vm_disk_and_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-05-10T12:00:00Z",
            )
            fake_cfg_dir = Path(tmp) / "etc-beagle"
            fake_cfg_dir.mkdir()
            fake_xml = Path(tmp) / "beagle-101.xml"
            fake_xml.write_text("<domain/>", encoding="utf-8")
            fake_disk = Path(tmp) / "beagle-101.qcow2"
            fake_disk.write_bytes(b"\0" * 1024)
            fake_cfg = fake_cfg_dir / "beagle-config.json"
            fake_cfg.write_text("{}", encoding="utf-8")

            import unittest.mock as mock

            def _fake_run(command, **kwargs):
                if command[:1] == ["virsh"]:
                    class _R:
                        returncode = 0
                        stdout = (
                            "Type       Device     Target     Source\n"
                            "------------------------------------------------\n"
                            f"file       disk       vda        {fake_disk}\n"
                        )
                        stderr = ""
                    return _R()
                if command[:2] == ["find", str(fake_cfg_dir)]:
                    class _R:
                        stdout = (str(fake_cfg) + "\0").encode("utf-8")
                        returncode = 0
                        stderr = b""
                    return _R()
                raise AssertionError(f"unexpected command: {command!r}")

            with mock.patch.object(
                service,
                "_collect_backup_roots",
                return_value=[str(fake_cfg_dir), str(fake_xml), str(fake_disk)],
            ), \
                    mock.patch("backup_service.subprocess.run", side_effect=_fake_run):
                manifest = service._build_backup_manifest(scope_type="vm", scope_id="101")

            decoded = manifest.decode("utf-8", errors="replace")
            self.assertIn(str(fake_cfg), decoded)
            self.assertIn(str(fake_xml), decoded)
            self.assertIn(str(fake_disk), decoded)

    def test_collect_vm_disk_sources_from_virsh_domblklist(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-05-10T12:00:00Z",
            )
            disk_a = str(Path(tmp) / "disk-a.qcow2")
            disk_b = str(Path(tmp) / "disk-b.qcow2")

            import unittest.mock as mock

            mock_completed = mock.Mock()
            mock_completed.returncode = 0
            mock_completed.stdout = (
                "Type       Device     Target     Source\n"
                "------------------------------------------------\n"
                f"file       disk       vda        {disk_a}\n"
                "file       cdrom      hdc        /tmp/installer.iso\n"
                f"file       disk       vdb        {disk_b}\n"
            )
            mock_completed.stderr = ""

            with mock.patch("backup_service.subprocess.run", return_value=mock_completed), \
                    mock.patch("backup_service.Path.exists", return_value=False):
                paths = service._collect_vm_disk_sources("101")

            self.assertIn(disk_a, paths)
            self.assertIn(disk_b, paths)
            self.assertFalse(any(path.endswith(".iso") for path in paths))

    def test_scheduler_triggers_enabled_due_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_pool_policy("pool-a", {"enabled": True, "schedule": "daily", "target_path": str(Path(tmp) / "archives")})
            archive = Path(tmp) / "archives" / "daily.tar.gz"
            archive.parent.mkdir(parents=True, exist_ok=True)
            _make_tar(archive, {"etc/beagle/config.json": b"ok"})
            service._run_backup_archive = lambda **_: str(archive)

            jobs = service.run_scheduled_backups()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["scope_type"], "pool")
            self.assertEqual(jobs[0]["status"], "success")

    # ------------------------------------------------------------------
    # Schritt 4 — Live-Restore
    # ------------------------------------------------------------------

    def test_restore_snapshot_extracts_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-101-test.tar.gz"
            _make_tar(archive_path, {"etc/beagle/config.json": b'{"ok": true}'})

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(101, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="101")
            self.assertTrue(result_run["ok"])

            job_id = result_run["job"]["job_id"]
            restore_target = str(Path(tmp) / "restore-out")
            result = service.restore_snapshot(job_id, restore_path=restore_target)
            self.assertTrue(result["ok"], msg=result.get("error"))
            self.assertGreater(result.get("files_count", 0), 0)
            restored = Path(restore_target) / "etc" / "beagle" / "config.json"
            self.assertTrue(restored.exists(), "restored file should exist")

    def test_verify_snapshot_matches_archive_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-101-test.tar.gz"
            _make_tar(archive_path, {"etc/beagle/config.json": b'{"ok": true}'})

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(101, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="101")

            verified = service.verify_snapshot(result_run["job"]["job_id"])

            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["expected_sha256"], result_run["job"]["archive_sha256"])
            self.assertEqual(verified["actual_sha256"], result_run["job"]["archive_sha256"])

    def test_verify_snapshot_detects_archive_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-101-test.tar.gz"
            _make_tar(archive_path, {"etc/beagle/config.json": b'{"ok": true}'})

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(101, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="101")
            archive_path.write_bytes(archive_path.read_bytes() + b"tampered")

            verified = service.verify_snapshot(result_run["job"]["job_id"])

            self.assertFalse(verified["ok"])
            self.assertNotEqual(verified["actual_sha256"], verified["expected_sha256"])

            destination = Path(tmp) / "restored"
            restored = service.restore_snapshot(result_run["job"]["job_id"], restore_path=str(destination))
            self.assertFalse(restored["ok"])
            self.assertFalse(restored["integrity_verified"])
            self.assertFalse(destination.exists())

    def test_restore_snapshot_rejects_path_traversal_archive_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-101-evil.tar.gz"
            _make_tar(archive_path, {"../outside.txt": b"escape"})

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(101, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="101")
            self.assertTrue(result_run["ok"])

            result = service.restore_snapshot(result_run["job"]["job_id"], restore_path=str(Path(tmp) / "restore-out"))
            self.assertFalse(result["ok"])
            self.assertIn("unsafe backup archive member path", result.get("error", ""))
            self.assertFalse((Path(tmp) / "outside.txt").exists())

    def test_restore_snapshot_rejects_absolute_symlink_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-101-link.tar.gz"
            with tarfile.open(str(archive_path), "w:gz") as tf:
                info = tarfile.TarInfo(name="etc/beagle/link")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(101, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="101")
            self.assertTrue(result_run["ok"])

            result = service.restore_snapshot(result_run["job"]["job_id"], restore_path=str(Path(tmp) / "restore-out"))
            self.assertFalse(result["ok"])
            self.assertIn("unsafe backup archive link target", result.get("error", ""))

    def test_restore_snapshot_missing_job_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            with self.assertRaises(ValueError):
                service.restore_snapshot("00000000-0000-0000-0000-000000000000")

    # ------------------------------------------------------------------
    # Schritt 5 — Single-File-Restore
    # ------------------------------------------------------------------

    def test_list_snapshot_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-102-test.tar.gz"
            _make_tar(archive_path, {
                "etc/beagle/config.json": b'{"ok": true}',
                "etc/beagle/token": b"secret-token",
            })

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(102, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="102")
            self.assertTrue(result_run["ok"])

            job_id = result_run["job"]["job_id"]
            result = service.list_snapshot_files(job_id)
            self.assertTrue(result["ok"], msg=result.get("error"))
            paths = [f["path"] for f in result["files"]]
            self.assertTrue(any("config.json" in p for p in paths), f"config.json not found in {paths}")

    def test_legacy_inventory_preserves_spaces_size_and_self_hardlinks(self):
        import io
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "backup.tar.gz"
            name = "etc/beagle/directory with spaces/config file.json"
            with tarfile.open(archive, "w:gz") as handle:
                member = tarfile.TarInfo(name)
                member.size = 4
                handle.addfile(member, io.BytesIO(b"data"))
                link = tarfile.TarInfo(name)
                link.type = tarfile.LNKTYPE
                link.linkname = name
                handle.addfile(link)
            service = BackupService(state_file=Path(tmp) / "state.json", utcnow=lambda: "now")
            service._run_backup_archive = lambda **_: str(archive)
            job = service.run_backup_now(scope_type="vm", scope_id="102")["job"]
            self.assertEqual(service.list_snapshot_files(job["job_id"])["files"], [
                {"path": name, "size": 4, "is_dir": False},
            ])
            self.assertEqual(service.read_snapshot_file(job["job_id"], name), b"data")

    def test_full_archive_contains_each_manifest_entry_once(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir()
            (root / "nested file").write_bytes(b"payload")
            service = BackupService(state_file=Path(tmp) / "state.json", utcnow=lambda: "now")
            with patch.object(service, "_collect_backup_roots", return_value=[str(root)]):
                archive = service._run_backup_archive(scope_type="pool", scope_id="a", target_path=tmp)
            with tarfile.open(archive) as handle:
                self.assertEqual([m.name for m in handle], [
                    str(root).lstrip("/"), str(root / "nested file").lstrip("/"),
                ])

    def test_read_snapshot_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-103-test.tar.gz"
            _make_tar(archive_path, {"etc/beagle/myfile.txt": b"file content here"})

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(103, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="103")
            self.assertTrue(result_run["ok"])

            job_id = result_run["job"]["job_id"]
            data = service.read_snapshot_file(job_id, "etc/beagle/myfile.txt")
            self.assertEqual(data, b"file content here")

    def test_read_snapshot_file_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            archives_dir = Path(tmp) / "archives"
            archives_dir.mkdir()
            archive_path = archives_dir / "beagle-backup-vm-104-test.tar.gz"
            _make_tar(archive_path, {"etc/beagle/file.txt": b"x"})

            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service.update_vm_policy(104, {"enabled": True, "target_path": str(archives_dir)})
            service._run_backup_archive = lambda **_: str(archive_path)
            result_run = service.run_backup_now(scope_type="vm", scope_id="104")
            job_id = result_run["job"]["job_id"]

            with self.assertRaises(ValueError):
                service.read_snapshot_file(job_id, "../etc/passwd")
            with self.assertRaises(ValueError):
                service.read_snapshot_file(job_id, "/etc/passwd")

    # ------------------------------------------------------------------
    # Schritt 6 — Replication config
    # ------------------------------------------------------------------

    def test_replication_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            cfg = service.update_replication_config({
                "enabled": True,
                "remote_url": "https://remote.beagle.example.com",
                "api_token": "secret-api-token",
                "auto_replicate": True,
            })
            self.assertTrue(cfg["enabled"])
            self.assertEqual(cfg["remote_url"], "https://remote.beagle.example.com")
            self.assertTrue(cfg["api_token_set"])
            self.assertTrue(cfg["auto_replicate"])
            # api_token must not be returned
            self.assertNotIn("api_token", cfg)

    def test_replication_config_invalid_url_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            with self.assertRaises(ValueError):
                service.update_replication_config({"remote_url": "ftp://bad-scheme.com"})

    def test_replicate_to_remote_missing_config_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            with self.assertRaises(ValueError):
                service.replicate_to_remote("some-job-id")

    def test_replication_reads_bounded_chunks_and_discards_short_uploads(self):
        import io
        class BoundedReader(io.BytesIO):
            def read(self, size=-1):
                if not 0 < size <= 1024 * 1024:
                    raise AssertionError("unbounded read")
                return super().read(size)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = BackupService(state_file=root / "state.json", utcnow=lambda: "now")
            service._replication_dir = root / "replicas"
            data = b"abc" * (1024 * 1024)
            meta = {"archive_name": "sample.tar.gz"}
            job = service.ingest_replicated_stream(source=BoundedReader(data), length=len(data), meta=meta)
            self.assertTrue(service.verify_snapshot(job["job_id"])["ok"])
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                service.ingest_replicated_stream(source=BoundedReader(data[:123]), length=len(data), meta=meta)
            self.assertEqual(len(service.list_jobs()), 1)
            self.assertEqual(len(list(service._replication_dir.iterdir())), 1)

    def test_ingest_replicated_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = BackupService(
                state_file=Path(tmp) / "backup-state.json",
                utcnow=lambda: "2026-04-23T17:00:00Z",
            )
            service._replication_dir = Path(tmp) / "replicas"
            meta = {"archive_name": "same.tar.gz", "scope_type": "vm", "scope_id": "101", "job_id": "origin-a"}
            first = service.ingest_replicated_backup(archive_bytes=b"first", meta=meta)["job_id"]
            self.assertEqual(service.ingest_replicated_backup(archive_bytes=b"first", meta=meta)["job_id"], first)
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                service.ingest_replicated_backup(archive_bytes=b"changed", meta=meta)
            with self.assertRaisesRegex(ValueError, "archive_sha256"):
                service.ingest_replicated_backup(archive_bytes=b"truncated", meta={**meta, "archive_sha256": "0"*64})
            second = service.ingest_replicated_backup(archive_bytes=b"second", meta={**meta, "job_id": "origin-b"})["job_id"]
            self.assertNotEqual(first, second)
            self.assertEqual(Path(service._find_job(first)["archive"]).read_bytes(), b"first")
            self.assertEqual(Path(service._find_job(second)["archive"]).read_bytes(), b"second")
            self.assertTrue(service.verify_snapshot(first)["ok"])
            self.assertEqual(len(service.list_jobs()), 2)
            self.assertEqual(len(list(service._replication_dir.iterdir())), 2)


if __name__ == "__main__":
    unittest.main()


def test_missing_vm_never_succeeds_as_configuration_only_backup(tmp_path):
    from unittest.mock import patch
    import subprocess
    service = BackupService(state_file=tmp_path / "state.json", utcnow=lambda: "now")
    service.update_vm_policy(987123, {"target_path": str(tmp_path / "archives")})
    with patch("backup_service.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "domain not found")):
        result = service.run_backup_now(scope_type="vm", scope_id="987123")
    assert result["ok"] is False
    assert "no VM disk" in result["job"]["error"]
    assert not list((tmp_path / "archives").glob("*.tar.gz"))


def test_vm_backup_preserves_spaces_and_rejects_partly_supported_disks(tmp_path):
    from unittest.mock import patch
    import subprocess
    service = BackupService(state_file=tmp_path / "state.json", utcnow=lambda: "now")
    disk = tmp_path / "desktop disk.qcow2"
    disk.write_bytes(b"disk")
    table = f"file disk vda {disk}\n"
    with patch("backup_service.subprocess.run", return_value=subprocess.CompletedProcess([], 0, table, "")):
        assert service._collect_vm_disk_sources("987123") == [str(disk)]
    table += "network disk vdb external-disk\n"
    service.update_vm_policy(987123, {"target_path": str(tmp_path / "archives")})
    with patch("backup_service.subprocess.run", return_value=subprocess.CompletedProcess([], 0, table, "")):
        result = service.run_backup_now(scope_type="vm", scope_id="987123")
    assert not result["ok"] and "supported local file source" in result["job"]["error"]


def test_failed_increment_does_not_publish_or_advance_the_snapshot(tmp_path):
    from unittest.mock import patch
    import subprocess
    service = BackupService(state_file=tmp_path / "state.json", utcnow=lambda: "now")
    target = tmp_path / "archives"
    target.mkdir()
    baseline = target / "beagle-backup-vm-99.snar"
    baseline.write_bytes(b"last good baseline")
    service.update_vm_policy(99, {"target_path": str(target), "incremental": True})

    def fail_read(args, **kwargs):
        assert "--ignore-failed-read" not in args
        for arg in args:
            if arg.startswith("--listed-incremental="):
                Path(arg.split("=", 1)[1]).write_bytes(b"partial progress")
        Path(args[args.index("-czf") + 1]).write_bytes(b"partial archive")
        return subprocess.CompletedProcess(args, 2, b"", b"tar: could not read disk")

    with patch.object(service, "_build_backup_manifest", return_value=b"/disk\0"), \
            patch("backup_service.subprocess.run", side_effect=fail_read):
        result = service.run_backup_now(scope_type="vm", scope_id="99")
    assert not result["ok"] and "could not read disk" in result["job"]["error"]
    assert not list(target.glob("*.tar.gz"))
    assert baseline.read_bytes() == b"last good baseline"
