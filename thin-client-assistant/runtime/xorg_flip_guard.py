"""Recover AMDGPU Present flip storms on the thin client's local X display."""

import os
import pwd
import re
import stat
import subprocess
import time
from pathlib import Path

XORG_LOG = Path("/var/log/Xorg.0.log")
LOG_LIMIT = 16 * 1024 * 1024
KEEP_HEAD = 128 * 1024
KEEP_TAIL = 32 * 1024
MAX_AGE = 45  # seconds, about three heartbeat intervals
MIN_FAILURES = 8


def flip_storm(path: Path) -> bool:
    """Reclaim only confirmed floods, even if the display is unreachable."""
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            return False
        # Xorg keeps an open fd without O_APPEND. Its next write after a trim
        # may leave a sparse hole. Count allocated blocks, not apparent length.
        oversized = (
            info.st_blocks * 512 >= LOG_LIMIT and info.st_size > KEEP_HEAD + KEEP_TAIL
        )
        recent = time.time() - info.st_mtime <= MAX_AGE
        if not (recent or oversized):
            return False
        tail = os.pread(fd, KEEP_TAIL, max(0, info.st_size - KEEP_TAIL))
        if (
            len(re.findall(rb"AMDGPU\(\d+\): Page flip failed: Invalid argument", tail))
            < MIN_FAILURES
        ):
            return False
        failures = re.findall(
            rb"\[ *(\d+\.\d+)\] \(EE\) AMDGPU\(\d+\): present flip failed", tail
        )
        if len(failures) < MIN_FAILURES:
            return False
        if oversized:
            os.ftruncate(fd, KEEP_HEAD)
            os.pwrite(
                fd,
                b"\n[Beagle OS] Repeated AMDGPU flip errors omitted\n" + tail,
                KEEP_HEAD,
            )
            print("Trimmed repeated AMDGPU flip errors from Xorg.0.log")
        # A later hotplug or our own trim changes mtime. Require a fresh burst
        # by the server's monotonic timestamps before changing a display.
        return (
            recent and 0 <= time.monotonic() - float(failures[-MIN_FAILURES]) <= MAX_AGE
        )
    finally:
        os.close(fd)


def auto_outputs(properties: str) -> list[str]:
    """Only active outputs advertising TearFree in automatic mode are eligible."""
    outputs = []
    active = None
    for line in properties.splitlines():
        if not line.startswith((" ", "\t")):
            match = re.match(
                r"^([A-Za-z0-9][\w.-]*) connected (?:primary )?\d+x\d+[+-]\d+[+-]\d+\b",
                line,
            )
            active = match[1] if match else None
        elif active and line.strip() == "TearFree: auto":
            outputs.append(active)
    return outputs


def enable_tearfree() -> None:
    # Never connect a privileged X client to the user's X server.
    account = pwd.getpwnam("thinclient")
    if not account.pw_uid:
        return

    def xrandr(*args: str) -> str:
        return subprocess.run(
            ["/usr/bin/xrandr", *args],
            user=account.pw_uid,
            group=account.pw_gid,
            extra_groups=[],
            env={
                "DISPLAY": ":0",
                "XAUTHORITY": account.pw_dir + "/.Xauthority",
                "LC_ALL": "C",
            },
            capture_output=True,
            text=True,
            check=True,
            timeout=2,
        ).stdout

    outputs = auto_outputs(xrandr("--current", "--props"))
    if outputs:
        args = [
            arg
            for output in outputs
            for arg in ("--output", output, "--set", "TearFree", "on")
        ]
        xrandr(*args)
        print("AMDGPU flip errors detected, enabled TearFree on", ", ".join(outputs))


def main() -> None:
    try:
        if flip_storm(XORG_LOG):
            enable_tearfree()
    except (OSError, KeyError, subprocess.SubprocessError):
        # Display and session may disappear between checks. Retry next heartbeat.
        return


if __name__ == "__main__":
    main()
