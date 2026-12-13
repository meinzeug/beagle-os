import hashlib
import importlib.util
import io
import subprocess
import tarfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "thinclient_live_cache", Path(__file__).resolve().parents[2] / "scripts/lib/thinclient_live_cache.py"
)
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


def test_manifest_rejects_replaced_payload_and_incomplete_manifest(tmp_path):
    lines = []
    for name in sorted(cache.LIVE_FILES):
        data = name.encode()
        (tmp_path / name).write_bytes(data)
        lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    manifest = tmp_path / "SHA256SUMS"
    manifest.write_text("".join(lines))
    assert cache.verified_manifest(tmp_path, True)
    (tmp_path / "vmlinuz").write_bytes(b"damaged")
    assert not cache.verified_manifest(tmp_path, True)
    manifest.write_text("".join(lines + lines[:1]))
    assert not cache.verified_manifest(tmp_path, False)
    manifest.write_text("".join(lines[:-1]))
    assert not cache.verified_manifest(tmp_path, False)


def _write_archive(path, fault=""):
    with tarfile.open(path, "w:gz") as archive:
        def append(name, content):
            member = tarfile.TarInfo(f"dist/pve-thin-client-installer/live/{name}")
            if fault == "link" and name == "vmlinuz":
                member.type = tarfile.SYMTYPE
                member.linkname = "/outside"
                archive.addfile(member)
                return
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))

        entries = []
        for name in sorted(cache.LIVE_FILES):
            data = name.encode()
            entries.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
            if name == "initrd.img" and fault == "missing":
                continue
            if name == "filesystem.squashfs" and fault == "content":
                data = b"damaged"
            append(name, data)
        if fault == "duplicate":
            append("vmlinuz", b"vmlinuz")
        if fault == "manifest":
            entries.append(entries[0])
        append("SHA256SUMS", "".join(entries).encode())
    if fault == "trailer":
        path.write_bytes(path.read_bytes()[:-4])


@pytest.mark.parametrize("fault", ["link", "missing", "content", "duplicate", "manifest", "trailer"])
def test_archive_requires_a_complete_gzip_and_unique_assets_matching_their_checksums(tmp_path, fault):
    payload = tmp_path / "usb.tar.gz"
    _write_archive(payload)
    assert cache.verified_payload(payload)
    _write_archive(payload, fault)
    assert not cache.verified_payload(payload)
    assert list(tmp_path.iterdir()) == [payload]


def test_fingerprint_tracks_image_sources_and_options(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "--quiet")
    git("config", "user.name", "test")
    git("config", "user.email", "test@localhost")
    image = tmp_path / "thin-client-assistant"
    image.mkdir()
    (image / "runtime").write_text("one")
    git("add", ".")
    git("commit", "-q", "-m", "image")
    head = git("rev-parse", "HEAD")
    fingerprint = cache.fingerprint(tmp_path, head)
    assert fingerprint
    (tmp_path / "portal").write_text("host-only")
    git("add", ".")
    git("commit", "-q", "-m", "portal")
    assert not cache.fingerprint(tmp_path, head)
    head = git("rev-parse", "HEAD")
    assert cache.fingerprint(tmp_path, head) == fingerprint
    monkeypatch.setenv("PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_URL", "https://example.test/other")
    assert cache.fingerprint(tmp_path, head) != fingerprint
    monkeypatch.delenv("PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_URL")
    (image / "added").touch()
    assert not cache.fingerprint(tmp_path, head)
    (image / "added").unlink()
    (image / "runtime").write_text("two")
    assert not cache.fingerprint(tmp_path, head)
    git("commit", "-qam", "client fix")
    assert cache.fingerprint(tmp_path, git("rev-parse", "HEAD")) != fingerprint


def test_reuse_expires_from_build_time():
    stamp = {"live_built_epoch": 100, "live_inputs": "inputs", "live_manifest": "manifest"}
    assert cache.reusable(stamp, "inputs", "manifest", 100)
    assert not cache.reusable(stamp, "inputs", "manifest", 100 + cache.MAX_AGE)
    assert not cache.reusable(stamp, "inputs", "manifest", 99)
    assert not cache.reusable(stamp, "", "manifest", 100)
    assert not cache.reusable(stamp, "inputs", "changed", 100)
