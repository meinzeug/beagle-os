from __future__ import annotations

import fcntl
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable


def _unlink_if_present(path: Path, removed: list[str]) -> None:
    candidate = Path(path)
    if not candidate.exists():
        return
    candidate.unlink(missing_ok=True)
    removed.append(str(candidate))


def _rmtree_if_present(path: Path, removed: list[str]) -> None:
    candidate = Path(path)
    if not candidate.exists():
        return
    shutil.rmtree(candidate, ignore_errors=True)
    if not candidate.exists():
        removed.append(str(candidate))


@contextmanager
def vm_lifecycle_lock(data_dir: Path):
    with (data_dir / "vm-lifecycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def revoke_vm_tokens(vmid, node, token_dirs, load_json_file):
    device_ids = set()
    for directory in token_dirs:
        for path in directory.glob("*.json"):
            record = load_json_file(path, None)
            if not isinstance(record, dict) or str(record.get("vmid")) != str(vmid) or record.get("node") != node:
                continue
            device_id = str(record.get("endpoint_id") or "")
            if record.get("role") == "thin-client" and device_id and device_id != "thin-client-installer":
                device_ids.add(device_id)
            path.unlink(missing_ok=True)
    return device_ids


def cleanup_vm_runtime_artifacts(
    *,
    vmid: int,
    actions_dir: Path,
    endpoints_dir: Path,
    installer_prep_dir: Path,
    load_json_file: Callable[[Path, Any], Any],
    ubuntu_beagle_tokens_dir: Path,
    usb_tunnel_auth_dir: Path,
    vm_secrets_dir: Path,
    node_slug: str = "",
    node: str = "",
) -> list[str]:
    target_vmid = int(vmid)
    prefix = node_slug or "*"
    removed: list[str] = []

    pattern_groups = (
        (Path(endpoints_dir), (f"{prefix}-{target_vmid}.json",)),
        (Path(endpoints_dir) / "guests", (f"{prefix}-{target_vmid}.json",)),
        (Path(installer_prep_dir), (f"{prefix}-{target_vmid}.json", f"{prefix}-{target_vmid}.log")),
        (Path(actions_dir), (f"{prefix}-{target_vmid}-queue.json", f"{prefix}-{target_vmid}-last-result.json")),
        (Path(vm_secrets_dir), (f"{prefix}-{target_vmid}.json", f"{prefix}-{target_vmid}.json.lock")),
        (Path(usb_tunnel_auth_dir), (f"{prefix}-{target_vmid}.pub",)),
    )
    for base_dir, patterns in pattern_groups:
        if not base_dir.exists():
            continue
        for pattern in patterns:
            for path in sorted(base_dir.glob(pattern)):
                _unlink_if_present(path, removed)

    tokens_dir = Path(ubuntu_beagle_tokens_dir)
    if tokens_dir.exists():
        for path in sorted(tokens_dir.glob("*.json")):
            payload = load_json_file(path, None)
            if isinstance(payload, dict) and int(payload.get("vmid", 0) or 0) == target_vmid and (not node or payload.get("node") in (None, node)):
                expected_seed_iso = f"beagle-ubuntu-autoinstall-vm{target_vmid}.iso"
                for key in ("seed_iso", "storage_seed_iso"):
                    seed_iso = Path(str(payload.get(key) or ""))
                    if seed_iso.name == expected_seed_iso:
                        _unlink_if_present(seed_iso, removed)
                _unlink_if_present(path, removed)
                # also remove the companion lock file if it exists
                _unlink_if_present(Path(str(path) + ".lock"), removed)
        _rmtree_if_present(tokens_dir / "seed" / str(target_vmid), removed)

    return removed
