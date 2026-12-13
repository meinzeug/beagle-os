#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${PVE_DCV_CONFIG_DIR:-/etc/beagle}"
HOST_ENV_FILE="${PVE_DCV_HOST_ENV_FILE:-$CONFIG_DIR/host.env}"
PROXY_ENV_FILE="${PVE_DCV_PROXY_ENV_FILE:-$CONFIG_DIR/beagle-proxy.env}"
STATUS_DIR="${PVE_DCV_STATUS_DIR:-/var/lib/beagle}"
REFRESH_STATUS_FILE="$STATUS_DIR/refresh.status.json"
REFRESH_HISTORY_FILE="$STATUS_DIR/artifact-build-history.json"
DOWNLOAD_STATUS_FILE="$ROOT_DIR/dist/beagle-downloads-status.json"
COMMIT_FILE="$ROOT_DIR/.beagle-installed-commit"
BEAGLE_HOST_PROVIDER="${BEAGLE_HOST_PROVIDER:-beagle}"
REFRESH_STATUS_GROUP="${BEAGLE_CONTROL_USER:-beagle-manager}"

START_TS="$(date +%s)"
BUILD_VERSION="$(tr -d ' \n\r' < "$ROOT_DIR/VERSION" 2>/dev/null || echo unknown)"
BUILD_COMMIT="$(tr -d ' \n\r' < "$COMMIT_FILE" 2>/dev/null || git -C "$ROOT_DIR" rev-parse HEAD 2>/dev/null || true)"
STATUS_RESULT="running"
CURRENT_STEP="init"
CURRENT_PROGRESS=0
CURRENT_MESSAGE="Artifact-Refresh initialisiert ..."
ERROR_EXCERPT=""
CURRENT_ACTIVITY=""
STATUS_HEARTBEAT_PID=""

write_status_payload() {
  local status="$1"
  local end_ts duration

  end_ts="$(date +%s)"
  duration="$(( end_ts - START_TS ))"

  install -d -m 0755 "$STATUS_DIR"
  python3 - "$REFRESH_STATUS_FILE" "$REFRESH_HISTORY_FILE" "$status" "$BUILD_VERSION" "$BUILD_COMMIT" "$START_TS" "$end_ts" "$duration" "$CURRENT_STEP" "$CURRENT_PROGRESS" "$CURRENT_MESSAGE" "$ERROR_EXCERPT" "$CURRENT_ACTIVITY" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

path = Path(sys.argv[1])
history_path = Path(sys.argv[2])
status = sys.argv[3]
version = sys.argv[4]
build_commit = sys.argv[5]
started = int(sys.argv[6])
ended = int(sys.argv[7])
duration = int(sys.argv[8])
step = sys.argv[9]
progress = int(sys.argv[10])
message = sys.argv[11]
error_excerpt = sys.argv[12]
activity = json.loads(sys.argv[13] or "{}")
started_at = datetime.fromtimestamp(started, timezone.utc).isoformat()
if activity:
    # Packaging resumes after the live build. Don't reset progress to the
    # parent's earlier milestone or lose the phase between two subprocesses.
    try:
        last = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    if (isinstance(last, dict) and last.get("status") == "running"
            and last.get("started_at") == started_at and last.get("build_commit") == build_commit):
        if type(last.get("progress")) is int:
            progress = max(progress, last["progress"])
        if not activity.get("step") and isinstance(last.get("build_activity"), dict):
            activity = {**last["build_activity"], **activity}
    step = activity.get("step", step)
    progress = max(progress, activity.get("progress", 0))
    message = activity.get("label", message)
    activity["progress"] = progress
updated_at = datetime.fromtimestamp(ended, timezone.utc).isoformat()

payload = {
    "status": status,
    "version": version,
    "build_commit": build_commit,
    "step": step,
    "progress": progress,
    "message": message,
    "last_result": status,
    "started_at": started_at,
    "updated_at": updated_at,
    "duration_seconds": duration,
}
if status in {"ok", "failed"}:
    payload["finished_at"] = updated_at
if error_excerpt:
    payload["error_excerpt"] = error_excerpt
if activity:
    payload["build_activity"] = dict(activity, running=status == "running", elapsed_seconds=duration)
path.write_text(json.dumps(payload, indent=2) + "\n")

try:
  history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.is_file() else []
except (OSError, json.JSONDecodeError):
  history = []
if not isinstance(history, list):
  history = []
entry = {
  "status": status,
  "version": version,
  "build_commit": build_commit,
  "step": step,
  "progress": progress,
  "message": message,
  "started_at": started_at,
  "updated_at": updated_at,
  "finished_at": payload.get("finished_at", ""),
}
previous = history[-1] if history else {}
if not previous or any(previous.get(key) != entry.get(key) for key in ("status", "build_commit", "step", "message")):
  history.append(entry)
else:
  previous.update(entry)
history_path.write_text(json.dumps(history[-120:], indent=2) + "\n", encoding="utf-8")
PY
  if getent group "$REFRESH_STATUS_GROUP" >/dev/null 2>&1; then
    chgrp "$REFRESH_STATUS_GROUP" "$REFRESH_STATUS_FILE" || true
  fi
  chmod 0640 "$REFRESH_STATUS_FILE" || true
  if getent group "$REFRESH_STATUS_GROUP" >/dev/null 2>&1; then
    chgrp "$REFRESH_STATUS_GROUP" "$REFRESH_HISTORY_FILE" || true
  fi
  chmod 0640 "$REFRESH_HISTORY_FILE" || true
}

write_refresh_status() {
  write_status_payload "$STATUS_RESULT"
}

update_refresh_step() {
  CURRENT_STEP="$1"
  CURRENT_PROGRESS="$2"
  CURRENT_MESSAGE="$3"
  CURRENT_ACTIVITY=""
  write_status_payload "running"
}

refresh_status_heartbeat() {
  while true; do
    # $$ remains the refresh parent inside this background subshell.
    CURRENT_ACTIVITY="$(python3 "$ROOT_DIR/scripts/lib/artifact_activity.py" "$$" || true)"
    write_status_payload "running"
    sleep 10
  done
}

start_refresh_heartbeat() {
  refresh_status_heartbeat &
  STATUS_HEARTBEAT_PID="$!"
}

stop_refresh_heartbeat() {
  if [[ -n "$STATUS_HEARTBEAT_PID" ]] && kill -0 "$STATUS_HEARTBEAT_PID" >/dev/null 2>&1; then
    kill "$STATUS_HEARTBEAT_PID" >/dev/null 2>&1 || true
    wait "$STATUS_HEARTBEAT_PID" >/dev/null 2>&1 || true
  fi
  STATUS_HEARTBEAT_PID=""
}

write_download_status_placeholder() {
  local version status_url
  # The refresh service runs with UMask=0077. Both nginx and the control
  # plane must be able to traverse the publication root from the first boot.
  install -d -m 0755 "${DOWNLOAD_STATUS_FILE%/*}"
  [[ -f "$DOWNLOAD_STATUS_FILE" ]] && return 0

  version="$(tr -d ' \n\r' < "$ROOT_DIR/VERSION" 2>/dev/null || echo unknown)"
  status_url="${PVE_DCV_DOWNLOADS_BASE_URL%/}/beagle-downloads-status.json"

  python3 - "$DOWNLOAD_STATUS_FILE" "$version" "$PVE_DCV_PROXY_SERVER_NAME" "$PVE_DCV_PROXY_LISTEN_PORT" "$PVE_DCV_DOWNLOADS_PATH" "$status_url" "$CURRENT_MESSAGE" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

path = Path(sys.argv[1])
payload = {
    "version": sys.argv[2],
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "server_name": sys.argv[3],
    "listen_port": int(sys.argv[4]),
    "downloads_path": sys.argv[5],
    "status_url": sys.argv[6],
    "status": "refreshing",
    "message": sys.argv[7],
}
path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
PY
  if getent group "$REFRESH_STATUS_GROUP" >/dev/null 2>&1; then
    chgrp "$REFRESH_STATUS_GROUP" "$DOWNLOAD_STATUS_FILE" || true
  fi
  chmod 0644 "$DOWNLOAD_STATUS_FILE" || true
}

capture_refresh_error() {
  local failed_command
  failed_command="${BASH_COMMAND:-unknown command}"
  ERROR_EXCERPT="Command failed: ${failed_command:0:360}"
  CURRENT_MESSAGE="Fehler bei Schritt '$CURRENT_STEP'."
  STATUS_RESULT="failed"
}

ensure_root() {
  if [[ "${EUID}" -eq 0 ]]; then
    return 0
  fi

  if command -v sudo >/dev/null 2>&1; then
    exec sudo \
      PVE_DCV_CONFIG_DIR="$CONFIG_DIR" \
      PVE_DCV_HOST_ENV_FILE="$HOST_ENV_FILE" \
      BEAGLE_HOST_PROVIDER="$BEAGLE_HOST_PROVIDER" \
      "$0" "$@"
  fi

  echo "This command must run as root or use sudo." >&2
  exit 1
}

load_host_env() {
  if [[ -f "$HOST_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$HOST_ENV_FILE"
  fi
  if [[ -f "$PROXY_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$PROXY_ENV_FILE"
  fi
}

trap 'capture_refresh_error; stop_refresh_heartbeat' ERR
trap 'stop_refresh_heartbeat; write_refresh_status' EXIT

ensure_root "$@"
load_host_env

update_refresh_step "preflight" 5 "Host-Umgebung und Download-Variablen werden vorbereitet ..."

export PVE_DCV_PROXY_SERVER_NAME="${PVE_DCV_PROXY_SERVER_NAME:-$(hostname -f 2>/dev/null || hostname)}"
export PVE_DCV_PROXY_LISTEN_PORT="${PVE_DCV_PROXY_LISTEN_PORT:-443}"
export PVE_DCV_DOWNLOADS_PATH="${PVE_DCV_DOWNLOADS_PATH:-/beagle-downloads}"
PVE_DCV_DOWNLOADS_BASE_URL="$(
  if [[ "${PVE_DCV_PROXY_LISTEN_PORT:-443}" == "443" ]]; then
    printf 'https://%s%s\n' "${PVE_DCV_PROXY_SERVER_NAME}" "${PVE_DCV_DOWNLOADS_PATH}"
  else
    printf 'https://%s:%s%s\n' "${PVE_DCV_PROXY_SERVER_NAME}" "${PVE_DCV_PROXY_LISTEN_PORT}" "${PVE_DCV_DOWNLOADS_PATH}"
  fi
)"
export PVE_DCV_DOWNLOADS_BASE_URL
export BEAGLE_HOST_PROVIDER="${BEAGLE_HOST_PROVIDER:-beagle}"

update_refresh_step "prepare-host-downloads" 20 "Host-Downloads, Statusdateien und Installer-Launcher werden abgeglichen ..."
write_download_status_placeholder
start_refresh_heartbeat
BEAGLE_ARTIFACT_LOCK_SKIP_IF_BUSY=1 \
  "$ROOT_DIR/scripts/prepare-host-downloads.sh"
stop_refresh_heartbeat

update_refresh_step "finalize" 95 "Artefakte werden abgeschlossen und Statusdateien geschrieben ..."
STATUS_RESULT="ok"
CURRENT_PROGRESS=100
CURRENT_MESSAGE="Host-Artefakte erfolgreich aktualisiert."

echo "Refreshed hosted artifacts under $ROOT_DIR/dist"
