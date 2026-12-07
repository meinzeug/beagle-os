#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT_DIR/scripts/lib/trace-guard.sh"
beagle_trace_guard_disable_xtrace_if_sensitive
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
PROVIDER_MODULE_PATH="${BEAGLE_PROVIDER_MODULE_PATH:-$ROOT_DIR/scripts/lib/beagle_provider.py}"
PREPARE_HOST_DOWNLOADS_HELPER="$ROOT_DIR/scripts/lib/prepare_host_downloads.py"
HOSTED_DOWNLOAD_LAYOUT_HELPER="$ROOT_DIR/scripts/lib/hosted_download_layout.sh"
source "$ROOT_DIR/scripts/lib/artifact_lock.sh"
source "$ROOT_DIR/scripts/lib/artifact_archive.sh"
lock_rc=0
beagle_artifact_lock_acquire "prepare-host-downloads" || lock_rc=$?
if [[ "$lock_rc" -ne 0 ]]; then
  if [[ "$lock_rc" -eq 75 ]]; then
    echo "Skipping duplicate prepare-host-downloads run because another artifact refresh already holds the lock."
    exit 0
  fi
  exit "$lock_rc"
fi
DIST_DIR="$ROOT_DIR/dist"
VERSION="$(tr -d ' \n\r' < "$ROOT_DIR/VERSION")"
INSTALLED_COMMIT_FILE="$ROOT_DIR/.beagle-installed-commit"
THIN_CLIENT_ARTIFACT_STAMP="$DIST_DIR/.thin-client-artifacts-source.json"
CONFIG_DIR="${PVE_DCV_CONFIG_DIR:-/etc/beagle}"
HOST_ENV_FILE="${PVE_DCV_HOST_ENV_FILE:-/etc/beagle/host.env}"
PROXY_ENV_FILE="${PVE_DCV_PROXY_ENV_FILE:-$CONFIG_DIR/beagle-proxy.env}"

load_runtime_env() {
  if [[ -f "$HOST_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$HOST_ENV_FILE"
  fi
  if [[ -f "$PROXY_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$PROXY_ENV_FILE"
  fi
}

load_runtime_env
# shellcheck disable=SC1090
source "$HOSTED_DOWNLOAD_LAYOUT_HELPER"
SERVER_NAME="${PVE_DCV_PROXY_SERVER_NAME:-$(hostname -f 2>/dev/null || hostname)}"
LISTEN_PORT="${PVE_DCV_PROXY_LISTEN_PORT:-443}"
DOWNLOADS_PATH="${PVE_DCV_DOWNLOADS_PATH:-/beagle-downloads}"
HOST_ORIGIN_URL="$(beagle_host_origin_url "$SERVER_NAME" "$LISTEN_PORT")"
DOWNLOADS_BASE_URL="$(beagle_host_downloads_base_url "$SERVER_NAME" "$LISTEN_PORT" "$DOWNLOADS_PATH")"
PUBLIC_ARTIFACT_BASE_URL="$(beagle_public_artifact_base_url "$DOWNLOADS_BASE_URL" "${BEAGLE_PUBLIC_UPDATE_BASE_URL:-}")"
HOST_INSTALLER_VERSIONED="$DIST_DIR/pve-thin-client-usb-installer-host-v${VERSION}.sh"
HOST_INSTALLER_LATEST="$DIST_DIR/pve-thin-client-usb-installer-host-latest.sh"
HOST_LIVE_USB_VERSIONED="$DIST_DIR/pve-thin-client-live-usb-host-v${VERSION}.sh"
HOST_LIVE_USB_LATEST="$DIST_DIR/pve-thin-client-live-usb-host-latest.sh"
HOST_WINDOWS_INSTALLER_VERSIONED="$DIST_DIR/pve-thin-client-usb-installer-host-v${VERSION}.ps1"
HOST_WINDOWS_INSTALLER_LATEST="$DIST_DIR/pve-thin-client-usb-installer-host-latest.ps1"
HOST_WINDOWS_LIVE_USB_VERSIONED="$DIST_DIR/pve-thin-client-live-usb-host-v${VERSION}.ps1"
HOST_WINDOWS_LIVE_USB_LATEST="$DIST_DIR/pve-thin-client-live-usb-host-latest.ps1"
GENERIC_INSTALLER="$DIST_DIR/pve-thin-client-usb-installer-v${VERSION}.sh"
GENERIC_LIVE_USB="$DIST_DIR/pve-thin-client-live-usb-v${VERSION}.sh"
GENERIC_WINDOWS_INSTALLER="$DIST_DIR/pve-thin-client-usb-installer-v${VERSION}.ps1"
GENERIC_WINDOWS_LIVE_USB="$DIST_DIR/pve-thin-client-live-usb-v${VERSION}.ps1"
PAYLOAD_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-payload-latest.tar.gz")"
BOOTSTRAP_URL="$PAYLOAD_URL"
PAYLOAD_VERSIONED_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-payload-v${VERSION}.tar.gz")"
BOOTSTRAP_VERSIONED_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-bootstrap-v${VERSION}.tar.gz")"
INSTALLER_ISO_URL="$(beagle_public_release_artifact_url "$PUBLIC_ARTIFACT_BASE_URL" "beagle-os-installer-amd64.iso")"
INSTALLER_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-installer-host-latest.sh")"
LIVE_USB_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-live-usb-host-latest.sh")"
WINDOWS_INSTALLER_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-installer-host-latest.ps1")"
WINDOWS_LIVE_USB_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-live-usb-host-latest.ps1")"
VM_INSTALLER_URL_TEMPLATE="$(beagle_vm_api_url_template "$SERVER_NAME" "$LISTEN_PORT" "installer.sh")"
VM_LIVE_USB_URL_TEMPLATE="$(beagle_vm_api_url_template "$SERVER_NAME" "$LISTEN_PORT" "live-usb.sh")"
VM_WINDOWS_INSTALLER_URL_TEMPLATE="$(beagle_vm_api_url_template "$SERVER_NAME" "$LISTEN_PORT" "installer.ps1")"
VM_WINDOWS_LIVE_USB_URL_TEMPLATE="$(beagle_vm_api_url_template "$SERVER_NAME" "$LISTEN_PORT" "live-usb.ps1")"
STATUS_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "beagle-downloads-status.json")"
SHA256SUMS_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "SHA256SUMS")"
SERVER_INSTALLIMAGE_FILENAME="${BEAGLE_SERVER_INSTALLIMAGE_TARBALL_FILENAME:-Debian-1301-trixie-amd64-beagle-server.tar.gz}"
BEAGLE_HOST_BUILD_SERVER_RELEASE_ARTIFACTS="${BEAGLE_HOST_BUILD_SERVER_RELEASE_ARTIFACTS:-0}"
STATUS_JSON_PATH="$DIST_DIR/beagle-downloads-status.json"
VM_INSTALLERS_METADATA_PATH="$DIST_DIR/beagle-vm-installers.json"
INSTALLER_SHA256=""
PAYLOAD_SHA256=""
BOOTSTRAP_SHA256=""
CREDENTIALS_ENV_FILE="${PVE_DCV_CREDENTIALS_ENV_FILE:-/etc/beagle/credentials.env}"
BEAGLE_MANAGER_ENV_FILE="${PVE_DCV_BEAGLE_MANAGER_ENV_FILE:-/etc/beagle/beagle-manager.env}"

if [[ -f "$CREDENTIALS_ENV_FILE" ]]; then
  # Optional operator-managed defaults for VM installer preset generation.
  # Expected keys: PVE_THIN_CLIENT_DEFAULT_BEAGLE_USERNAME / PASSWORD / TOKEN
  # shellcheck disable=SC1090
  source "$CREDENTIALS_ENV_FILE"
fi

if [[ -f "$BEAGLE_MANAGER_ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$BEAGLE_MANAGER_ENV_FILE"
fi

DEFAULT_BEAGLE_USERNAME="${PVE_THIN_CLIENT_DEFAULT_BEAGLE_USERNAME:-${PVE_DCV_BEAGLE_USERNAME:-}}"
DEFAULT_BEAGLE_PASSWORD="${PVE_THIN_CLIENT_DEFAULT_BEAGLE_PASSWORD:-${PVE_DCV_BEAGLE_PASSWORD:-}}"
DEFAULT_BEAGLE_TOKEN="${PVE_THIN_CLIENT_DEFAULT_BEAGLE_TOKEN:-${PVE_DCV_BEAGLE_TOKEN:-}}"
BEAGLE_MANAGER_URL="${PVE_DCV_BEAGLE_MANAGER_URL:-https://${SERVER_NAME}/beagle-api}"

ensure_dist_permissions() {
  install -d -m 0755 "$DIST_DIR"
  find "$DIST_DIR" -type d -exec chmod 0755 {} +
  find "$DIST_DIR" -type f -exec chmod 0644 {} +
  find "$DIST_DIR" -type f -name '*.sh' -exec chmod 0755 {} +
}

resolve_source_revision() {
  if [[ -f "$INSTALLED_COMMIT_FILE" ]]; then
    tr -d ' \n\r' < "$INSTALLED_COMMIT_FILE"
    return 0
  fi
  if command -v git >/dev/null 2>&1 && git -C "$ROOT_DIR" rev-parse HEAD >/dev/null 2>&1; then
    git -C "$ROOT_DIR" rev-parse HEAD
    return 0
  fi
  printf 'unknown\n'
}

artifact_stamp_matches_source() {
  local expected_revision="$1"
  [[ -f "$THIN_CLIENT_ARTIFACT_STAMP" ]] || return 1
  python3 - "$THIN_CLIENT_ARTIFACT_STAMP" "$VERSION" "$expected_revision" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
expected_version = sys.argv[2]
expected_revision = sys.argv[3]

try:
    payload = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    raise SystemExit(1)

if payload.get("version") != expected_version:
    raise SystemExit(1)
if payload.get("source_revision") != expected_revision:
    raise SystemExit(1)
PY
}

live_cache() {
  python3 "$ROOT_DIR/scripts/lib/thinclient_live_cache.py" "$1" "$ROOT_DIR" "$2" \
    "$THIN_CLIENT_ARTIFACT_STAMP" "$DIST_DIR/pve-thin-client-installer/live" "${3:-1}"
}

copy_if_missing_or_older() {
  local source_path="$1"
  local target_path="$2"
  local mode="$3"

  [[ -f "$source_path" ]] || return 0
  if [[ ! -f "$target_path" || "$source_path" -nt "$target_path" ]]; then
    install -m "$mode" "$source_path" "$target_path"
  fi
}

ensure_versioned_payload_aliases() {
  local payload_latest="$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz"
  local payload_versioned="$DIST_DIR/pve-thin-client-usb-payload-v${VERSION}.tar.gz"
  local bootstrap_latest="$DIST_DIR/pve-thin-client-usb-bootstrap-latest.tar.gz"
  local bootstrap_versioned="$DIST_DIR/pve-thin-client-usb-bootstrap-v${VERSION}.tar.gz"

  [[ -f "$payload_latest" ]] || return 0
  ln -f "$payload_latest" "$payload_versioned"
  ln -f "$payload_versioned" "$bootstrap_versioned"
  ln -f "$payload_latest" "$bootstrap_latest"
}

any_source_newer_than() {
  local target_path="$1"
  shift

  [[ -f "$target_path" ]] || return 0
  while [[ "$#" -gt 0 ]]; do
    local source_path="$1"
    shift
    [[ -e "$source_path" ]] || continue
    if [[ -f "$source_path" && "$source_path" -nt "$target_path" ]]; then
      return 0
    fi
    if [[ -d "$source_path" ]] && find "$source_path" -type f -newer "$target_path" -print -quit | grep -q .; then
      return 0
    fi
  done
  return 1
}

populate_live_rootfs_stage_from_repo() {
  local rootfs_stage="$1"
  local rsync_chown="${2:-0}"
  local android_usb_extender
  local -a rsync_args

  rsync_args=(-a --delete)
  if [[ "$rsync_chown" == "1" ]]; then
    rsync_args+=(--chown=root:root)
  fi

  install -d -m 0755 \
    "$rootfs_stage/usr/local/lib/pve-thin-client/runtime" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/installer" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/usb" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/templates"

  rsync "${rsync_args[@]}" \
    "$ROOT_DIR/thin-client-assistant/runtime/" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/runtime/"
  rsync "${rsync_args[@]}" \
    "$ROOT_DIR/thin-client-assistant/installer/" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/installer/"
  rsync "${rsync_args[@]}" \
    "$ROOT_DIR/thin-client-assistant/usb/" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/usb/"
  rsync "${rsync_args[@]}" \
    "$ROOT_DIR/thin-client-assistant/templates/" \
    "$rootfs_stage/usr/local/lib/pve-thin-client/templates/"

  install -D -m 0755 \
    "$ROOT_DIR/scripts/lib/trace-guard.sh" \
    "$rootfs_stage/usr/local/lib/scripts/lib/trace-guard.sh"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/beagle-thin-client-prepare.service" \
    "$rootfs_stage/etc/systemd/system/beagle-thin-client-prepare.service"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/pve-thin-client-prepare.service" \
    "$rootfs_stage/etc/systemd/system/pve-thin-client-prepare.service"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/pve-thin-client-network-menu.service" \
    "$rootfs_stage/etc/systemd/system/pve-thin-client-network-menu.service"
  install -D -m 0755 \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/usr/local/sbin/beagle-runtime-heartbeat" \
    "$rootfs_stage/usr/local/sbin/beagle-runtime-heartbeat"
  install -D -m 0755 \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/usr/local/sbin/beagle-live-medium-prepare" \
    "$rootfs_stage/usr/local/sbin/beagle-live-medium-prepare"
  install -D -m 0755 \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/usr/local/sbin/beagle-ssh-hostkeys-prepare" \
    "$rootfs_stage/usr/local/sbin/beagle-ssh-hostkeys-prepare"
  android_usb_extender="$(bash "$ROOT_DIR/scripts/ensure-beagle-usbip-extender.sh")"
  install -D -m 0755 "$android_usb_extender" "$rootfs_stage/usr/local/bin/beagle-usbip-extender"
  install -D -m 0644 "$ROOT_DIR/third_party/usbip-extender/LICENSE-MIT" "$rootfs_stage/usr/share/doc/beagle-usbip-extender/LICENSE-MIT"
  install -D -m 0644 "$ROOT_DIR/third_party/usbip-extender/LICENSE-APACHE" "$rootfs_stage/usr/share/doc/beagle-usbip-extender/LICENSE-APACHE"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/beagle-android-usb.toml" \
    "$rootfs_stage/etc/beagle-android-usb.toml"
  for unit_path in \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-live-medium.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-netbridge-agent.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-ssh-hostkeys.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-usb-tunnel.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-camera-forward.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-camera-stream.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-android-usb-exporter.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-android-usb-monitor.service" \
    "$ROOT_DIR/thin-client-assistant/live-build/config/includes.chroot/etc/systemd/system/beagle-usbip-mux.service" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-update-scan.service" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-update-confirm.service"
  do
    install -D -m 0644 "$unit_path" "$rootfs_stage/etc/systemd/system/$(basename "$unit_path")"
  done
  install -d -m 0755 "$rootfs_stage/etc/systemd/system/multi-user.target.wants"
  for unit_path in beagle-android-usb-exporter.service beagle-android-usb-monitor.service beagle-usbip-mux.service; do
    ln -sfn "/etc/systemd/system/$unit_path" "$rootfs_stage/etc/systemd/system/multi-user.target.wants/$unit_path"
  done
  for script_path in \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-endpoint-report" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-endpoint-dispatch" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-healthcheck" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-support-bundle" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-identity-apply" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-egress-apply" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-update-client"
  do
    install -D -m 0755 "$script_path" "$rootfs_stage/usr/local/sbin/$(basename "$script_path")"
  done
}

write_live_rootfs_overlay_defs() {
  local overlay_stage="$1"
  local exclude_file="$2"
  local pseudo_file="$3"
  local path rel mode target quoted_path

  cat >"$exclude_file" <<'EOF'
usr/local/lib/pve-thin-client/runtime
usr/local/lib/pve-thin-client/installer
usr/local/lib/pve-thin-client/usb
usr/local/lib/pve-thin-client/templates
usr/local/lib/scripts/lib/trace-guard.sh
usr/local/sbin/beagle-runtime-heartbeat
usr/local/sbin/beagle-live-medium-prepare
usr/local/sbin/beagle-ssh-hostkeys-prepare
etc/systemd/system/beagle-live-medium.service
etc/systemd/system/beagle-netbridge-agent.service
etc/systemd/system/beagle-ssh-hostkeys.service
etc/systemd/system/beagle-usb-tunnel.service
etc/systemd/system/beagle-camera-forward.service
etc/systemd/system/beagle-camera-stream.service
etc/systemd/system/beagle-android-usb-exporter.service
etc/systemd/system/beagle-android-usb-monitor.service
etc/systemd/system/beagle-usbip-mux.service
etc/systemd/system/multi-user.target.wants/beagle-android-usb-exporter.service
etc/systemd/system/multi-user.target.wants/beagle-android-usb-monitor.service
etc/systemd/system/multi-user.target.wants/beagle-usbip-mux.service
etc/beagle-android-usb.toml
usr/local/bin/beagle-usbip-extender
usr/share/doc/beagle-usbip-extender/LICENSE-MIT
usr/share/doc/beagle-usbip-extender/LICENSE-APACHE
etc/systemd/system/beagle-update-scan.service
etc/systemd/system/beagle-update-confirm.service
usr/local/sbin/beagle-endpoint-report
usr/local/sbin/beagle-endpoint-dispatch
usr/local/sbin/beagle-healthcheck
usr/local/sbin/beagle-support-bundle
usr/local/sbin/beagle-identity-apply
usr/local/sbin/beagle-egress-apply
usr/local/sbin/beagle-update-client
etc/systemd/system/beagle-thin-client-prepare.service
etc/systemd/system/pve-thin-client-prepare.service
etc/systemd/system/pve-thin-client-network-menu.service
EOF

  : >"$pseudo_file"
  while IFS= read -r path; do
    rel="${path#"$overlay_stage"/}"
    [[ "$rel" != "." ]] || continue
    mode="$(stat -c '%a' "$path")"
    printf '%s d 0%s 0 0\n' "$rel" "$mode" >>"$pseudo_file"
  done < <(find "$overlay_stage" -mindepth 1 -type d | sort)

  while IFS= read -r path; do
    rel="${path#"$overlay_stage"/}"
    if [[ -L "$path" ]]; then
      mode="$(stat -c '%a' "$path")"
      target="$(readlink "$path")"
      printf '%s s 0%s 0 0 %s\n' "$rel" "$mode" "$target" >>"$pseudo_file"
      continue
    fi
    mode="$(stat -c '%a' "$path")"
    printf -v quoted_path '%q' "$path"
    printf '%s f 0%s 0 0 cat %s\n' "$rel" "$mode" "$quoted_path" >>"$pseudo_file"
  done < <(find "$overlay_stage" -mindepth 1 \( -type f -o -type l \) | sort)
}

run_maybe_sudo() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
    return $?
  fi
  if command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
    sudo "$@"
    return $?
  fi
  "$@"
}

cleanup_live_rootfs_overlay() {
  if [[ "${mounted:-0}" == "1" && -n "${rootfs_mount:-}" ]]; then
    run_maybe_sudo umount "$rootfs_mount" >/dev/null 2>&1 || true
  fi
  rm -rf "${rootfs_mount:-}" "${overlay_stage:-}" "${exclude_file:-}" "${pseudo_file:-}"
}

cleanup_rootfs_stage() {
  rm -rf "${rootfs_stage:-}"
}

cleanup_tmpstage() {
  rm -rf "${tmpstage:-}"
}

cleanup_tmproot_tmpstage() {
  rm -rf "${tmproot:-}" "${tmpstage:-}"
}

cleanup_tmpcheck() {
  rm -rf "${tmpcheck:-}"
}

refresh_live_rootfs_from_repo_overlay() {
  local squashfs_path="$1"
  local rootfs_mount="" overlay_stage="" exclude_file="" pseudo_file="" mounted=0

  command -v mount >/dev/null 2>&1 || return 1
  command -v umount >/dev/null 2>&1 || return 1
  command -v stat >/dev/null 2>&1 || return 1

  rootfs_mount="$(mktemp -d)"
  overlay_stage="$(mktemp -d)"
  exclude_file="$(mktemp)"
  pseudo_file="$(mktemp)"
  trap 'cleanup_live_rootfs_overlay' RETURN

  if ! run_maybe_sudo mount -o loop,ro "$squashfs_path" "$rootfs_mount"; then
    trap - RETURN
    cleanup_live_rootfs_overlay
    return 1
  fi
  mounted=1

  populate_live_rootfs_stage_from_repo "$overlay_stage" 0
  write_live_rootfs_overlay_defs "$overlay_stage" "$exclude_file" "$pseudo_file"

  run_maybe_sudo mksquashfs "$rootfs_mount" "${squashfs_path}.new" -comp xz -noappend -ef "$exclude_file" -pf "$pseudo_file" >/dev/null
  run_maybe_sudo umount "$rootfs_mount"
  mounted=0
  mv "${squashfs_path}.new" "$squashfs_path"

  trap - RETURN
  cleanup_live_rootfs_overlay
}

refresh_live_rootfs_from_repo() {
  local squashfs_path="$1"
  local rootfs_stage=""

  command -v mksquashfs >/dev/null 2>&1 || {
    echo "mksquashfs not found; cannot refresh live rootfs from repo sources" >&2
    return 1
  }
  command -v rsync >/dev/null 2>&1 || {
    echo "rsync not found; cannot refresh live rootfs from repo sources" >&2
    return 1
  }

  if refresh_live_rootfs_from_repo_overlay "$squashfs_path"; then
    return 0
  fi

  command -v unsquashfs >/dev/null 2>&1 || {
    echo "unsquashfs not found; cannot refresh live rootfs from repo sources" >&2
    return 1
  }

  rootfs_stage="$(mktemp -d)"
  trap 'cleanup_rootfs_stage' RETURN

  unsquashfs -d "$rootfs_stage" "$squashfs_path" >/dev/null
  populate_live_rootfs_stage_from_repo "$rootfs_stage" 1

  mksquashfs "$rootfs_stage" "${squashfs_path}.new" -comp xz -noappend >/dev/null
  mv "${squashfs_path}.new" "$squashfs_path"

  trap - RETURN
  cleanup_rootfs_stage
}

local_live_assets_complete() {
  local live_dir="$1"

  [[ -f "$live_dir/vmlinuz" ]] || return 1
  [[ -f "$live_dir/initrd.img" ]] || return 1
  [[ -f "$live_dir/filesystem.squashfs" ]] || return 1
  [[ -f "$live_dir/SHA256SUMS" ]] || return 1
}

rebuild_packaged_payload_from_live_assets() {
  local reason="${1:-local live assets}"
  local live_src="$DIST_DIR/pve-thin-client-installer/live"
  local payload_versioned="$DIST_DIR/pve-thin-client-usb-payload-v${VERSION}.tar.gz"
  local payload_latest="$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz"
  local bootstrap_versioned="$DIST_DIR/pve-thin-client-usb-bootstrap-v${VERSION}.tar.gz"
  local bootstrap_latest="$DIST_DIR/pve-thin-client-usb-bootstrap-latest.tar.gz"
  local tmpstage="" live_dir

  local_live_assets_complete "$live_src" || return 1
  command -v rsync >/dev/null 2>&1 || {
    echo "rsync not found; cannot rebuild USB payload from local live assets" >&2
    return 1
  }

  echo "Rebuilding USB payload tarball from local live assets: $reason"

  tmpstage="$(mktemp -d)"
  live_dir="$tmpstage/dist/pve-thin-client-installer/live"
  trap 'cleanup_tmpstage' RETURN

  install -d -m 0755 "$live_dir"
  rsync -a --delete "$live_src/" "$live_dir/"
  (
    cd "$live_dir"
    sha256sum vmlinuz initrd.img filesystem.squashfs > SHA256SUMS
    sha256sum -c SHA256SUMS >/dev/null
  )

  rm -f "$DIST_DIR"/pve-thin-client-usb-payload-v*.tar.gz "$DIST_DIR"/pve-thin-client-usb-bootstrap-v*.tar.gz

  (
    cd /
    beagle_write_tar_gz "$payload_versioned" \
      -C "$ROOT_DIR" thin-client-assistant \
      -C "$ROOT_DIR" scripts \
      -C "$ROOT_DIR" README.md \
      -C "$ROOT_DIR" LICENSE \
      -C "$ROOT_DIR" CHANGELOG.md \
      -C "$ROOT_DIR" VERSION \
      -C "$tmpstage" "dist/pve-thin-client-installer/live"
  )

  ln -f "$payload_versioned" "$payload_latest"
  ln -f "$payload_versioned" "$bootstrap_versioned"
  ln -f "$payload_latest" "$bootstrap_latest"

  echo "USB payload tarball rebuilt from local live assets: $payload_latest"
  trap - RETURN
  cleanup_tmpstage
}

# Build the canonical payload tarball from an already-present installer ISO
# (e.g. deployed via rsync without running the full thin-client live-build).
# Called automatically when the payload tarball is missing but the ISO exists.
ensure_bootstrap_from_deployed_iso() {
  local iso="$DIST_DIR/beagle-os-installer-amd64.iso"
  local packaged_payload="$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz"
  local live_src="$DIST_DIR/pve-thin-client-installer/live"

  # If a local live-build output exists, it is the freshest source for the
  # hosted USB payload. Do not let an older deployed ISO or public mirror
  # fallback replace it with stale live assets.
  if local_live_assets_complete "$live_src"; then
    if [[ ! -f "$packaged_payload" ]]; then
      rebuild_packaged_payload_from_live_assets "local live assets before ISO fallback" || return 1
    fi
    return 0
  fi

  # Nothing to do if the payload is already present and up-to-date
  if [[ -f "$packaged_payload" ]] && [[ "$packaged_payload" -nt "$iso" ]]; then
    return 0
  fi
  # Nothing to do if the ISO is missing
  [[ -f "$iso" ]] || return 0

  command -v xorriso >/dev/null 2>&1 || {
    echo "xorriso not found; cannot extract live assets from $iso — skipping payload build" >&2
    return 0
  }

  echo "Building USB payload tarball from deployed ISO: $iso"

  local tmproot="" tmpstage=""
  tmproot="$(mktemp -d)"
  tmpstage="$(mktemp -d)"
  local live_dir="$tmpstage/dist/pve-thin-client-installer/live"
  mkdir -p "$live_dir"

  trap 'cleanup_tmproot_tmpstage' RETURN

  xorriso -osirrox on -indev "$iso" \
    -extract /live/vmlinuz          "$live_dir/vmlinuz" \
    -extract /live/initrd.img       "$live_dir/initrd.img" \
    -extract /live/filesystem.squashfs "$live_dir/filesystem.squashfs" \
    -extract /live/SHA256SUMS       "$live_dir/SHA256SUMS" \
    >/dev/null 2>&1 || {
      echo "Failed to extract live assets from $iso" >&2
      trap - RETURN
      cleanup_tmproot_tmpstage
      return 1
    }

  refresh_live_rootfs_from_repo "$live_dir/filesystem.squashfs"

  (
    cd "$live_dir"
    sha256sum vmlinuz initrd.img filesystem.squashfs > SHA256SUMS
  )

  (
    cd /
    beagle_write_tar_gz "$packaged_payload" \
      -C "$ROOT_DIR" thin-client-assistant \
      -C "$ROOT_DIR" scripts \
      -C "$ROOT_DIR" docs \
      -C "$ROOT_DIR" README.md \
      -C "$ROOT_DIR" LICENSE \
      -C "$ROOT_DIR" CHANGELOG.md \
      -C "$ROOT_DIR" VERSION \
      -C "$tmpstage" "dist/pve-thin-client-installer/live"
  )

  ln -f "$packaged_payload" "$DIST_DIR/pve-thin-client-usb-bootstrap-latest.tar.gz"
  rm -f "$DIST_DIR"/pve-thin-client-usb-payload-v*.tar.gz "$DIST_DIR"/pve-thin-client-usb-bootstrap-v*.tar.gz

  echo "USB payload tarball built: $packaged_payload"
  trap - RETURN
  cleanup_tmproot_tmpstage
}

recover_packaged_artifacts_from_existing_builds() {
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.sh" "$GENERIC_INSTALLER" 0755
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.sh" "$GENERIC_LIVE_USB" 0755
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.sh" "$DIST_DIR/pve-thin-client-usb-installer-latest.sh" 0755
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.sh" "$DIST_DIR/pve-thin-client-live-usb-latest.sh" 0755
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.ps1" "$GENERIC_WINDOWS_INSTALLER" 0644
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.ps1" "$GENERIC_WINDOWS_LIVE_USB" 0644
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.ps1" "$DIST_DIR/pve-thin-client-usb-installer-latest.ps1" 0644
  copy_if_missing_or_older "$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.ps1" "$DIST_DIR/pve-thin-client-live-usb-latest.ps1" 0644

  validate_and_repair_payload_assets
  ensure_bootstrap_from_deployed_iso
}

validate_and_repair_payload_assets() {
  local packaged_payload="$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz"
  local iso="$DIST_DIR/beagle-os-installer-amd64.iso"

  # Nothing to do if payload is missing
  [[ -f "$packaged_payload" ]] || return 0

  # Check if payload contains required live assets
  local tmpcheck=""
  local has_assets=1
  tmpcheck="$(mktemp -d)"
  trap 'cleanup_tmpcheck' RETURN

  for required_asset in "dist/pve-thin-client-installer/live/vmlinuz" \
                        "dist/pve-thin-client-installer/live/initrd.img" \
                        "dist/pve-thin-client-installer/live/filesystem.squashfs" \
                        "dist/pve-thin-client-installer/live/SHA256SUMS"; do
    if ! tar -tzf "$packaged_payload" "$required_asset" >/dev/null 2>&1; then
      has_assets=0
      break
    fi
  done

  if [[ "$has_assets" -eq 1 ]]; then
    trap - RETURN
    cleanup_tmpcheck
    return 0
  fi
  trap - RETURN
  cleanup_tmpcheck

  # Payload is missing live assets; try to rebuild from ISO.
  # Not fatal: the rest of the install flow will attempt to download the ISO via
  # hydrate_packaged_artifacts_from_public_release and then repair the payload on
  # the next call to recover_packaged_artifacts_from_existing_builds.
  [[ -f "$iso" ]] || {
    echo "WARNING: Payload tarball missing live assets and no ISO available for recovery" >&2
    echo "This will cause live-usb installations to fail. Please rebuild the thin-client installer." >&2
    return 0
  }

  command -v xorriso >/dev/null 2>&1 || {
    echo "WARNING: Cannot extract live assets from $iso — xorriso not found" >&2
    return 0
  }

  echo "Repairing payload tarball: extracting live assets from ISO..."

  local tmpstage=""
  local live_dir=""
  tmpstage="$(mktemp -d)"
  live_dir="$tmpstage/dist/pve-thin-client-installer/live"
  mkdir -p "$live_dir"

  trap 'cleanup_tmpstage' RETURN

  xorriso -osirrox on -indev "$iso" \
    -extract /live/vmlinuz          "$live_dir/vmlinuz" \
    -extract /live/initrd.img       "$live_dir/initrd.img" \
    -extract /live/filesystem.squashfs "$live_dir/filesystem.squashfs" \
    -extract /live/SHA256SUMS       "$live_dir/SHA256SUMS" \
    >/dev/null 2>&1 || {
      echo "ERROR: Failed to extract live assets from $iso for payload repair" >&2
      trap - RETURN
      cleanup_tmpstage
      return 1
    }

  refresh_live_rootfs_from_repo "$live_dir/filesystem.squashfs"

  (
    cd "$live_dir"
    sha256sum vmlinuz initrd.img filesystem.squashfs > SHA256SUMS
  )

  # Rebuild payload with extracted assets
  (
    cd /
    beagle_write_tar_gz "$packaged_payload" \
      -C "$ROOT_DIR" thin-client-assistant \
      -C "$ROOT_DIR" scripts \
      -C "$ROOT_DIR" docs \
      -C "$ROOT_DIR" README.md \
      -C "$ROOT_DIR" LICENSE \
      -C "$ROOT_DIR" CHANGELOG.md \
      -C "$ROOT_DIR" VERSION \
      -C "$tmpstage" "dist/pve-thin-client-installer/live"
  )

  ln -f "$packaged_payload" "$DIST_DIR/pve-thin-client-usb-bootstrap-latest.tar.gz"
  rm -f "$DIST_DIR"/pve-thin-client-usb-payload-v*.tar.gz "$DIST_DIR"/pve-thin-client-usb-bootstrap-v*.tar.gz
  echo "Payload tarball repaired: $packaged_payload"

  trap - RETURN
  cleanup_tmpstage
}


download_public_artifact_if_missing() {
  local filename="$1"
  local public_base_url="${BEAGLE_PUBLIC_UPDATE_BASE_URL:-https://beagle-os.com/beagle-updates}"
  local target_path="$DIST_DIR/$filename"
  local tmp_path="${target_path}.tmp"
  local mode="0644"

  public_base_url="${public_base_url%/}"
  [[ -f "$target_path" ]] && return 0

  command -v curl >/dev/null 2>&1 || {
    echo "Missing required tool for public artifact fallback: curl" >&2
    return 1
  }

  case "$filename" in
    *.sh)
      mode="0755"
      ;;
  esac

  echo "Downloading missing release artifact from public mirror: ${public_base_url}/${filename}"
  if ! curl -fsSL --retry 6 --retry-delay 3 --retry-connrefused -o "$tmp_path" "${public_base_url}/${filename}"; then
    rm -f "$tmp_path"
    return 1
  fi
  install -m "$mode" "$tmp_path" "$target_path"
  rm -f "$tmp_path"
}

hydrate_packaged_artifacts_from_public_release() {
  local -a required_public_files=(
    "beagle-os-v${VERSION}.tar.gz"
    "beagle-os-latest.tar.gz"
    "pve-thin-client-usb-payload-latest.tar.gz"
    "beagle-os-installer-amd64.iso"
    "beagle-os-server-installer-amd64.iso"
    "$SERVER_INSTALLIMAGE_FILENAME"
  )
  local file
  local payload_latest="$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz"
  local bootstrap_latest="$DIST_DIR/pve-thin-client-usb-bootstrap-latest.tar.gz"

  for file in "${required_public_files[@]}"; do
    if ! download_public_artifact_if_missing "$file"; then
      echo "Public artifact fallback failed for $file" >&2
      return 1
    fi
  done

  ensure_versioned_payload_aliases

  return 0
}

ensure_current_packaged_artifacts() {
  local needs_package=0
  local source_revision=""
  local installer_build_rootfs="$DIST_DIR/pve-thin-client-installer/live/filesystem.squashfs"
  local packaged_payload="$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz"
  local packaged_installer="$DIST_DIR/pve-thin-client-usb-installer-latest.sh"
  local packaged_live_usb="$DIST_DIR/pve-thin-client-live-usb-latest.sh"
  local packaged_windows_installer="$DIST_DIR/pve-thin-client-usb-installer-latest.ps1"
  local packaged_windows_live_usb="$DIST_DIR/pve-thin-client-live-usb-latest.ps1"
  local source_installer="$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.sh"
  local source_windows_installer="$ROOT_DIR/thin-client-assistant/usb/pve-thin-client-usb-installer.ps1"
  local -a thin_client_package_sources=(
    "$ROOT_DIR/thin-client-assistant/runtime"
    "$ROOT_DIR/thin-client-assistant/live-build"
    "$ROOT_DIR/thin-client-assistant/systemd"
    "$ROOT_DIR/thin-client-assistant/installer"
    "$ROOT_DIR/thin-client-assistant/templates"
    "$ROOT_DIR/thin-client-assistant/usb"
    "$ROOT_DIR/scripts/build-thin-client-installer.sh"
    "$ROOT_DIR/scripts/build-beagle-usbip-extender.sh"
    "$ROOT_DIR/scripts/ensure-beagle-usbip-extender.sh"
    "$ROOT_DIR/third_party/usbip-extender"
    "$ROOT_DIR/scripts/package.sh"
    "$ROOT_DIR/scripts/prepare-host-downloads.sh"
  )
  source_revision="$(resolve_source_revision)"

  recover_packaged_artifacts_from_existing_builds

  if [[ ! -f "$packaged_payload" || ! -f "$packaged_installer" || ! -f "$packaged_live_usb" || ! -f "$packaged_windows_installer" || ! -f "$packaged_windows_live_usb" ]]; then
    needs_package=1
  fi

  if [[ "$needs_package" -eq 0 && -f "$installer_build_rootfs" && "$installer_build_rootfs" -nt "$packaged_payload" ]]; then
    needs_package=1
  fi

  if [[ "$needs_package" -eq 0 && -f "$source_installer" && ( "$source_installer" -nt "$packaged_installer" || "$source_installer" -nt "$packaged_live_usb" ) ]]; then
    needs_package=1
  fi

  if [[ "$needs_package" -eq 0 && -f "$source_windows_installer" && "$source_windows_installer" -nt "$packaged_windows_installer" ]]; then
    needs_package=1
  fi

  if [[ "$needs_package" -eq 0 ]] && any_source_newer_than "$packaged_payload" "${thin_client_package_sources[@]}"; then
    needs_package=1
  fi

  if [[ "$needs_package" -eq 0 ]] && ! artifact_stamp_matches_source "$source_revision"; then
    needs_package=1
  fi

  local skip_live=0
  if live_cache reuse "$source_revision" "$needs_package"; then
    skip_live=1
  else
    needs_package=1
  fi
  if [[ "$needs_package" -eq 1 ]]; then
    if ! SKIP_THIN_CLIENT_BUILD="$skip_live" \
      BEAGLE_PACKAGE_INCLUDE_SERVER_RELEASE_ARTIFACTS="$BEAGLE_HOST_BUILD_SERVER_RELEASE_ARTIFACTS" \
      BEAGLE_PACKAGE_INCLUDE_ENDPOINT_INSTALLER_ISO=0 \
      "$ROOT_DIR/scripts/package.sh"; then
      echo "Local package build failed; attempting to hydrate required artifacts from public release mirror." >&2
      hydrate_packaged_artifacts_from_public_release
      rebuild_packaged_payload_from_live_assets "local package build fallback after mirror hydration" || true
      recover_packaged_artifacts_from_existing_builds
      return 0
    fi
    if [[ "$skip_live" == 1 ]]; then
      live_cache reused "$source_revision"
    else
      live_cache built "$source_revision"
    fi
  fi
}

# Fast path: if bootstrap is missing but the ISO is already deployed, build it
# without triggering the expensive full thin-client live-build.
ensure_bootstrap_from_deployed_iso
ensure_current_packaged_artifacts

# Publish the installer from the same verified live assets as this host's OTA.
# A mirror-only deployment without a local build still uses its public release.
host_live_dir="$DIST_DIR/pve-thin-client-installer/live"
host_installer="$DIST_DIR/beagle-os-installer-amd64.iso"
if [[ -s "$host_live_dir/SHA256SUMS" ]]; then
  if [[ ! -s "$host_installer" ]] || ! cmp -s "$host_live_dir/SHA256SUMS" "$host_installer.live.sha256"; then
    "$ROOT_DIR/scripts/build-thin-client-installer.sh" --iso-from-live "$host_live_dir" "$host_installer"
  fi
  INSTALLER_ISO_URL="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "beagle-os-installer-amd64.iso")"
fi

cleanup_stale_versioned_thin_client_artifacts() {
  local path name
  while IFS= read -r path; do
    name="$(basename "$path")"
    case "$name" in
      *"-v${VERSION}."*|*"-v${VERSION}.tar.gz")
        ;;
      *)
        rm -f "$path"
        ;;
    esac
  done < <(
    find "$DIST_DIR" -maxdepth 1 -type f \( \
      -name 'pve-thin-client-usb-installer-v*.sh' -o \
      -name 'pve-thin-client-usb-installer-v*.ps1' -o \
      -name 'pve-thin-client-live-usb-v*.sh' -o \
      -name 'pve-thin-client-live-usb-v*.ps1' -o \
      -name 'pve-thin-client-usb-payload-v*.tar.gz' -o \
      -name 'pve-thin-client-usb-bootstrap-v*.tar.gz' \
    \)
  )
}

cleanup_stale_versioned_thin_client_artifacts
ensure_versioned_payload_aliases

[[ -f "$GENERIC_INSTALLER" ]] || {
  echo "Missing packaged USB installer: $GENERIC_INSTALLER" >&2
  exit 1
}
[[ -f "$GENERIC_LIVE_USB" ]] || {
  echo "Missing packaged live USB installer: $GENERIC_LIVE_USB" >&2
  exit 1
}
[[ -f "$GENERIC_WINDOWS_INSTALLER" ]] || {
  echo "Missing packaged Windows USB installer: $GENERIC_WINDOWS_INSTALLER" >&2
  exit 1
}
[[ -f "$GENERIC_WINDOWS_LIVE_USB" ]] || {
  echo "Missing packaged Windows live USB installer: $GENERIC_WINDOWS_LIVE_USB" >&2
  exit 1
}

[[ -f "$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz" ]] || {
  echo "Missing packaged USB payload: $DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz" >&2
  exit 1
}
rm -f "$DIST_DIR"/pve-thin-client-usb-installer-vm-*.sh "$DIST_DIR"/pve-thin-client-usb-installer-vm-*.ps1 "$DIST_DIR"/pve-thin-client-live-usb-vm-*.sh "$DIST_DIR"/pve-thin-client-live-usb-vm-*.ps1 "$VM_INSTALLERS_METADATA_PATH"
install -m 0755 "$GENERIC_INSTALLER" "$HOST_INSTALLER_VERSIONED"
install -m 0755 "$GENERIC_LIVE_USB" "$HOST_LIVE_USB_VERSIONED"
install -m 0644 "$GENERIC_WINDOWS_INSTALLER" "$HOST_WINDOWS_INSTALLER_VERSIONED"
install -m 0644 "$GENERIC_WINDOWS_LIVE_USB" "$HOST_WINDOWS_LIVE_USB_VERSIONED"

python3 "$PREPARE_HOST_DOWNLOADS_HELPER" patch-host-shell-template \
  --path "$HOST_INSTALLER_VERSIONED" \
  --writer-variant installer \
  --installer-iso-url "$INSTALLER_ISO_URL" \
  --installer-bootstrap-url "$BOOTSTRAP_URL" \
  --installer-payload-url "$PAYLOAD_URL"

install -m 0755 "$HOST_INSTALLER_VERSIONED" "$HOST_INSTALLER_LATEST"
python3 "$PREPARE_HOST_DOWNLOADS_HELPER" patch-host-shell-template \
  --path "$HOST_LIVE_USB_VERSIONED" \
  --writer-variant live \
  --installer-iso-url "$INSTALLER_ISO_URL" \
  --installer-bootstrap-url "$BOOTSTRAP_URL" \
  --installer-payload-url "$PAYLOAD_URL"

install -m 0755 "$HOST_LIVE_USB_VERSIONED" "$HOST_LIVE_USB_LATEST"

python3 "$PREPARE_HOST_DOWNLOADS_HELPER" patch-host-windows-template \
  --path "$HOST_WINDOWS_INSTALLER_VERSIONED" \
  --installer-iso-url "$INSTALLER_ISO_URL" \
  --writer-variant installer

install -m 0644 "$HOST_WINDOWS_INSTALLER_VERSIONED" "$HOST_WINDOWS_INSTALLER_LATEST"

python3 "$PREPARE_HOST_DOWNLOADS_HELPER" patch-host-windows-template \
  --path "$HOST_WINDOWS_LIVE_USB_VERSIONED" \
  --installer-iso-url "$INSTALLER_ISO_URL" \
  --writer-variant live

install -m 0644 "$HOST_WINDOWS_LIVE_USB_VERSIONED" "$HOST_WINDOWS_LIVE_USB_LATEST"

python3 "$PREPARE_HOST_DOWNLOADS_HELPER" generate-vm-installers-metadata \
  --provider-module-path "$PROVIDER_MODULE_PATH" \
  --metadata-path "$VM_INSTALLERS_METADATA_PATH" \
  --server-name "$SERVER_NAME" \
  --installer-iso-url "$INSTALLER_ISO_URL" \
  --default-beagle-username "$DEFAULT_BEAGLE_USERNAME" \
  --default-beagle-password "$DEFAULT_BEAGLE_PASSWORD" \
  --default-beagle-token "$DEFAULT_BEAGLE_TOKEN" \
  --beagle-manager-url "$BEAGLE_MANAGER_URL"

CHECKSUM_FILE="$DIST_DIR/SHA256SUMS"
checksum_entries=(
  "beagle-extension-v${VERSION}.zip"
  "beagle-os-v${VERSION}.tar.gz"
  "beagle-os-latest.tar.gz"
  "pve-thin-client-usb-payload-latest.tar.gz"
  "pve-thin-client-usb-installer-v${VERSION}.sh"
  "pve-thin-client-usb-installer-latest.sh"
  "pve-thin-client-live-usb-v${VERSION}.sh"
  "pve-thin-client-live-usb-latest.sh"
  "pve-thin-client-usb-installer-v${VERSION}.ps1"
  "pve-thin-client-usb-installer-latest.ps1"
  "pve-thin-client-live-usb-v${VERSION}.ps1"
  "pve-thin-client-live-usb-latest.ps1"
  "pve-thin-client-usb-installer-host-v${VERSION}.sh"
  "pve-thin-client-usb-installer-host-latest.sh"
  "pve-thin-client-live-usb-host-v${VERSION}.sh"
  "pve-thin-client-live-usb-host-latest.sh"
  "pve-thin-client-usb-installer-host-v${VERSION}.ps1"
  "pve-thin-client-usb-installer-host-latest.ps1"
  "pve-thin-client-live-usb-host-v${VERSION}.ps1"
  "pve-thin-client-live-usb-host-latest.ps1"
)

if [[ -s "$host_installer.live.sha256" && -s "$host_installer" ]]; then
  checksum_entries+=("beagle-os-installer-amd64.iso")
fi

while IFS= read -r installer_name; do
  checksum_entries+=("$installer_name")
done < <(
  cd "$DIST_DIR"
  compgen -G 'pve-thin-client-usb-installer-vm-*.sh' | sort || true
)

while IFS= read -r installer_name; do
  checksum_entries+=("$installer_name")
done < <(
  cd "$DIST_DIR"
  compgen -G 'pve-thin-client-usb-installer-vm-*.ps1' | sort || true
)

while IFS= read -r installer_name; do
  checksum_entries+=("$installer_name")
done < <(
  cd "$DIST_DIR"
  compgen -G 'pve-thin-client-live-usb-vm-*.sh' | sort || true
)

while IFS= read -r installer_name; do
  checksum_entries+=("$installer_name")
done < <(
  cd "$DIST_DIR"
  compgen -G 'pve-thin-client-live-usb-vm-*.ps1' | sort || true
)

checksum_existing_entries=()
for checksum_name in "${checksum_entries[@]}"; do
  if [[ -f "$DIST_DIR/$checksum_name" ]]; then
    checksum_existing_entries+=("$checksum_name")
  fi
done

if [[ "${#checksum_existing_entries[@]}" -eq 0 ]]; then
  echo "No checksum artifacts found under $DIST_DIR" >&2
  exit 1
fi

(
  cd "$DIST_DIR"
  sha256sum "${checksum_existing_entries[@]}" > "$(basename "$CHECKSUM_FILE")"
)

ensure_dist_permissions

INSTALLER_SHA256="$(sha256sum "$HOST_INSTALLER_LATEST" | awk '{print $1}')"
PAYLOAD_SHA256="$(sha256sum "$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz" | awk '{print $1}')"
BOOTSTRAP_SHA256="$PAYLOAD_SHA256"

cat > "$DIST_DIR/beagle-downloads-index.html" <<EOF
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Beagle OS Downloads</title>
  <style>
    body { font-family: sans-serif; margin: 2rem auto; max-width: 60rem; line-height: 1.5; padding: 0 1rem; }
    code { background: #f4f4f4; padding: 0.15rem 0.3rem; border-radius: 0.25rem; }
    table { border-collapse: collapse; width: 100%; margin-top: 1rem; }
    th, td { border-bottom: 1px solid #ddd; padding: 0.55rem; text-align: left; vertical-align: top; }
    th { width: 18rem; }
  </style>
</head>
<body>
  <h1>Beagle OS Downloads</h1>
  <p>Host-local thin-client media downloads for this Beagle server.</p>
  <ul>
    <li><a href="${DOWNLOADS_PATH%/}/pve-thin-client-usb-installer-host-latest.sh">Generic USB installer launcher (fallback)</a></li>
    <li><a href="${DOWNLOADS_PATH%/}/pve-thin-client-live-usb-host-latest.sh">Generic live USB launcher</a></li>
    <li><a href="${DOWNLOADS_PATH%/}/pve-thin-client-usb-installer-host-latest.ps1">Generic Windows USB installer launcher</a></li>
    <li><a href="${DOWNLOADS_PATH%/}/pve-thin-client-live-usb-host-latest.ps1">Generic Windows live USB launcher</a></li>
    <li><a href="${DOWNLOADS_PATH%/}/pve-thin-client-usb-payload-latest.tar.gz">USB payload bundle</a></li>
    <li><a href="${INSTALLER_ISO_URL}">Public Beagle OS installer ISO</a></li>
    <li>VM-specific installer scripts now download the installer ISO, write the USB stick and embed the selected VM profile for unattended Beagle deployment.</li>
    <li>The generic installer remains available as fallback when no VM-specific preset should be embedded.</li>
    <li><a href="${DOWNLOADS_PATH%/}/beagle-downloads-status.json">Status JSON</a></li>
    <li><a href="${DOWNLOADS_PATH%/}/SHA256SUMS">SHA256SUMS</a></li>
  </ul>
  <p>The hosted USB installers pull the Beagle installer ISO during USB creation, then embed the selected VM profile so the installed thin client boots directly into Beagle Stream Client for that target VM.</p>
  <table>
    <tr><th>Release version</th><td><code>${VERSION}</code></td></tr>
    <tr><th>Server</th><td><code>${SERVER_NAME}</code></td></tr>
    <tr><th>VM installer template</th><td><code>${VM_INSTALLER_URL_TEMPLATE}</code></td></tr>
    <tr><th>VM Windows installer template</th><td><code>${VM_WINDOWS_INSTALLER_URL_TEMPLATE}</code></td></tr>
    <tr><th>VM Windows live USB template</th><td><code>${VM_WINDOWS_LIVE_USB_URL_TEMPLATE}</code></td></tr>
    <tr><th>Status JSON</th><td><a href="${DOWNLOADS_PATH%/}/beagle-downloads-status.json">${STATUS_URL}</a></td></tr>
    <tr><th>SHA256SUMS</th><td><a href="${DOWNLOADS_PATH%/}/SHA256SUMS">${SHA256SUMS_URL}</a></td></tr>
    <tr><th>Hosted installer SHA256</th><td><code>${INSTALLER_SHA256}</code></td></tr>
    <tr><th>Payload SHA256</th><td><code>${PAYLOAD_SHA256}</code></td></tr>
    <tr><th>Bootstrap alias SHA256</th><td><code>${BOOTSTRAP_SHA256}</code></td></tr>
  </table>
</body>
</html>
EOF

python3 "$PREPARE_HOST_DOWNLOADS_HELPER" write-download-status \
  --status-path "$STATUS_JSON_PATH" \
  --version "$VERSION" \
  --server-name "$SERVER_NAME" \
  --listen-port "$LISTEN_PORT" \
  --downloads-path "$DOWNLOADS_PATH" \
  --installer-url "$INSTALLER_URL" \
  --live-usb-url "$LIVE_USB_URL" \
  --installer-windows-url "$WINDOWS_INSTALLER_URL" \
  --live-usb-windows-url "$WINDOWS_LIVE_USB_URL" \
  --bootstrap-url "$BOOTSTRAP_VERSIONED_URL" \
  --payload-url "$PAYLOAD_VERSIONED_URL" \
  --installer-iso-url "$INSTALLER_ISO_URL" \
  --status-url "$STATUS_URL" \
  --sha256sums-url "$SHA256SUMS_URL" \
  --installer-path "$HOST_INSTALLER_LATEST" \
  --live-usb-path "$HOST_LIVE_USB_LATEST" \
  --installer-windows-path "$HOST_WINDOWS_INSTALLER_LATEST" \
  --live-usb-windows-path "$HOST_WINDOWS_LIVE_USB_LATEST" \
  --payload-path "$DIST_DIR/pve-thin-client-usb-payload-latest.tar.gz" \
  --installer-sha256 "$INSTALLER_SHA256" \
  --bootstrap-sha256 "$BOOTSTRAP_SHA256" \
  --payload-sha256 "$PAYLOAD_SHA256" \
  --vm-installer-url-template "$VM_INSTALLER_URL_TEMPLATE" \
  --vm-windows-installer-url-template "$VM_WINDOWS_INSTALLER_URL_TEMPLATE" \
  --vm-windows-live-usb-url-template "$VM_WINDOWS_LIVE_USB_URL_TEMPLATE" \
  --vm-live-usb-url-template "$VM_LIVE_USB_URL_TEMPLATE" \
  --vm-installers-path "$VM_INSTALLERS_METADATA_PATH"

echo "Prepared host-local download artifacts under $DIST_DIR"
echo "Hosted USB installer URL: $INSTALLER_URL"
echo "Hosted live USB URL: $LIVE_USB_URL"
echo "Hosted Windows live USB URL: $WINDOWS_LIVE_USB_URL"
