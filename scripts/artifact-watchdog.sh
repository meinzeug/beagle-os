#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SETTINGS_FILE="${BEAGLE_SETTINGS_FILE:-${BEAGLE_MANAGER_DATA_DIR:-/var/lib/beagle/beagle-manager}/server-settings.json}"
STATUS_DIR="${BEAGLE_STATUS_DIR:-/var/lib/beagle}"
STATUS_FILE="$STATUS_DIR/artifact-watchdog-status.json"
REFRESH_STATUS_FILE="$STATUS_DIR/refresh.status.json"
REPO_STATUS_FILE="$STATUS_DIR/repo-auto-update-status.json"
DIST_DIR="${BEAGLE_DIST_DIR:-$ROOT_DIR/dist}"
REFRESH_SERVICE_NAME="${BEAGLE_ARTIFACT_REFRESH_SERVICE:-beagle-artifacts-refresh.service}"

ensure_root() {
  if [[ "${EUID}" -eq 0 ]]; then
    return 0
  fi
  if command -v sudo >/dev/null 2>&1; then
    exec sudo "$0" "$@"
  fi
  echo "This command must run as root or use sudo." >&2
  exit 1
}

ensure_root "$@"
install -d -m 0755 "$STATUS_DIR"

python3 - "$SETTINGS_FILE" "$STATUS_FILE" "$REFRESH_STATUS_FILE" "$REPO_STATUS_FILE" "$DIST_DIR" "$REFRESH_SERVICE_NAME" <<'PY'
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

settings_path = Path(sys.argv[1])
status_path = Path(sys.argv[2])
refresh_status_path = Path(sys.argv[3])
repo_status_path = Path(sys.argv[4])
dist_dir = Path(sys.argv[5])
refresh_service_name = sys.argv[6]

required = [
    "beagle-downloads-status.json",
    "pve-thin-client-live-usb-latest.sh",
    "pve-thin-client-live-usb-latest.ps1",
    "pve-thin-client-usb-installer-latest.sh",
    "pve-thin-client-usb-installer-latest.ps1",
    "pve-thin-client-usb-payload-latest.tar.gz",
]
latest_public = [
    "pve-thin-client-usb-installer-latest.sh",
    "pve-thin-client-usb-installer-latest.ps1",
    "pve-thin-client-live-usb-latest.sh",
    "pve-thin-client-live-usb-latest.ps1",
    "pve-thin-client-usb-payload-latest.tar.gz",
]

def load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def same_commit(left: str, right: str) -> bool:
    left = str(left or "").strip()
    right = str(right or "").strip()
    if not left or not right:
        return False
    return left == right or (len(left) >= 7 and right.startswith(left)) or (len(right) >= 7 and left.startswith(right))

settings = load_json(settings_path)
enabled = bool(settings.get("artifact_watchdog_enabled", True))
max_age_hours = int(settings.get("artifact_watchdog_max_age_hours", 6) or 6)
auto_repair = bool(settings.get("artifact_watchdog_auto_repair", True))
refresh_status = load_json(refresh_status_path)
repo_status = load_json(repo_status_path)
status_json = load_json(dist_dir / "beagle-downloads-status.json")

# The public shell scripts can be intact while a dashboard writer, its
# checksum manifest or the host-built ISO used by the Windows writer is gone.
if status_json:
    required.append("SHA256SUMS")
    for field in ("installer_filename", "live_usb_filename", "installer_windows_filename", "live_usb_windows_filename"):
        name = status_json.get(field)
        if isinstance(name, str) and name and Path(name).name == name:
            required.append(name)
    iso = "beagle-os-installer-amd64.iso"
    try:
        url = urlsplit(str(status_json.get("installer_iso_url") or ""))
        origin = urlsplit(str(status_json.get("status_url") or ""))
        hosted = url.path.endswith("/" + iso) and (
            not url.netloc or url.netloc == origin.netloc or url.hostname == status_json.get("server_name")
        )
    except ValueError:
        hosted = False
    if hosted or (dist_dir / (iso + ".live.sha256")).is_file():
        required.append(iso)


def missing(names):
    unavailable = []
    for name in dict.fromkeys(names):
        path = dist_dir / name
        try:
            if path.is_file() and path.stat().st_size:
                continue
        except OSError:
            pass
        unavailable.append(name)
    return unavailable


now = datetime.now(timezone.utc)
version = ""
try:
    version = (dist_dir.parent / "VERSION").read_text(encoding="utf-8").strip()
except OSError:
    version = ""

versioned = []
if version:
    versioned = [
        f"pve-thin-client-usb-installer-v{version}.sh",
        f"pve-thin-client-usb-installer-v{version}.ps1",
        f"pve-thin-client-live-usb-v{version}.sh",
        f"pve-thin-client-live-usb-v{version}.ps1",
    ]

missing_required = missing(required)
missing_latest = missing(latest_public)
missing_versioned = missing(versioned)
findings: list[str] = []
if not status_json and "beagle-downloads-status.json" not in missing_required:
    findings.append("invalid_downloads_status")
if missing_required:
    findings.append("missing_required:" + ",".join(missing_required))
if missing_latest:
    findings.append("missing_latest:" + ",".join(missing_latest))
if missing_versioned:
    findings.append("missing_versioned:" + ",".join(missing_versioned))

artifact_age_seconds = None
status_mtime = None
try:
    if (dist_dir / "beagle-downloads-status.json").is_file():
        status_mtime = datetime.fromtimestamp((dist_dir / "beagle-downloads-status.json").stat().st_mtime, timezone.utc)
except OSError:
    status_mtime = None

refresh_updated_at = None
if refresh_status.get("updated_at"):
    try:
        refresh_updated_at = datetime.fromisoformat(str(refresh_status["updated_at"]))
    except ValueError:
        refresh_updated_at = None

candidate_times = [item for item in (status_mtime, refresh_updated_at) if item is not None]
if candidate_times:
    latest_time = max(candidate_times)
    artifact_age_seconds = int((now - latest_time).total_seconds())
    if artifact_age_seconds > max_age_hours * 3600:
        findings.append(f"out_of_date:{artifact_age_seconds}")

refresh_state = str(refresh_status.get("status") or "").strip().lower()
refresh_running = refresh_state in {"queued", "running"}
running_build_commit = str(refresh_status.get("build_commit") or "").strip()
# A stable-channel host may deliberately keep an installation newer than the
# last tag. Restarting its build against a remote revision that has not been
# installed kills every long-running first build at the next watchdog tick.
target_commit = str(repo_status.get("current_commit") or "").strip()
try:
    installed = (dist_dir.parent / ".beagle-installed-commit").read_text(encoding="utf-8").strip()
    if installed and all(ch in "0123456789abcdefABCDEF" for ch in installed) and 7 <= len(installed) <= 64:
        target_commit = installed.lower()
except (OSError, UnicodeError):
    pass
repo_state = str(repo_status.get("state") or "").strip().lower()
stale_running_build = refresh_running and running_build_commit and target_commit and not same_commit(running_build_commit, target_commit) and repo_state != "updating"
reaction = "none"
state = "disabled"
message = "Watchdog ist deaktiviert."

if enabled:
    if stale_running_build:
        findings.append(f"stale_running_build:{running_build_commit[:12]}:{target_commit[:12]}")
        state = "drift"
        message = "Laufender Artefakt-Build nutzt nicht mehr den neuesten Commit."
        if auto_repair:
            stop = subprocess.run(["systemctl", "stop", refresh_service_name], capture_output=True, text=True, timeout=90)
            reset = subprocess.run(["systemctl", "reset-failed", refresh_service_name], capture_output=True, text=True, timeout=30)
            start = subprocess.run(["systemctl", "--no-block", "start", refresh_service_name], capture_output=True, text=True, timeout=30)
            if stop.returncode == 0 and start.returncode == 0:
                state = "repairing"
                reaction = "restarted_refresh_for_new_commit"
                message = "Alter Artefakt-Build wurde wegen neuerem Commit gestoppt und neu gestartet."
            else:
                reaction = "restart_refresh_failed"
                message = "Staler Artefakt-Build erkannt, Neustart ist fehlgeschlagen."
                findings.append("restart_error:" + ((stop.stderr or reset.stderr or start.stderr or stop.stdout or start.stdout).strip()[:200]))
        else:
            reaction = "notify_only"
            message = "Staler Artefakt-Build erkannt, Auto-Repair ist deaktiviert."
    elif refresh_running:
        state = "repairing"
        reaction = "refresh_already_running"
        message = "Artifact-Refresh laeuft bereits."
    elif findings:
        state = "drift"
        message = "Artefakt-Drift erkannt."
        if auto_repair:
            result = subprocess.run(
                ["systemctl", "--no-block", "start", refresh_service_name],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                state = "repairing"
                reaction = "started_refresh"
                message = "Artifact-Refresh wegen Drift automatisch gestartet."
            else:
                reaction = "refresh_start_failed"
                message = "Artifact-Refresh konnte nicht automatisch gestartet werden."
                findings.append("auto_repair_error:" + (result.stderr or result.stdout).strip()[:200])
        else:
            reaction = "notify_only"
            message = "Artefakt-Drift erkannt, Auto-Repair ist deaktiviert."
    else:
        state = "healthy"
        message = "Alle Pflichtartefakte sind vorhanden und aktuell."

payload = {
    "enabled": enabled,
    "max_age_hours": max_age_hours,
    "auto_repair": auto_repair,
    "checked_at": now.isoformat(),
    "state": state,
    "reaction": reaction,
    "message": message,
    "findings": findings,
    "artifact_age_seconds": artifact_age_seconds,
    "refresh_status": refresh_state or "unknown",
    "running_build_commit": running_build_commit,
    "target_commit": target_commit,
    "version": version,
    "public_ready": bool(status_json) and not missing_required and not missing_latest and not missing_versioned,
}
status_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
PY

if getent group beagle-manager >/dev/null 2>&1; then
  chgrp beagle-manager "$STATUS_FILE" || true
fi
chmod 0640 "$STATUS_FILE" || true
