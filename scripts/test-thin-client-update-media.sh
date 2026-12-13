#!/usr/bin/env bash
# Exercise the updater on new image files only. No disk or device argument.
set -euo pipefail

[[ "$EUID" == 0 ]] || { echo "Run on an isolated Linux test host as root." >&2; exit 1; }
if [[ $# == 0 ]]; then
  exec unshare --mount --propagation private /bin/bash "$0" --private
fi
[[ $# == 1 && "$1" == --private ]] || exit 2
umask 077
root="$(cd "$(dirname "$0")/.." && pwd -P)"
updater="$root/beagle-os/overlay/usr/local/sbin/beagle-update-client"
test -f "$updater"
work="$(mktemp -d /var/tmp/beagle-slot-check.XXXXXXXX)"
medium="$work/medium"
image="$work/image.raw"
cleanup() {
  if mountpoint -q "$medium"; then
    umount "$medium" || return 1
  fi
  rmdir "$medium"
  rm -f -- "$image"
  rmdir "$work"
}
trap cleanup EXIT
mkdir "$medium"
for fs in vfat ext4; do
  truncate -s 0 "$image"
  truncate -s 96M "$image"
  if [[ "$fs" == vfat ]]; then
    mkfs.vfat -F 32 "$image"
  else
    mkfs.ext4 -q -F "$image"
  fi
  mount -t "$fs" -o loop,nodev,nosuid,noexec "$image" "$medium"
  [[ "$(findmnt -rn -o FSTYPE --mountpoint "$medium")" == "$fs" ]]
  python3 -IB - "$updater" "$medium" "$fs" <<'PY'
import errno
import hashlib
import io
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader("media_updater", sys.argv[1])
spec = importlib.util.spec_from_loader(loader.name, loader)
client = importlib.util.module_from_spec(spec)
loader.exec_module(client)
medium, filesystem = Path(sys.argv[2]), sys.argv[3]
assert medium.is_mount()
client.live_medium = lambda: medium
client.log = lambda *_: None
live = medium / "live"
live.mkdir()
pointer = live / "current"
menu = medium / "boot/grub/grub.cfg"
cmdline = "boot=live pve_thin_client.mode=runtime"
if filesystem == "vfat":
    cmdline += " ip=none pve_thin_client.network_tui=1"
read = Path.read_text
def read_text(path, *args, **kwargs):
    if path == Path("/proc/cmdline"):
        return cmdline
    return read(path, *args, **kwargs)

with patch.object(Path, "read_text", read_text):
    for name in ("vmlinuz", "initrd.img", "filesystem.squashfs"):
        (live / name).write_bytes(b"fixture")
    assert client.ensure_slot_layout({}) == (medium, "a")
    assert not pointer.exists()
    assert client.ensure_slot_layout({}, writable=True) == (medium, "a")
    assert pointer.is_symlink() == (filesystem == "ext4")
    with tempfile.TemporaryDirectory(dir=medium.parent) as tmp:
        # Keep the actual updater's volatile paths and persistent symlinks
        # inside the isolated test tree, including during confirm-boot.
        client.STATE_ROOT = Path(tmp) / "state"
        client.CACHE_ROOT = Path(tmp) / "cache"
        client.STATUS_FILE = client.STATE_ROOT / "status.json"
        client.PREVIOUS_MANIFEST_FILE = client.STATE_ROOT / "install-manifest.previous.json"
        client.STAGED_MANIFEST_FILE = client.STATE_ROOT / "staged-manifest.json"
        client.INSTALL_CONFIG_DIR = Path(tmp) / "config"
        client.PERSISTENT_MIN_FREE_BYTES = 1024 * 1024
        client.boot_mode = lambda: "runtime"
        client.running_build_version = lambda: "1.0"
        client.ensure_dirs()
        assert client.STATE_ROOT.resolve() == client.persistent_state_dir(medium) / "update"
        payload = Path(tmp) / "payload.tar.gz"
        files = {name: b"new " + name.encode() for name in ("vmlinuz", "initrd.img", "filesystem.squashfs")}
        files["SHA256SUMS"] = "".join(f"{hashlib.sha256(body).hexdigest()}  {name}\n"
                                      for name, body in files.items()).encode()
        with tarfile.open(payload, "w:gz") as archive:
            for name, body in files.items():
                entry = tarfile.TarInfo("dist/pve-thin-client-installer/live/" + name)
                entry.size = len(body)
                archive.addfile(entry, io.BytesIO(body))
        client.download_payload = lambda *_: (payload, "2.0")
        state = client.stage_update({"latest_version": "2.0", "available": True,
                                     "payload_sha256": client.sha256sum(payload)}, {})
        assert state["staged_slot"] == "b" and client.linked_slot(pointer) == "a"
        for before, after, switch, version in (("a", "b", client.apply_update, "2.0"),
                                                ("b", "a", client.rollback_update, "1.0")):
            # Exercise each rejection on the real filesystem. The boot
            # pointer and menu must still reference the running system.
            kernel = live / after / "vmlinuz"
            saved, previous_menu = kernel.read_bytes(), menu.read_bytes()
            kernel.write_bytes(b"damaged")
            try:
                switch({})
            except RuntimeError as exc:
                assert "checksum mismatch" in str(exc), exc
            else:
                raise AssertionError("updater selected a corrupt kernel")
            assert client.linked_slot(pointer) == before and menu.read_bytes() == previous_menu
            assert not client.read_pending_install_manifest(medium)
            kernel.write_bytes(saved)
            assert switch({})["next_slot"] == after
            assert client.linked_slot(pointer) == after
            assert client.read_pending_install_manifest(medium)["installed_slot"] == after
            subprocess.run(["grub-script-check", str(menu)], check=True)
            args = next(line.split() for line in menu.read_text().splitlines() if line.strip().startswith("linux "))
            assert args[1] == f"/live/{after}/vmlinuz"
            assert {"ip=none", "systemd.ssh_auto=no", f"live-media-path=/live/{after}"} <= set(args)
            cmdline = " ".join(args[2:])
            state = client.confirm_boot({})
            assert state["current_slot"] == after and state["previous_slot"] == before
            assert state["current_version"] == version
            assert not state["pending_confirm"] and not state["pending_reboot"]
            assert not client.read_pending_install_manifest(medium)
        print("UPDATE_VERIFIED_SWITCH_AND_ROLLBACK", filesystem, flush=True)
    if filesystem == "vfat":
        # Verify the original pointer survives ENOSPC on an actual FAT volume.
        filler = medium / "filler"
        # Large writes can report ENOSPC with a few clusters still free.
        with filler.open("wb", buffering=0) as writer:
            for size in (65536, 512):
                chunk = b"x" * size
                try:
                    while True:
                        assert writer.write(chunk) > 0
                except OSError as exc:
                    assert exc.errno == errno.ENOSPC, exc
            os.fsync(writer.fileno())
        assert os.statvfs(medium).f_bavail == 0, os.statvfs(medium)
        try:
            client.atomic_symlink("b", pointer)
        except OSError as exc:
            assert exc.errno == errno.ENOSPC, exc
        else:
            raise AssertionError("FAT volume did not run out of space")
        assert client.linked_slot(pointer) == "a"
        assert not (live / "current.new").exists()
        filler.unlink()
        print("FAT_FULL_POINTER_PRESERVED", flush=True)
PY
  umount "$medium"
  mount -t "$fs" -o loop,ro,nodev,nosuid,noexec "$image" "$medium"
  if [[ "$fs" == vfat ]]; then
    test "$(cat "$medium/live/current")" = a
  else
    test "$(readlink "$medium/live/current")" = a
  fi
  grep -m1 -E '^[[:space:]]*linux ' "$medium/boot/grub/grub.cfg" | grep -q 'live-media-path=/live/a '
  python3 -IB - "$medium" <<'PY'
import json
import sys
from pathlib import Path

state = Path(sys.argv[1]) / "pve-thin-client/state"
installed = json.loads((state / "install-manifest.json").read_text())
previous = json.loads((state / "install-manifest.previous.json").read_text())
status = json.loads((state / "update/status.json").read_text())
assert (installed["installed_slot"], installed["project_version"]) == ("a", "1.0")
assert (previous["installed_slot"], previous["project_version"]) == ("b", "2.0")
assert (status["current_slot"], status["previous_slot"]) == ("a", "b")
assert not (state / "install-manifest.pending.json").exists()
PY
  umount "$medium"
  echo "UPDATE_BOOT_MEDIA_OK $fs A-B-A"
done
