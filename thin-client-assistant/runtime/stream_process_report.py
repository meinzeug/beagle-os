"""Report an active native client and sample the RTT to its streaming peer."""
import ipaddress
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


def peer_address(target):
    try:
        # The launcher accepts both bare addresses and host:port endpoints.
        return str(ipaddress.ip_address(target))
    except ValueError:
        try:
            return str(ipaddress.ip_address(urlsplit("//" + target).hostname or ""))
        except ValueError:
            return None


def peer_rtt(address):
    if not address:
        return {}
    try:
        result = subprocess.run(
            ["ping", "-n", "-c", "1", "-W", "1", "--", address],
            env={**os.environ, "LC_ALL": "C"}, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    match = re.search(r"\btime=([\d.]+) ms", result.stdout) if result.returncode == 0 else None
    return {"rtt_ms": float(match[1]), "rtt_source": "icmp"} if match else {}


def active_client(proc=Path("/proc")):
    for process in proc.glob("[0-9]*"):
        try:
            executable = Path(os.readlink(process / "exe")).name.removesuffix(" (deleted)")
            if executable not in {"beagle-stream", "beagle-stream-client"}:
                continue
            args = (process / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
            if args[1:2] != [b"stream"]:
                continue
            # Field 22 follows the process name, which can contain spaces or parentheses.
            start_ticks = int((process / "stat").read_text().rsplit(")", 1)[1].split()[19])
            boot = next(row for row in (proc / "stat").read_text().splitlines() if row.startswith("btime "))
            started = int(boot.split()[1]) + start_ticks / os.sysconf("SC_CLK_TCK")
            peer = peer_address(os.fsdecode(args[2])) if len(args) > 3 and not args[3].startswith(b"--") else None
            return {"active": True, "pid": int(process.name), "runtime": executable,
                    "started_at": datetime.fromtimestamp(started, timezone.utc).isoformat(timespec="seconds"),
                    "health": peer_rtt(peer)}
        except (OSError, ValueError, IndexError, StopIteration):
            continue
    return {"active": False, "pid": 0, "started_at": "", "runtime": "", "health": {}}


if __name__ == "__main__":
    print(json.dumps(active_client()))
