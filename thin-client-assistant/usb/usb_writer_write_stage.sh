#!/usr/bin/env bash

partition_suffix() {
  local device="$1"
  local number="$2"
  if [[ "$device" =~ [0-9]$ ]]; then
    printf '%sp%s\n' "$device" "$number"
  else
    printf '%s%s\n' "$device" "$number"
  fi
}

release_target_device() {
  local mountpoint=""
  local part=""
  local parts=()

  mapfile -t parts < <(lsblk -nrpo NAME "$TARGET_DEVICE" | tail -n +2)
  for part in "${parts[@]}"; do
    while IFS= read -r mountpoint; do
      [[ -n "$mountpoint" ]] || continue
      umount "$mountpoint"
    done < <(findmnt -rn -S "$part" -o TARGET 2>/dev/null || true)
  done

  partprobe "$TARGET_DEVICE" || true
  udevadm settle || true
}

write_usb_manifest() {
  local mount_dir="$1"
  local payload_source installer_sha payload_sha bundled_payload_relpath

  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
    bundled_payload_relpath="live"
  else
    bundled_payload_relpath="pve-thin-client/live"
  fi
  payload_source="$(resolve_usb_install_payload_source "$REPO_ROOT")"
  if [[ -f "$mount_dir/start-installer-menu.sh" ]]; then
    installer_sha="$(sha256sum "$mount_dir/start-installer-menu.sh" | awk '{print $1}')"
  else
    installer_sha=""
  fi
  payload_sha="$(sha256sum "$ASSET_DIR/filesystem.squashfs" | awk '{print $1}')"

  python3 "$(usb_manifest_helper)" write-usb-manifest \
    --path "$mount_dir/.pve-dcv-usb-manifest.json" \
    --project-version "$PROJECT_VERSION" \
    --usb-label "$USB_LABEL" \
    --target-device "$TARGET_DEVICE" \
    --payload-source "$payload_source" \
    --payload-source-url "$payload_source" \
    --payload-source-kind bundled-usb \
    --bundled-payload-relpath "$bundled_payload_relpath" \
    --start-installer-menu-sha256 "$installer_sha" \
    --filesystem-squashfs-sha256 "$payload_sha" \
    --preset-name "${PVE_THIN_CLIENT_PRESET_NAME:-}" \
    --usb-writer-variant "$USB_WRITER_VARIANT"

  if [[ -d "$mount_dir/pve-thin-client/live" ]]; then
    install -m 0644 "$mount_dir/.pve-dcv-usb-manifest.json" "$mount_dir/pve-thin-client/live/.pve-dcv-usb-manifest.json"
  elif [[ -d "$mount_dir/live" ]]; then
    install -m 0644 "$mount_dir/.pve-dcv-usb-manifest.json" "$mount_dir/live/.pve-dcv-usb-manifest.json"
  fi
}

write_usb_preset() {
  local mount_dir="$1"
  local preset_file
  local preset_live_file

  [[ -n "$PVE_THIN_CLIENT_PRESET_B64" ]] || return 0

  preset_file="$mount_dir/pve-thin-client/preset.env"
  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
    preset_live_file="$mount_dir/live/preset.env"
  else
    preset_live_file="$mount_dir/pve-thin-client/live/preset.env"
  fi
  install -d -m 0755 "$mount_dir/pve-thin-client"
  python3 - "$preset_file" "$PVE_THIN_CLIENT_PRESET_B64" <<'PY'
import base64
import sys
from pathlib import Path

target = Path(sys.argv[1])
payload = sys.argv[2].strip()
if not payload:
    raise SystemExit(0)

decoded = base64.b64decode(payload.encode("ascii"), validate=True)
target.write_bytes(decoded)
target.chmod(0o600)
PY

  # The live installer UI probes presets before escalating privileges.
  # Keep preset readable inside the live medium to avoid false "no preset" states.
  install -m 0644 "$preset_file" "$preset_live_file"
}

write_live_state_config() {
  local mount_dir="$1"
  local preset_file=""
  local live_state_dir="$mount_dir/pve-thin-client/state"

  [[ -n "$PVE_THIN_CLIENT_PRESET_B64" ]] || {
    echo "Live USB creation requires an embedded VM preset." >&2
    exit 1
  }

  # Only the canonical shell assignments emitted by the dashboard are loaded.
  # Keep the temporary file inside the private staging tree on every exit path.
  preset_file="$mount_dir/.live-profile"
  PVE_THIN_CLIENT_PRESET_B64="$PVE_THIN_CLIENT_PRESET_B64" python3 - "$preset_file" <<'PY'
import base64
import os
import re
import shlex
import sys
from pathlib import Path

payload = base64.b64decode(os.environ["PVE_THIN_CLIENT_PRESET_B64"], validate=True).decode("utf-8")
values = {}
for line in payload.splitlines():
    if not line or line.startswith("#"):
        continue
    key, sep, value = line.partition("=")
    if not sep or not re.fullmatch(r"PVE_THIN_CLIENT_PRESET_[A-Z0-9_]+", key) or key in values:
        raise SystemExit("Invalid VM preset assignment")
    parts = shlex.split(value)
    if len(parts) != 1:
        raise SystemExit("Invalid VM preset value")
    values[key] = parts[0]
if not values:
    raise SystemExit("Empty VM preset")
Path(sys.argv[1]).write_text("".join(f"{key}={shlex.quote(value)}\n" for key, value in values.items()), encoding="utf-8")
PY

  set -a
  # shellcheck disable=SC1090
  source "$preset_file"
  set +a

  if [[ "${PVE_THIN_CLIENT_PRESET_DEFAULT_MODE:-BEAGLE_STREAM_CLIENT}" == "BEAGLE_STREAM_CLIENT" ]]; then
    if [[ -z "${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_USERNAME:-}" || -z "${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PASSWORD:-}" ]]; then
      echo "Live USB preset is missing Beagle Stream Server API credentials (username/password)." >&2
      exit 1
    fi
  fi

  install -d -m 0755 "$live_state_dir"
  install -d -m 0755 "$live_state_dir/debug"
  cat >"$live_state_dir/debug/README.txt" <<'EOF'
Beagle OS Live USB runtime debug directory.

The booted thin client writes redacted network, SSH and runtime service reports
here as latest.log plus timestamped logs. This directory is persistent on Live
USB media and is safe to inspect after failed boots.
EOF

  MODE="${PVE_THIN_CLIENT_PRESET_DEFAULT_MODE:-BEAGLE_STREAM_CLIENT}"
  if [[ -z "$MODE" && -n "${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_HOST:-}" ]]; then
    MODE="BEAGLE_STREAM_CLIENT"
  fi
  [[ -n "$MODE" ]] || {
    echo "Live USB preset does not define a supported default mode." >&2
    exit 1
  }

  PRESET_CONNECTION_METHOD="${PVE_THIN_CLIENT_PRESET_CONNECTION_METHOD:-}"
  if [[ -z "$PRESET_CONNECTION_METHOD" ]]; then
    if [[ "${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_MODE:-}" == "broker" ]]; then
      PRESET_CONNECTION_METHOD="broker"
    else
      PRESET_CONNECTION_METHOD="direct"
    fi
  fi

  MODE="$MODE" \
  PROFILE_NAME="${PVE_THIN_CLIENT_PRESET_PROFILE_NAME:-default}" \
  RUNTIME_USER="thinclient" \
  AUTOSTART="${PVE_THIN_CLIENT_PRESET_AUTOSTART:-1}" \
  HOSTNAME_VALUE="${PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE:-beagle-live}" \
  CONNECTION_METHOD="$PRESET_CONNECTION_METHOD" \
  NETWORK_MODE="${PVE_THIN_CLIENT_PRESET_NETWORK_MODE:-dhcp}" \
  NETWORK_INTERFACE="${PVE_THIN_CLIENT_PRESET_NETWORK_INTERFACE:-}" \
  NETWORK_STATIC_ADDRESS="${PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_ADDRESS:-}" \
  NETWORK_STATIC_PREFIX="${PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_PREFIX:-24}" \
  NETWORK_GATEWAY="${PVE_THIN_CLIENT_PRESET_NETWORK_GATEWAY:-}" \
  NETWORK_DNS_SERVERS="${PVE_THIN_CLIENT_PRESET_NETWORK_DNS_SERVERS:-1.1.1.1 8.8.8.8}" \
  BEAGLE_STREAM_CLIENT_HOST="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_HOST:-}" \
  BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_CLIENT_HOST="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_CLIENT_HOST:-}" \
  BEAGLE_STREAM_CLIENT_LOCAL_HOST="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_LOCAL_HOST:-}" \
  BEAGLE_STREAM_CLIENT_PORT="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_PORT:-}" \
  BEAGLE_STREAM_CLIENT_APP="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_APP:-Desktop}" \
  BEAGLE_STREAM_CLIENT_BIN="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_BIN:-beagle-stream-client}" \
  BEAGLE_STREAM_CLIENT_RESOLUTION="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_RESOLUTION:-auto}" \
  BEAGLE_STREAM_CLIENT_FPS="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_FPS:-auto}" \
  BEAGLE_STREAM_CLIENT_BITRATE="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_BITRATE:-auto}" \
  BEAGLE_STREAM_CLIENT_VIDEO_CODEC="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_VIDEO_CODEC:-H.264}" \
  BEAGLE_STREAM_CLIENT_VIDEO_DECODER="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_VIDEO_DECODER:-auto}" \
  BEAGLE_STREAM_CLIENT_AUDIO_CONFIG="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG:-stereo}" \
  BEAGLE_STREAM_CLIENT_ABSOLUTE_MOUSE="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_ABSOLUTE_MOUSE:-1}" \
  BEAGLE_STREAM_CLIENT_QUIT_AFTER="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_QUIT_AFTER:-0}" \
  BEAGLE_STREAM_SERVER_API_URL="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_API_URL:-}" \
  BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_SERVER_API_URL="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_SERVER_API_URL:-}" \
  BEAGLE_SCHEME="${PVE_THIN_CLIENT_PRESET_BEAGLE_SCHEME:-https}" \
  BEAGLE_HOST="${PVE_THIN_CLIENT_PRESET_BEAGLE_HOST:-}" \
  BEAGLE_PORT="${PVE_THIN_CLIENT_PRESET_BEAGLE_PORT:-8006}" \
  BEAGLE_NODE="${PVE_THIN_CLIENT_PRESET_BEAGLE_NODE:-}" \
  BEAGLE_VMID="${PVE_THIN_CLIENT_PRESET_BEAGLE_VMID:-}" \
  BEAGLE_REALM="${PVE_THIN_CLIENT_PRESET_BEAGLE_REALM:-pam}" \
  BEAGLE_VERIFY_TLS="${PVE_THIN_CLIENT_PRESET_BEAGLE_VERIFY_TLS:-1}" \
  CONNECTION_USERNAME="${PVE_THIN_CLIENT_PRESET_BEAGLE_USERNAME:-}" \
  CONNECTION_PASSWORD="${PVE_THIN_CLIENT_PRESET_BEAGLE_PASSWORD:-}" \
  CONNECTION_TOKEN="${PVE_THIN_CLIENT_PRESET_BEAGLE_TOKEN:-}" \
  BEAGLE_MANAGER_URL="${PVE_THIN_CLIENT_PRESET_BEAGLE_MANAGER_URL:-}" \
  BEAGLE_MANAGER_PINNED_PUBKEY="${PVE_THIN_CLIENT_PRESET_BEAGLE_MANAGER_PINNED_PUBKEY:-}" \
  BEAGLE_ENROLLMENT_URL="${PVE_THIN_CLIENT_PRESET_BEAGLE_ENROLLMENT_URL:-}" \
  BEAGLE_MANAGER_TOKEN="${PVE_THIN_CLIENT_PRESET_BEAGLE_MANAGER_TOKEN:-}" \
  BEAGLE_ENROLLMENT_TOKEN="${PVE_THIN_CLIENT_PRESET_BEAGLE_ENROLLMENT_TOKEN:-}" \
  BEAGLE_EGRESS_MODE="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_MODE:-full}" \
  BEAGLE_EGRESS_TYPE="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_TYPE:-wireguard}" \
  BEAGLE_EGRESS_INTERFACE="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_INTERFACE:-wg-beagle}" \
  BEAGLE_EGRESS_DOMAINS="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_DOMAINS:-}" \
  BEAGLE_EGRESS_RESOLVERS="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_RESOLVERS:-}" \
  BEAGLE_EGRESS_ALLOWED_IPS="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_ALLOWED_IPS:-}" \
  BEAGLE_EGRESS_WG_ADDRESS="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_ADDRESS:-}" \
  BEAGLE_EGRESS_WG_DNS="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_DNS:-}" \
  BEAGLE_EGRESS_WG_PUBLIC_KEY="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PUBLIC_KEY:-}" \
  BEAGLE_EGRESS_WG_ENDPOINT="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_ENDPOINT:-}" \
  BEAGLE_EGRESS_WG_PRIVATE_KEY="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PRIVATE_KEY:-}" \
  BEAGLE_EGRESS_WG_PRESHARED_KEY="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PRESHARED_KEY:-}" \
  BEAGLE_EGRESS_WG_PERSISTENT_KEEPALIVE="${PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PERSISTENT_KEEPALIVE:-25}" \
  IDENTITY_HOSTNAME="${PVE_THIN_CLIENT_PRESET_IDENTITY_HOSTNAME:-${PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE:-}}" \
  IDENTITY_TIMEZONE="${PVE_THIN_CLIENT_PRESET_IDENTITY_TIMEZONE:-}" \
  IDENTITY_LOCALE="${PVE_THIN_CLIENT_PRESET_IDENTITY_LOCALE:-}" \
  IDENTITY_KEYMAP="${PVE_THIN_CLIENT_PRESET_IDENTITY_KEYMAP:-}" \
  IDENTITY_CHROME_PROFILE="${PVE_THIN_CLIENT_PRESET_IDENTITY_CHROME_PROFILE:-default}" \
  BEAGLE_STREAM_SERVER_USERNAME="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_USERNAME:-}" \
  BEAGLE_STREAM_SERVER_PASSWORD="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PASSWORD:-}" \
  BEAGLE_STREAM_SERVER_PINNED_PUBKEY="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PINNED_PUBKEY:-}" \
  BEAGLE_STREAM_SERVER_NAME="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_NAME:-}" \
  BEAGLE_STREAM_SERVER_STREAM_PORT="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_STREAM_PORT:-}" \
  BEAGLE_STREAM_SERVER_UNIQUEID="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_UNIQUEID:-}" \
  BEAGLE_STREAM_SERVER_CERT_B64="${PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_CERT_B64:-}" \
  BEAGLE_USB_ENABLED="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_ENABLED:-}" \
  BEAGLE_USB_TUNNEL_HOST="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_HOST:-}" \
  BEAGLE_USB_TUNNEL_USER="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_USER:-}" \
  BEAGLE_USB_TUNNEL_PORT="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_PORT:-}" \
  BEAGLE_AUDIO_INPUT_PORT="${PVE_THIN_CLIENT_PRESET_BEAGLE_AUDIO_INPUT_PORT:-}" \
  BEAGLE_CAMERA_STREAM_PORT="${PVE_THIN_CLIENT_PRESET_BEAGLE_CAMERA_STREAM_PORT:-}" \
  BEAGLE_USB_ATTACH_HOST="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_ATTACH_HOST:-}" \
  BEAGLE_USB_TUNNEL_PRIVATE_KEY_B64="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_PRIVATE_KEY_B64:-}" \
  BEAGLE_USB_TUNNEL_KNOWN_HOST_B64="${PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_KNOWN_HOST_B64:-}" \
  RUNTIME_PASSWORD="${PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD:-}" \
    "$REPO_ROOT/thin-client-assistant/installer/write-config.sh" "$live_state_dir"

  if [[ ! -f "$live_state_dir/local-auth.env" ]]; then
    printf '%s\n' "local-auth.env missing after write-config; restoring runtime password file" >&2
    (umask 077; printf 'PVE_THIN_CLIENT_RUNTIME_PASSWORD=%q\n' "${PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD:-}" >"$live_state_dir/local-auth.env")
  fi

  if [[ ! -f "$live_state_dir/local-auth.env" ]]; then
    echo "Failed to persist local-auth.env to $live_state_dir" >&2
    exit 1
  fi

  rm -f "$preset_file"
}

boot_ip_arg() {
  local network_mode="$1"
  local network_static_address="$2"
  local network_static_prefix="$3"
  local network_gateway="$4"
  local hostname_value="$5"
  local network_interface="$6"
  local netmask=""

  if [[ "$network_mode" == "dhcp" || -z "$network_static_address" || -z "$network_interface" ]]; then
    # The runtime network menu starts DHCP. Initramfs DHCP blocks Wi-Fi and offline boots.
    printf 'ip=none'
    return 0
  fi

  netmask="$(python3 - "$network_static_prefix" <<'PY'
import ipaddress
import sys
print(ipaddress.ip_network(f"0.0.0.0/{int(sys.argv[1])}").netmask)
PY
)"
  printf 'ip=%s::%s:%s:%s:%s:none' \
    "$network_static_address" \
    "$network_gateway" \
    "$netmask" \
    "$hostname_value" \
    "$network_interface"
}

usb_writer_print_write_plan() {
  local bootstrap_source install_payload_source media_label live_assets_path

  bootstrap_source="$(resolve_usb_plan_bootstrap_source "$REPO_ROOT")"
  install_payload_source="$(resolve_usb_install_payload_source "$REPO_ROOT")"
  media_label="$(usb_writer_media_label "$USB_WRITER_VARIANT")"
  live_assets_path="$(usb_writer_live_assets_path "$USB_WRITER_VARIANT")"
  cat <<EOF
Dry run only. No changes were written.
Target device: $TARGET_DEVICE
USB label: $USB_LABEL
Project version: $PROJECT_VERSION
Bootstrap source: ${bootstrap_source}
Install payload source: ${install_payload_source}
Preset profile: ${PVE_THIN_CLIENT_PRESET_NAME:-generic}
USB variant: ${USB_WRITER_VARIANT}
Planned partitions:
  1. Active MBR FAT32 EFI/data partition (4 MiB - 100%), BIOS boot code in the preceding gap
Copied assets:
  - live kernel, initrd and squashfs from ${install_payload_source} to ${live_assets_path}
  - thin-client assistant sources
  - embedded VM preset profile$( [[ "$USB_WRITER_VARIANT" == "live" ]] && printf ' and runtime state' )
  - docs, README, LICENSE, CHANGELOG
  - generated USB manifest
Result:
  - bootable Beagle OS ${media_label} USB medium
EOF
}

verify_written_usb() {
  local usb_partition="$1" mount_dir="$2" live_mount_dir="$3"
  sync -f "$mount_dir"
  umount "$mount_dir"
  blockdev --flushbufs "$usb_partition"
  mount -o ro,nosuid,nodev "$usb_partition" "$mount_dir"
  if ! cmp "$ASSET_DIR/SHA256SUMS" "$live_mount_dir/SHA256SUMS" ||
     ! (cd "$live_mount_dir" && sha256sum --strict -c SHA256SUMS); then
    echo "USB read-back failed on $usb_partition. The written files differ from the verified download. Check the stick and USB port before installing." >&2
    return 1
  fi
}

write_usb() (
  local mount_dir usb_partition usb_uuid runtime_ip_args staged usb_writer_scratch
  local live_mount_dir hostname_value network_mode network_static_address network_static_prefix network_gateway network_interface
  local grub_default_index="0" grub_timeout="5"

  if [[ "$DRY_RUN" == "1" ]]; then
    print_write_plan
    return 0
  fi

  usb_writer_scratch="$(mktemp -d)"
  mount_dir="$usb_writer_scratch/mount"
  staged="$usb_writer_scratch/profile"
  # On exit a nested helper may still have its own mount_dir in scope.
  trap 'rm -rf -- "$usb_writer_scratch/profile"
        if mountpoint -q "$usb_writer_scratch/mount"; then umount "$usb_writer_scratch/mount"; fi
        rmdir "$usb_writer_scratch/mount" "$usb_writer_scratch"' EXIT
  mkdir "$mount_dir" "$staged"

  # Fail on a missing or malformed profile and invalid network settings before
  # erasing the selected USB stick. Copy the very same configuration afterwards.
  install -d "$staged/pve-thin-client"
  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
    install -d "$staged/live"
  else
    install -d "$staged/pve-thin-client/live"
  fi
  write_usb_preset "$staged"
  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
    write_live_state_config "$staged"
    hostname_value="${PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE:-beagle-live}"
    network_mode="${PVE_THIN_CLIENT_PRESET_NETWORK_MODE:-dhcp}"
    network_static_address="${PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_ADDRESS:-}"
    network_static_prefix="${PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_PREFIX:-24}"
    network_gateway="${PVE_THIN_CLIENT_PRESET_NETWORK_GATEWAY:-}"
    network_interface="${PVE_THIN_CLIENT_PRESET_NETWORK_INTERFACE:-eth0}"
    [[ "$hostname_value" =~ ^[[:alnum:]][[:alnum:].-]*$ && "$network_interface" =~ ^[[:alnum:]_.:-]+$ ]] || {
      echo "Invalid hostname or network interface in VM preset." >&2
      exit 1
    }
    if [[ "$network_mode" == static ]]; then
      python3 - "$network_static_address" "$network_static_prefix" "$network_gateway" <<'PY'
import ipaddress
import sys
ipaddress.IPv4Interface(f"{sys.argv[1]}/{sys.argv[2]}")
if sys.argv[3]:
    ipaddress.IPv4Address(sys.argv[3])
PY
    fi
    runtime_ip_args="$(boot_ip_arg "$network_mode" "$network_static_address" "$network_static_prefix" "$network_gateway" "$hostname_value" "$network_interface")"
  fi
  ensure_target_is_safe
  if [[ -z "${USB_CONFIRMED_ID:-}" || "$(lsblk -dno MAJ:MIN,SIZE,SERIAL,WWN "$TARGET_DEVICE")" != "$USB_CONFIRMED_ID" ]]; then
    echo "USB device changed after confirmation. No data was written." >&2
    exit 1
  fi
  release_target_device
  wipefs -a "$TARGET_DEVICE"
  # Use a classic active MBR FAT32 partition for maximum boot visibility on
  # older BIOS/CSM firmware. UEFI removable boot still works from
  # /EFI/BOOT/BOOTX64.EFI on the same FAT32 partition.
  parted -s "$TARGET_DEVICE" mklabel msdos
  parted -s "$TARGET_DEVICE" mkpart primary fat32 4MiB 100%
  parted -s "$TARGET_DEVICE" set 1 boot on
  parted -s "$TARGET_DEVICE" set 1 lba on
  partprobe "$TARGET_DEVICE"
  udevadm settle

  usb_partition="$(partition_suffix "$TARGET_DEVICE" 1)"
  for _ in $(seq 1 20); do
    [[ -b "$usb_partition" ]] && break
    sleep 1
    udevadm settle || true
  done
  [[ -b "$usb_partition" ]] || {
    echo "EFI/data partition was not created on $TARGET_DEVICE" >&2
    exit 1
  }
  mkfs.vfat -F 32 -n "$USB_LABEL" "$usb_partition"
  usb_uuid="$(blkid -s UUID -o value "$usb_partition" 2>/dev/null || true)"
  [[ -n "$usb_uuid" ]] || {
    echo "Unable to determine UUID for USB installer partition $usb_partition" >&2
    exit 1
  }
  mount "$usb_partition" "$mount_dir"

  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
    live_mount_dir="$mount_dir/live"
  else
    live_mount_dir="$mount_dir/pve-thin-client/live"
  fi

  install -d -m 0755 \
    "$mount_dir/boot/grub" \
    "$live_mount_dir" \
    "$mount_dir/pve-dcv-integration"
  install -d -m 0755 "$mount_dir/pve-thin-client"

  install -m 0644 "$ASSET_DIR/vmlinuz" "$live_mount_dir/vmlinuz"
  install -m 0644 "$ASSET_DIR/initrd.img" "$live_mount_dir/initrd.img"
  install -m 0644 "$ASSET_DIR/filesystem.squashfs" "$live_mount_dir/filesystem.squashfs"
  install -m 0644 "$ASSET_DIR/SHA256SUMS" "$live_mount_dir/SHA256SUMS"

  rsync -rlt --delete \
    --no-owner \
    --no-group \
    --no-perms \
    --exclude 'live-build' \
    "$REPO_ROOT/thin-client-assistant/" "$mount_dir/pve-dcv-integration/thin-client-assistant/"
  if [[ -d "$REPO_ROOT/docs" ]]; then
    rsync -rlt \
      --no-owner \
      --no-group \
      --no-perms \
      "$REPO_ROOT/docs/" "$mount_dir/pve-dcv-integration/docs/"
  fi
  [[ -f "$REPO_ROOT/README.md" ]] && install -m 0644 "$REPO_ROOT/README.md" "$mount_dir/pve-dcv-integration/README.md"
  [[ -f "$REPO_ROOT/LICENSE" ]] && install -m 0644 "$REPO_ROOT/LICENSE" "$mount_dir/pve-dcv-integration/LICENSE"
  [[ -f "$REPO_ROOT/CHANGELOG.md" ]] && install -m 0644 "$REPO_ROOT/CHANGELOG.md" "$mount_dir/pve-dcv-integration/CHANGELOG.md"
  if [[ "$USB_WRITER_VARIANT" == "installer" ]]; then
    install -m 0755 "$REPO_ROOT/thin-client-assistant/usb/start-installer-menu.sh" "$mount_dir/start-installer-menu.sh"
  fi
  if [[ -f "$GRUB_BACKGROUND_SRC" ]]; then
    install -m 0644 "$GRUB_BACKGROUND_SRC" "$mount_dir/boot/grub/background.jpg"
  fi
  cp -R "$staged/pve-thin-client/." "$mount_dir/pve-thin-client/"
  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
    cp -R "$staged/live/." "$mount_dir/live/"
  fi
  write_usb_manifest "$mount_dir"
  if [[ "$USB_WRITER_VARIANT" == "live" ]]; then
  # Default to removable media without reserving the entire image in RAM.
  # The optional RAM boot still needs the exact physical stick for state.
  local live_boot_runtime_args="live-media=removable live-media-path=live live-media-timeout=5 ignore_uuid ${runtime_ip_args} usbcore.autosuspend=-1 rootdelay=15 rootwait usb-storage.delay_use=5 idle=nomwait processor.max_cstate=1 mmc_core.use_spi_crc=N"
  local ram_media_args="${live_boot_runtime_args/live-media=removable/live-media=\/dev\/disk\/by-uuid\/$usb_uuid}"
  local live_boot_visible_args="console=tty0 console=ttyS0,115200n8 loglevel=5 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=1 consoleblank=0 plymouth.enable=0"
  local live_boot_safe_args="loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=0 console=tty0 console=ttyS0,115200n8 plymouth.enable=0 nomodeset irqpoll pci=nomsi noapic amd_iommu=off module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"
  local live_boot_legacy_args="loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=0 console=tty0 console=ttyS0,115200n8 plymouth.enable=0 nomodeset irqpoll noapic nolapic amd_iommu=off idle=poll module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"

cat > "$mount_dir/boot/grub/grub.cfg" <<EOF
insmod part_gpt
insmod part_msdos
insmod fat
insmod jpeg
insmod all_video
insmod gfxterm
insmod usb
insmod usb_keyboard
terminal_input console
set gfxmode=auto
terminal_output gfxterm
if [ -f /boot/grub/background.jpg ]; then
  background_image /boot/grub/background.jpg
fi
set color_normal=white/black
set color_highlight=cyan/black
set default=0
set timeout=10
set gfxpayload=text

menuentry 'Beagle OS Live' {
  search --no-floppy --fs-uuid --set=root ${usb_uuid}
  linux /live/vmlinuz boot=live components username=thinclient hostname=${hostname_value} ${live_boot_runtime_args} ${live_boot_visible_args} pve_thin_client.mode=runtime pve_thin_client.network_tui=1 pve_thin_client.debug=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Live (safe mode / AMD compat)' {
  search --no-floppy --fs-uuid --set=root ${usb_uuid}
  linux /live/vmlinuz boot=live components username=thinclient hostname=${hostname_value} ${live_boot_runtime_args} ${live_boot_safe_args} pve_thin_client.mode=runtime pve_thin_client.network_tui=1 pve_thin_client.debug=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Live (legacy IRQ / no ACPI)' {
  search --no-floppy --fs-uuid --set=root ${usb_uuid}
  linux /live/vmlinuz boot=live components username=thinclient hostname=${hostname_value} ${live_boot_runtime_args} ${live_boot_legacy_args} pve_thin_client.mode=runtime pve_thin_client.network_tui=1 pve_thin_client.debug=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Live (copy to RAM compatibility)' {
  search --no-floppy --fs-uuid --set=root ${usb_uuid}
  linux /live/vmlinuz boot=live components username=thinclient hostname=${hostname_value} ${ram_media_args} ${live_boot_safe_args} toram pve_thin_client.mode=runtime pve_thin_client.network_tui=1 pve_thin_client.debug=1
  initrd /live/initrd.img
}
EOF
  else
    # Preset-specific installer media should boot straight into the text
    # installer path. The installer stick itself is TUI-only; there is no
    # graphical installer session on USB media anymore.
    if [[ -n "${PVE_THIN_CLIENT_PRESET_B64:-}" || -n "${PVE_THIN_CLIENT_PRESET_NAME:-}" ]]; then
      grub_default_index="0"
      grub_timeout="0"
    fi

    local installer_boot_media_args="live-media=removable live-media-path=pve-thin-client/live live-media-timeout=5 ignore_uuid ip=none usbcore.autosuspend=-1 rootdelay=15 rootwait usb-storage.delay_use=5 idle=nomwait processor.max_cstate=1"
    local installer_boot_visible_args="console=tty0 console=ttyS0,115200n8 loglevel=5 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=1 consoleblank=0 plymouth.enable=0"
    local installer_boot_safe_args="console=tty0 console=ttyS0,115200n8 loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no plymouth.enable=0 nomodeset irqpoll pci=nomsi noapic amd_iommu=off module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"
    local installer_boot_legacy_args="console=tty0 console=ttyS0,115200n8 loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no plymouth.enable=0 nomodeset irqpoll noapic nolapic amd_iommu=off idle=poll module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"

    cat > "$mount_dir/boot/grub/grub.cfg" <<EOF
insmod part_gpt
insmod part_msdos
insmod fat
insmod jpeg
insmod all_video
insmod gfxterm
insmod usb
insmod usb_keyboard
terminal_input console
set gfxmode=auto
terminal_output gfxterm
if [ -f /boot/grub/background.jpg ]; then
  background_image /boot/grub/background.jpg
fi
set color_normal=white/black
set color_highlight=cyan/black
set default=${grub_default_index}
set timeout=${grub_timeout}
set gfxpayload=text

menuentry 'Beagle OS Installer' {
  linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer ${installer_boot_media_args} ${installer_boot_visible_args} systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Beagle OS Installer (compatibility mode)' {
  linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer ${installer_boot_media_args} ${installer_boot_safe_args} systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Beagle OS Installer (legacy IRQ mode)' {
  linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer ${installer_boot_media_args} ${installer_boot_legacy_args} systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Beagle OS Installer (copy to RAM compatibility mode)' {
  linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer ${installer_boot_media_args} ${installer_boot_safe_args} toram systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Boot from local disk' {
  exit
}
EOF
  fi

  grub-install --target=i386-pc --boot-directory="$mount_dir/boot" "$TARGET_DEVICE"
  grub-install \
    --target=x86_64-efi \
    --efi-directory="$mount_dir" \
    --boot-directory="$mount_dir/boot" \
    --removable \
    --no-nvram

  # Fix BOOTX64.CSV: remove any upstream branding (e.g. Ubuntu) so that the
  # InsydeH20 EFI menu shows "Beagle OS" instead.
  local efi_boot_dir="$mount_dir/EFI/BOOT"
  if [[ -d "$efi_boot_dir" ]]; then
    printf 'BOOTX64.EFI,Beagle OS,,Beagle OS Live USB\n' > "$efi_boot_dir/BOOTX64.CSV"
    # Replace the hardcoded disk hint in EFI/BOOT/grub.cfg with a pure UUID
    # search so the stick boots correctly regardless of disk enumeration order.
    if [[ -f "$efi_boot_dir/grub.cfg" ]]; then
      sed -i 's/^search\.fs_uuid \([^ ]*\) root .*/search --no-floppy --fs-uuid --set=root \1/' \
        "$efi_boot_dir/grub.cfg"
    fi
  fi

  verify_written_usb "$usb_partition" "$mount_dir" "$live_mount_dir"
  umount "$mount_dir"
)
