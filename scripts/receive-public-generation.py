#!/usr/bin/python3
"""Receive a verified immutable Beagle website or update generation over SSH."""
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import sys
import tempfile
from pathlib import Path, PurePosixPath

BASE = Path("/var/lib/beagle-publish")
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?"
STATUS = "beagle-downloads-status.json"
PRE = "beagle-downloads-prerelease-status.json"
BOOT = "pve-thin-client-usb-bootstrap-latest.tar.gz"
PAYLOAD = "pve-thin-client-usb-payload-latest.tar.gz"
SITE_REQUIRED = {
    "index.html", "contact/index.html", "assets/js/contact.js", "assets/js/build-status.js",
    "assets/js/lang.js", "assets/js/docs-search.js", "download/index.html", "docs/index.html",
    "saas/index.html", "about/index.html", "datenschutz/index.html", "impressum/index.html",
    "logo.svg", "styles.css", "assets/img/beagleos-gaming.png",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_manifest(kind):
    buf = sys.stdin.buffer.readline(2_000_001)
    require(buf.endswith(b"\n") and len(buf) <= 2_000_000, "invalid manifest size")
    manifest = json.loads(buf)
    version = manifest["version"]
    require(isinstance(version, str) and re.fullmatch(VERSION, version), "invalid version")
    records = manifest["files"]
    require(isinstance(records, list) and 1 <= len(records) <= 5000, "invalid file count")
    result = {}
    prefix = f"prereleases/{version}/" if "-" in version else ""
    for entry in records:
        name, sha, size = entry
        require(isinstance(name, str) and len(name) <= 400 and name not in result, "invalid filename")
        parts = name.split("/")
        require(all(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]*", p) for p in parts), "unsafe filename")
        if kind == "site":
            require(parts[0] not in {"deploy", "scripts","beagle-updates"}, "non-public site file")
        elif prefix and name != PRE:
            require(name.startswith(prefix) and "/" not in name[len(prefix):], "invalid prerelease path")
        else:
            require(len(parts) == 1, "invalid stable path")
        require(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha), "invalid digest")
        require(type(size) is int and 0 <= size <= 8 * 1024**3, "invalid file size")
        result[name] = [sha, size]
    if kind == "site":
        require(SITE_REQUIRED <= set(result), "website is missing a required production feature")
    else:
        status = PRE if prefix else STATUS
        require(all(prefix + n in result for n in ("SHA256SUMS", PAYLOAD, BOOT, "beagle-os-installer-amd64.iso", "beagle-os-server-installer-amd64.iso", "Debian-1301-trixie-amd64-beagle-server.tar.gz")) and status in result, "incomplete update generation")
    return version, result


def import_index(current):
    metadata = current.parent / "index.json"
    if metadata.exists():
        return json.loads(metadata.read_text())
    result = {}
    for path in current.rglob("*"):
        if path.is_file() and not path.is_symlink():
            result[str(path.relative_to(current))] = [digest(path), path.stat().st_size]
    return result


def plan_response(missing, source):
    if os.environ.get("BEAGLE_PUBLISH_HTTP") == "1":
        return {"generation": source.parent.name, "missing": list(missing)}
    return list(missing)


def receive_files(target, incoming, available, missing, kind, current, previous):
    # The client transmits exactly one raw byte stream for every requested digest.
    sys.stdout.write(json.dumps(plan_response(missing, current)) + "\n")
    sys.stdout.flush()
    for sha, (name, size) in missing.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        measured = hashlib.sha256()
        with path.open("xb") as out:
            remaining = size
            while remaining:
                chunk = sys.stdin.buffer.read(min(1024 * 1024, remaining))
                require(chunk, "truncated upload")
                out.write(chunk)
                measured.update(chunk)
                remaining -= len(chunk)
            out.flush()
            os.fsync(out.fileno())
        require(sha == measured.hexdigest(), "uploaded data failed SHA-256 verification")
        if kind == "updates" and path.suffix == ".sh":
            path.chmod(0o755)
        available[(sha, size)] = path
    for name, (sha, size) in incoming.items():
        path = target / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            source = ((current / name).resolve(strict=True) if previous.get(name) == [sha, size]
                      else available[(sha, size)])
            if kind == "updates" and bool(source.stat().st_mode & 0o111) != (path.suffix == ".sh"):
                shutil.copyfile(source, path)
                path.chmod(0o755 if path.suffix == ".sh" else 0o644)
            else:
                os.link(source, path)
    if kind == "updates":
        for name, info in incoming.items():
            path = target / name
            if path.name == BOOT:
                payload = str((path.parent / PAYLOAD).relative_to(target))
                require(incoming.get(payload) == info, "bootstrap alias differs from the payload")
                path.unlink()
                path.symlink_to(PAYLOAD)
    require(not sys.stdin.buffer.read(1), "unexpected trailing data")


def verify(kind, version, root, active_records):
    if kind == "site":
        require("data-contact-form" in (root / "contact/index.html").read_text(), "missing contact form")
        script = (root / "assets/js/contact.js").read_text()
        require("/contact/send" in script and "/contact/token" in script, "missing contact submission")
        require("beagle-updates" in (root / "download/index.html").read_text(), "missing download status handling")
        return
    pre = "-" in version
    payload = json.loads((root / (PRE if pre else STATUS)).read_text())
    require(payload["version"] == version and payload["channel"] == ("prerelease" if pre else "stable"), "wrong release metadata")
    files = root / "prereleases" / version if pre else root
    for label in ("payload", "installer_iso", "server_installer_iso", "server_installimage"):
        name = payload[f"{label}_filename"]
        require(PurePosixPath(name).name == name and (files / name).is_file(), "missing status asset")
        require(payload[f"{label}_size"] == (files / name).stat().st_size, "status size mismatch")
        # Incoming objects were checked while being written; imported hashes are measured once.
        require(active_records[str((files/name).relative_to(root))][0] == payload[f"{label}_sha256"], "status digest mismatch")
    for line in (files / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split(maxsplit=1)
        name = name.lstrip("*")
        name = name.removeprefix("dist/")
        require(PurePosixPath(name).name == name and re.fullmatch(r"[0-9a-f]{64}", sha), "invalid SHA256SUMS")
        key = str((files / name).relative_to(root))
        if key in active_records:
            require(active_records[key][0] == sha, "SHA256SUMS mismatch")


def publish(folder, kind, plan_only=False):
    version, incoming = read_manifest(kind)
    current_link = folder / "current"
    require(current_link.is_symlink(), "initial generation not installed")
    current = current_link.resolve(strict=True)
    require(current.parent.parent == folder and current.name == "files", "invalid active generation")
    # A runner cancellation or power loss can leave an inactive partial tree.
    for stale in folder.glob("generation-*"):
        if stale != current.parent and stale.is_dir() and not stale.is_symlink():
            shutil.rmtree(stale)
    previous = import_index(current)
    # Preserve the hidden historical migration files. New website publications
    # never accept hidden files or infrastructure changes through the site key.
    keep = {n: v for n, v in previous.items() if n.startswith(".")} if kind == "site" else {}
    if kind == "updates":
        if "-" in version:
            prefix = f"prereleases/{version}/"
            keep = {n: v for n, v in previous.items() if not n.startswith(prefix) and n != PRE}
        else:
            keep = {n: v for n, v in previous.items() if n.startswith("prereleases/") or n == PRE}
    active_records = {**keep, **incoming}
    available = {(sha, size): (current / n).resolve(strict=True) for n, (sha, size) in previous.items()}
    missing = {sha: (n, size) for n, (sha, size) in incoming.items() if (sha, size) not in available}
    # Different executable modes need separate inodes even for identical
    # bytes. Count all such copies conservatively before reading any payload.
    additional_modes = 0
    if kind == "updates":
        for name, (sha, size) in incoming.items():
            src = ((current / name).resolve(strict=True) if previous.get(name) == [sha, size]
                   else available.get((sha, size)))
            source_executable = bool(src.stat().st_mode & 0o111) if src else missing[sha][0].endswith(".sh")
            if source_executable != name.endswith(".sh"):
                additional_modes += size
    required = sum(size for _, size in missing.values()) + additional_modes + (len(active_records) + 32) * 8192 + 1024**3
    free = shutil.disk_usage(folder).free
    require(free >= required, f"need {required} bytes including a 1 GiB operating reserve, {free} available; increase disk capacity and retry")
    if plan_only:
        print(json.dumps(plan_response(missing, current)), flush=True)
        return
    generation = Path(tempfile.mkdtemp(prefix="generation-", dir=folder))
    switched = False
    try:
        generation.chmod(0o755)
        files = generation / "files"
        files.mkdir()
        for name in keep:
            dest = files / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if (current / name).is_symlink():
                dest.symlink_to(os.readlink(current / name))
            else:
                os.link(current / name, dest)
        receive_files(files, incoming, available, missing, kind, current, previous)
        verify(kind, version, files, active_records)
        (generation / "index.json").write_text(json.dumps(active_records))
        (generation / "version").write_text(version + "\n")
        link = generation / "link"
        link.symlink_to(generation.name + "/files")
        os.replace(link, current_link)
        switched = True
        print("Published " + kind + " " + version, flush=True)
    finally:
        if not switched:
            shutil.rmtree(generation)
    # Only managed generations become disposable. The production rollback is on STRATO.
    if current.parent.name.startswith("generation-"):
        shutil.rmtree(current.parent)


def abort_publication(signum, frame):
    raise SystemExit(1)


def main():
    signal.signal(signal.SIGTERM, abort_publication)
    os.umask(0o022)
    command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    scope = sys.argv[1]
    require(scope in {"site", "all"}, "invalid key scope")
    if command == "beagle-publish-check":
        print(f"Beagle publisher ready ({scope})")
        return
    if command == "beagle-site-version":
        print(((BASE / "site" / "current").resolve(strict=True).parent / "version").read_text().strip())
        return
    if command == "beagle-verify-updates" and scope == "all":
        folder = BASE / "updates"
        with (folder / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            current = (folder / "current").resolve(strict=True)
            index = import_index(current)
            for name, (sha, size) in index.items():
                path = current / name
                require(path.stat().st_size == size and digest(path) == sha, "invalid asset: " + name)
            version = json.loads((current / STATUS).read_text())["version"]
            verify("updates", version, current, index)
            print(f"Verified {len(index)} active update files and stable channel {version}")
        return
    kind = {"beagle-publish-site": "site", "beagle-publish-updates": "updates",
            "beagle-plan-site": "site", "beagle-plan-updates": "updates"}.get(command)
    require(kind and (kind == "site" or scope == "all"), "command not allowed")
    folder = BASE / kind
    plan_only = command.startswith("beagle-plan-")
    # Serialize both channels' disk reservations, including local SSH publishers.
    with (BASE / ".publish.lock").open("a") as storage, (folder / ".lock").open("a") as lock:
        fcntl.flock(storage, fcntl.LOCK_EX)
        fcntl.flock(lock, fcntl.LOCK_EX)
        publish(folder, kind, plan_only)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Publication failed: {error}", file=sys.stderr)
        sys.exit(1)
