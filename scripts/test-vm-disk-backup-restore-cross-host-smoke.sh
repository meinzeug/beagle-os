#!/usr/bin/env bash
set -euo pipefail

# test-vm-disk-backup-restore-cross-host-smoke.sh
# Reproducible smoke for BEA-26:
# - Trigger VM-scope backup on source host
# - Validate archive hash on source + destination host
# - Restore archive to destination filesystem
# - Compare source VM disk hash vs restored disk hash
# - Optional boot-check hook on destination host
#
# Requirements:
# - SSH access to source and destination host
# - Beagle control-plane reachable on source host via 127.0.0.1:9088
# - BEAGLE_MANAGER_API_TOKEN present on source host in /etc/beagle/beagle-manager.env
#
# Notes:
# - This script intentionally does not mutate existing production VMs.
# - Optional --boot-check-cmd can run any destination-side command, e.g.
#   virsh start <restored-test-domain>.

SRC_HOST=""
DST_HOST=""
VMID=""
API_URL="http://127.0.0.1:9088"
DST_RESTORE_DIR="/var/restores/beagle-cross-host"
DST_ARCHIVE_DIR="/var/backups/beagle-cross-host"
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10)
BOOT_CHECK_CMD=""
TIMEOUT_SEC=900
POLL_SEC=3

usage() {
  cat <<'EOF'
Usage:
  bash scripts/test-vm-disk-backup-restore-cross-host-smoke.sh \
    --src-host srv1.beagle-os.com \
    --dst-host srv2.beagle-os.com \
    --vmid 100 \
    [--api-url http://127.0.0.1:9088] \
    [--dst-restore-dir /var/restores/beagle-cross-host] \
    [--dst-archive-dir /var/backups/beagle-cross-host] \
    [--boot-check-cmd '/path/to/boot-check "$BEAGLE_RESTORED_DISK"']

Outputs:
  BACKUP_RESTORE_CROSS_HOST_SMOKE=PASS ... on success
  BACKUP_RESTORE_CROSS_HOST_SMOKE=FAIL reason=... on failure
EOF
}

fail() {
  local reason="$1"
  echo "BACKUP_RESTORE_CROSS_HOST_SMOKE=FAIL reason=${reason}"
  exit 1
}

require_cmd() {
  local c="$1"
  command -v "$c" >/dev/null 2>&1 || fail "missing_command_${c}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --src-host) SRC_HOST="$2"; shift 2 ;;
    --dst-host) DST_HOST="$2"; shift 2 ;;
    --vmid) VMID="$2"; shift 2 ;;
    --api-url) API_URL="$2"; shift 2 ;;
    --dst-restore-dir) DST_RESTORE_DIR="$2"; shift 2 ;;
    --dst-archive-dir) DST_ARCHIVE_DIR="$2"; shift 2 ;;
    --boot-check-cmd) BOOT_CHECK_CMD="$2"; shift 2 ;;
    --timeout-sec) TIMEOUT_SEC="$2"; shift 2 ;;
    --poll-sec) POLL_SEC="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) fail "unknown_arg_${1}" ;;
  esac
done

[[ -n "$SRC_HOST" ]] || fail "missing_src_host"
[[ -n "$DST_HOST" ]] || fail "missing_dst_host"
[[ -n "$VMID" ]] || fail "missing_vmid"
[[ "$VMID" =~ ^[0-9]+$ ]] || fail "invalid_vmid"
[[ "$TIMEOUT_SEC" =~ ^[0-9]+$ ]] || fail "invalid_timeout"
[[ "$POLL_SEC" =~ ^[0-9]+$ ]] || fail "invalid_poll_sec"

require_cmd ssh
require_cmd scp
require_cmd python3
require_cmd sha256sum

remote_dst() {
  ssh "${SSH_OPTS[@]}" "$DST_HOST" "$@"
}

# OpenSSH sends one command string to the remote shell.
remote_args() {
  local quoted host=$1
  shift
  printf -v quoted '%q ' "$@"
  ssh "${SSH_OPTS[@]}" "$host" "$quoted"
}

disk_hash() {
  remote_args "$1" sha256sum -- "$2" | cut -d ' ' -f1
}

echo "=== Cross Host VM-Disk Backup/Restore Smoke ==="
echo "src_host=$SRC_HOST dst_host=$DST_HOST vmid=$VMID"

echo "--- [1/9] Resolve source VM disk path via libvirt"
SRC_DISK_PATH=$(remote_args "$SRC_HOST" virsh --connect qemu:///system domblklist "beagle-${VMID}" --details |
  awk '$1 == "file" && $2 == "disk" && !found {sub(/^[[:space:]]*[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+/, ""); print; found=1}')
[[ -n "$SRC_DISK_PATH" ]] || fail "source_disk_not_found"
echo "source_disk_path=$SRC_DISK_PATH"

echo "--- [2/9] Source disk hash"
SRC_DISK_SHA256=$(disk_hash "$SRC_HOST" "$SRC_DISK_PATH")
[[ "$SRC_DISK_SHA256" =~ ^[0-9a-f]{64}$ ]] || fail "source_disk_sha_invalid"
echo "source_disk_sha256=$SRC_DISK_SHA256"

echo "--- [3/9] Trigger vm-scope backup on source host"
source_backup_api() {
  remote_args "$SRC_HOST" bash -s -- "$API_URL" "$VMID" "$1" <<'REMOTE'
set -euo pipefail
source /etc/beagle/beagle-manager.env
token="${BEAGLE_MANAGER_API_TOKEN:-${API_TOKEN:-}}"
[[ -n "$token" ]] || { echo "missing API token" >&2; exit 1; }
endpoint="${1%/}/api/v1"
if [[ "$3" == run ]]; then
  payload=$(printf '{"scope_type":"vm","scope_id":"%s"}' "$2")
  args=(-H 'Content-Type: application/json' -H "Idempotency-Key: restore-smoke-$(cat /proc/sys/kernel/random/uuid)" --data "$payload" "$endpoint/backups/run")
else
  args=("$endpoint/jobs/$3")
fi
printf 'Authorization: Bearer %s\n' "$token" | curl --fail --silent --show-error --max-time 120 --header @- "${args[@]}"
REMOTE
}

# The async API returns a queue ID. Its result contains the distinct snapshot ID.
# Older servers return the finished backup inline.
parse_job() {
  python3 -c '
import json, sys
response = json.load(sys.stdin)
snapshot = (response.get("result") or response).get("job")
if snapshot:
    print(snapshot["status"], snapshot["job_id"], snapshot.get("archive_sha256", ""), snapshot.get("archive", ""), sep="\n")
else:
    print(response.get("status", "pending"), response["job_id"], sep="\n")
'
}
job=$(source_backup_api run | parse_job) || fail "backup_run_request_failed"
echo "--- [4/9] Resolve the completed backup snapshot"
deadline=$((SECONDS + TIMEOUT_SEC))
while true; do
  mapfile -t fields <<< "$job"
  case "${fields[0]}" in
    success) break ;;
    pending|running|queued)
      (( SECONDS < deadline )) || fail "backup_poll_timeout"
      [[ "${fields[1]}" =~ ^[[:alnum:]-]+$ ]] || fail "invalid_queue_job_id"
      sleep "$POLL_SEC"
      job=$(source_backup_api "${fields[1]}" | parse_job) || fail "backup_job_request_failed"
      ;;
    *) fail "backup_job_failed_${fields[0]}" ;;
  esac
done
JOB_ID="${fields[1]}"
[[ "$JOB_ID" =~ ^[[:alnum:]-]+$ ]] || fail "invalid_snapshot_id"
ARCHIVE_SHA256_EXPECTED="${fields[2]:-}"
ARCHIVE_PATH="${fields[3]:-}"
echo "backup_job_id=$JOB_ID"
[[ -n "$ARCHIVE_PATH" ]] || fail "backup_archive_path_missing"
[[ "$ARCHIVE_SHA256_EXPECTED" =~ ^[0-9a-f]{64}$ ]] || fail "backup_archive_sha_missing"
echo "backup_archive_path=$ARCHIVE_PATH"
echo "backup_archive_sha256_expected=$ARCHIVE_SHA256_EXPECTED"

echo "--- [5/9] Verify source archive hash"
ARCHIVE_SHA256_SRC=$(disk_hash "$SRC_HOST" "$ARCHIVE_PATH")
[[ "$ARCHIVE_SHA256_SRC" == "$ARCHIVE_SHA256_EXPECTED" ]] || fail "source_archive_sha_mismatch"

echo "--- [6/9] Copy archive to destination host"
remote_args "$DST_HOST" mkdir -p -- "$DST_ARCHIVE_DIR" "$DST_RESTORE_DIR" || fail "dst_prepare_dirs_failed"
ARCHIVE_BASENAME="$(basename "$ARCHIVE_PATH")"
scp -3 "${SSH_OPTS[@]}" "${SRC_HOST}:${ARCHIVE_PATH}" "${DST_HOST}:${DST_ARCHIVE_DIR}/${ARCHIVE_BASENAME}" >/dev/null 2>&1 || fail "archive_copy_failed"

echo "--- [7/9] Verify destination archive hash"
ARCHIVE_SHA256_DST=$(disk_hash "$DST_HOST" "$DST_ARCHIVE_DIR/$ARCHIVE_BASENAME")
[[ "$ARCHIVE_SHA256_DST" == "$ARCHIVE_SHA256_EXPECTED" ]] || fail "destination_archive_sha_mismatch"

echo "--- [8/9] Extract archive on destination and compare restored disk hash"
RESTORE_TARGET="${DST_RESTORE_DIR}/${JOB_ID}"
remote_args "$DST_HOST" mkdir -m 0700 -- "$RESTORE_TARGET" || fail "dst_restore_dir_prepare_failed"
remote_args "$DST_HOST" python3 - "$DST_ARCHIVE_DIR/$ARCHIVE_BASENAME" "$RESTORE_TARGET" <<'PYRESTORE' || fail "dst_extract_failed"
import sys
import tarfile
with tarfile.open(sys.argv[1], "r:gz") as archive:
    archive.extractall(sys.argv[2], filter="data")
PYRESTORE

SRC_DISK_BASENAME="$(basename "$SRC_DISK_PATH")"
RESTORED_DISK_PATH=$(remote_args "$DST_HOST" find "$RESTORE_TARGET" -type f -name "$SRC_DISK_BASENAME" -print -quit)
[[ -n "$RESTORED_DISK_PATH" ]] || fail "restored_disk_not_found"

RESTORED_DISK_SHA256=$(disk_hash "$DST_HOST" "$RESTORED_DISK_PATH")
[[ "$RESTORED_DISK_SHA256" == "$SRC_DISK_SHA256" ]] || fail "restored_disk_sha_mismatch"

echo "--- [9/9] Optional destination boot-check hook"
if [[ -n "$BOOT_CHECK_CMD" ]]; then
  printf -v boot_cmd 'export BEAGLE_RESTORED_DISK=%q; %s' "$RESTORED_DISK_PATH" "$BOOT_CHECK_CMD"
  remote_dst "$boot_cmd" || fail "destination_boot_check_failed"
  BOOT_CHECK_STATUS="executed"
else
  BOOT_CHECK_STATUS="skipped"
fi

echo "BACKUP_RESTORE_CROSS_HOST_SMOKE=PASS vmid=${VMID} job_id=${JOB_ID} source_disk=${SRC_DISK_PATH} restored_disk=${RESTORED_DISK_PATH} source_disk_sha256=${SRC_DISK_SHA256} archive_sha256=${ARCHIVE_SHA256_EXPECTED} boot_check=${BOOT_CHECK_STATUS}"
