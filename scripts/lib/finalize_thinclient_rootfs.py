"""Remove live-build's temporary build environment from a staged Debian root."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HOSTNAME_STUB = b'#!/bin/sh\n\necho "localhost.localdomain"\n'
POLICY_STUB = b'#!/bin/sh\necho "All runlevel operations denied by policy" >&2\nexit 101\n'
HOSTS = b"""127.0.0.1 localhost
127.0.1.1 beagle-os
::1 localhost ip6-localhost ip6-loopback
ff02::1 ip6-allnodes
ff02::2 ip6-allrouters
"""
TOOLS = ("usr/bin/hostname", "usr/sbin/start-stop-daemon")
SUFFIXES = (".distrib", ".distrib.usr-is-merged")


def is_stub(path: Path, data: bytes) -> bool:
    return not path.is_symlink() and path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data


def needs_cleanup(root: Path) -> bool:
    return (
        any((root / (tool + suffix)).exists() for tool in TOOLS for suffix in SUFFIXES)
        or (root / "usr/sbin/start-stop-daemon").is_symlink()
        or is_stub(root / "usr/bin/hostname", HOSTNAME_STUB)
        or is_stub(root / "usr/sbin/policy-rc.d", POLICY_STUB)
        or (root / "etc/dpkg/dpkg.cfg.d/live-build").exists()
        or (root / "etc/hosts.orig").exists()
        or (root / "etc/resolv.conf.orig").exists()
    )


def restore(root: Path, name: str, *, required: bool = False) -> None:
    target = root / name
    originals = [target.with_name(target.name + suffix) for suffix in SUFFIXES]
    if any(path.is_symlink() for path in originals):
        raise ValueError(f"Unexpected symlink for the original {name}")
    saved = [path for path in originals if path.is_file()]
    if len(saved) > 1:
        raise ValueError(f"Ambiguous packaged executables for {name}")
    if saved:
        saved[0].replace(target)
    elif target.is_symlink() and os.readlink(target) == "/bin/true":
        target.unlink()
    if required:
        if target.is_symlink() or not target.is_file() or not os.access(target, os.X_OK):
            raise ValueError(f"Missing packaged executable {name}")
        with target.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                raise ValueError(f"Build stub still present at {name}")


def remove_diversion(root: Path, name: str, suffix: str) -> None:
    # Only the staged dpkg database is used. Do not execute programs from the image.
    subprocess.run(
        ["dpkg-divert", f"--root={root}", "--local", "--quiet", "--no-rename",
         "--remove", "--divert", "/" + name + suffix, "/" + name],
        check=True,
    )


def finalize(directory: Path) -> None:
    root = directory.resolve(strict=True)
    if root == Path("/") or not (root / "var/lib/dpkg/status").is_file():
        raise ValueError("Expected a separate Debian root filesystem")
    for folder in ("usr/bin", "usr/sbin", "etc", "etc/dpkg/dpkg.cfg.d", "var/lib/dpkg"):
        path = root / folder
        if not path.is_dir() or path.resolve() != path:
            raise ValueError(f"Unsafe staging directory {path}")
    if (root / "var/lib/dpkg/diversions").is_symlink():
        raise ValueError("Unexpected dpkg database symlink")
    cleanup = needs_cleanup(root)
    for name in TOOLS:
        restore(root, name, required=True)
    if not cleanup:
        return

    # live-build diverts both the historical and merged-/usr package paths.
    for name in TOOLS:
        remove_diversion(root, name.removeprefix("usr/"), ".distrib.usr-is-merged")
        remove_diversion(root, name, ".distrib")
    restore(root, "usr/sbin/flash-kernel")
    remove_diversion(root, "usr/sbin/flash-kernel", ".distrib")
    policy = root / "usr/sbin/policy-rc.d"
    if is_stub(policy, POLICY_STUB):
        policy.unlink()
        restore(root, "usr/sbin/policy-rc.d")
        remove_diversion(root, "usr/sbin/policy-rc.d", ".distrib")
    (root / "etc/dpkg/dpkg.cfg.d/live-build").unlink(missing_ok=True)

    # live-build appends the builder's host table and copies its resolver
    # settings. The live system obtains its name and DNS at boot.
    for name, content in (("hosts", HOSTS), ("hostname", b"beagle-os\n"), ("resolv.conf", b"")):
        path = root / "etc" / name
        path.with_name(name + ".orig").unlink(missing_ok=True)
        if name == "resolv.conf" and path.is_symlink():
            continue
        path.unlink(missing_ok=True)
        path.write_bytes(content)
        path.chmod(0o644)


if __name__ == "__main__":
    if sys.argv[1] == "--check":
        sys.exit(int(needs_cleanup(Path(sys.argv[2]))))
    finalize(Path(sys.argv[1]))
