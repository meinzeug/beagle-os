#!/usr/bin/env python3
"""Upload only missing SHA-256 objects through the production SSH forced command."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("site", "updates"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("version")
    parser.add_argument("target")
    args = parser.parse_args()
    host = args.target.split(":", 1)[0]
    if not host or host.startswith("-") or "/" in host or any(c.isspace() for c in host):
        parser.error("invalid SSH destination")
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
           "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=5",
           "-o", "UserKnownHostsFile=" + os.environ.get("BEAGLE_SSH_KNOWN_HOSTS_FILE", str(Path.home()/".ssh/known_hosts")),
           "-i", os.environ.get("BEAGLE_SSH_KEY_FILE", str(Path.home()/".ssh/id_ed25519")), host,
           "beagle-publish-" + args.kind]
    root = args.directory.resolve(strict=True)
    by_hash = {}
    files = []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root)
        if path.is_symlink() and (args.kind != "updates" or name.name != "pve-thin-client-usb-bootstrap-latest.tar.gz"
                                 or os.readlink(path) != "pve-thin-client-usb-payload-latest.tar.gz"):
            raise ValueError(f"Unexpected symlink {name}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Unexpected file type {name}")
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        by_hash[sha] = path
        files.append([str(name), sha, path.stat().st_size])
    if os.environ.get("BEAGLE_PUBLISH_TOKEN"):
        from public_https import publish
        print(publish(args.kind, args.version, files, by_hash))
        return
    with subprocess.Popen(ssh, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write((json.dumps({"version": args.version, "files": files}) + "\n").encode())
            proc.stdin.flush()
            reply = proc.stdout.readline(2_000_000)
            if not reply:
                raise SystemExit("SSH receiver did not return an upload plan")
            requested = json.loads(reply)
            for sha in requested:
                with by_hash[sha].open("rb") as stream:
                    shutil.copyfileobj(stream, proc.stdin, 1024 * 1024)
            proc.stdin.close()
            message = proc.stdout.read(4096).decode().strip()
            if proc.wait() != 0:
                raise SystemExit("SSH publication failed")
            print(message)
        finally:
            if not proc.stdin.closed:
                proc.stdin.close()


if __name__ == "__main__":
    main()
