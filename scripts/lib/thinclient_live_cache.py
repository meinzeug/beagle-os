"""Reuse recent live images when only host-side packaging inputs changed."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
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


def verified_manifest(live: Path, verify_contents: bool) -> str:
    try:
        manifest = (live / "SHA256SUMS").read_bytes()
        checksums = {}
        for line in manifest.decode("ascii").splitlines():
            match = re.fullmatch(r"([0-9a-f]{64})  ([a-z.0-9]+)", line)
            if not match or match[2] in checksums:
                return ""
            checksums[match[2]] = match[1]
        if set(checksums) != LIVE_FILES:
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
        "source_revision": revision, "generated_at": datetime.now(timezone.utc).isoformat(),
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
