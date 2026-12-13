"""Reuse recent live images when only host-side packaging inputs changed."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path

INPUTS = (
    "VERSION", "thin-client-assistant", "beagle-os/overlay", "beagle-kiosk",
    "beagle-host/netbridge", "assets", "scripts/build-thin-client-installer.sh",
    "scripts/build-beagle-usbip-extender.sh", "scripts/ensure-beagle-usbip-extender.sh",
    "third_party/usbip-extender", "scripts/lib/stage-android-usb.sh", "scripts/lib/finalize_thinclient_rootfs.py",
    "scripts/lib/artifact_lock.sh", "scripts/lib/disk_guardrails.sh", "scripts/lib/trace-guard.sh",
)
LIVE_FILES = {"vmlinuz", "initrd.img", "filesystem.squashfs"}
OPTIONS = ("THINCLIENT_ARCH", "BEAGLE_STREAM_CLIENT_URL", "BEAGLE_STREAM_CLIENT_SHA256",
           "BEAGLE_STREAM_CLIENT_SHA256SUMS_URL", "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_URL",
           "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_SHA256", "PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_SHA256SUMS_URL")
MAX_AGE = 7 * 24 * 3600


def fingerprint(root: Path, revision: str) -> str:
    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL)

    try:
        if git("rev-parse", "HEAD").decode().strip() != revision:
            return ""
        if git("status", "--porcelain", "--untracked-files=normal", "--", *INPUTS):
            return ""
        objects = git("ls-tree", "-r", "-z", revision, "--", *INPUTS)
        if not objects:
            return ""
        options = {key: os.getenv(key, "") for key in OPTIONS}
        return hashlib.sha256(objects + json.dumps(options, sort_keys=True).encode()).hexdigest()
    except (OSError, subprocess.SubprocessError):
        return ""


def _checksums(manifest: bytes) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in manifest.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-z.0-9]+)", line)
        if not match or match[2] in result:
            return {}
        result[match[2]] = match[1]
    return result if set(result) == LIVE_FILES else {}


def verified_payload(path: Path) -> bool:
    """Read the three boot files and their manifest once, without extracting anything."""
    prefix = "dist/pve-thin-client-installer/live/"
    required = LIVE_FILES | {"SHA256SUMS"}
    seen: set[str] = set()
    hashes: dict[str, str] = {}
    manifest = b""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with gzip.open(path, "rb") as stream:
            with tarfile.open(fileobj=stream, mode="r|", bufsize=1024 * 1024) as archive:
                for member in archive:
                    name = member.name.removeprefix(prefix)
                    if name not in required or member.name != prefix + name:
                        continue
                    if name in seen or not member.isfile() or not member.size:
                        return False
                    seen.add(name)
                    with archive.extractfile(member) as source:
                        if name == "SHA256SUMS":
                            if member.size > 4096:
                                return False
                            manifest = source.read()
                        else:
                            digest = hashlib.sha256()
                            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                                digest.update(chunk)
                            hashes[name] = digest.hexdigest()
            # The tar end marker can precede a missing or damaged gzip trailer.
            while stream.read(1024 * 1024):
                pass
        return seen == required and hashes == _checksums(manifest)
    except (OSError, EOFError, tarfile.TarError, ValueError, zlib.error):
        return False


def verified_manifest(live: Path, verify_contents: bool) -> str:
    try:
        path = live / "SHA256SUMS"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return ""
        manifest = path.read_bytes()
        checksums = _checksums(manifest)
        if not checksums:
            return ""
        for name, expected in checksums.items():
            path = live / name
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                return ""
            if verify_contents:
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != expected:
                    return ""
        return hashlib.sha256(manifest).hexdigest()
    except (OSError, UnicodeError):
        return ""


def reusable(stamp: dict, inputs: str, manifest: str, now: float) -> bool:
    built = stamp.get("live_built_epoch", 0)
    return bool(inputs and manifest and isinstance(built, (int, float)) and 0 <= now - built < MAX_AGE
                and stamp.get("live_inputs") == inputs and stamp.get("live_manifest") == manifest)


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "check-payload":
        return 0 if verified_payload(Path(sys.argv[2])) else 1
    if len(sys.argv) == 3 and sys.argv[1] == "check-live":
        return 0 if verified_manifest(Path(sys.argv[2]), True) else 1
    mode, checkout, revision, path, live, verify = sys.argv[1:]
    stamp_path = Path(path)
    try:
        stamp = json.loads(stamp_path.read_text())
        if not isinstance(stamp, dict):
            stamp = {}
    except (ValueError, OSError):
        stamp = {}
    manifest = verified_manifest(Path(live), verify == "1")
    inputs = fingerprint(Path(checkout), revision)
    if mode == "reuse":
        return 0 if reusable(stamp, inputs, manifest, time.time()) else 1
    if mode not in ("built", "reused") or not manifest:
        return 2
    updated = {
        "version": (Path(checkout) / "VERSION").read_text().strip(),
        "source_revision": revision, "generated_at": datetime.now(UTC).isoformat(),
        "live_inputs": inputs, "live_manifest": manifest,
        "live_built_epoch": time.time() if mode == "built" else stamp.get("live_built_epoch", 0),
    }
    tmp = stamp_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(updated, indent=2) + "\n")
    tmp.chmod(0o644)
    tmp.replace(stamp_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
