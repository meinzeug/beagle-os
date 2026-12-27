#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT_DIR/scripts/lib/disk_guardrails.sh"
source "$ROOT_DIR/scripts/lib/artifact_lock.sh"
LB_TEMPLATE_DIR="$ROOT_DIR/thin-client-assistant/live-build"
BUILD_DIR="${THINCLIENT_BUILD_DIR:-$ROOT_DIR/.build/pve-thin-client-live-build}"
DIST_DIR="${THINCLIENT_DIST_DIR:-$ROOT_DIR/dist/pve-thin-client-installer}"
THINCLIENT_ARCH="${THINCLIENT_ARCH:-amd64}"
PROJECT_VERSION="$(tr -d ' \n\r' < "$ROOT_DIR/VERSION" 2>/dev/null || echo dev)"
THINCLIENT_MIN_BUILD_FREE_GIB="${BEAGLE_THINCLIENT_MIN_BUILD_FREE_GIB:-16}"
THINCLIENT_MIN_DIST_FREE_GIB="${BEAGLE_THINCLIENT_MIN_DIST_FREE_GIB:-4}"
THINCLIENT_LB_BUILD_ATTEMPTS="${BEAGLE_THINCLIENT_LB_BUILD_ATTEMPTS:-2}"
THINCLIENT_SKIP_MANUAL_ISO="${BEAGLE_THINCLIENT_SKIP_MANUAL_ISO:-0}"
OWNER_UID="${SUDO_UID:-$(id -u)}"
OWNER_GID="${SUDO_GID:-$(id -g)}"
BEAGLE_STREAM_CLIENT_DEFAULT_URL="https://github.com/meinzeug/beagle-stream-client/releases/latest/download/BeagleStream-latest-x86_64.AppImage"
BEAGLE_STREAM_CLIENT_URL="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_URL:-${BEAGLE_STREAM_CLIENT_URL:-$BEAGLE_STREAM_CLIENT_DEFAULT_URL}}"
BEAGLE_STREAM_CLIENT_SHA256="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_SHA256:-${BEAGLE_STREAM_CLIENT_SHA256:-}}"
BEAGLE_STREAM_CLIENT_SHA256SUMS_URL="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_SHA256SUMS_URL:-${BEAGLE_STREAM_CLIENT_SHA256SUMS_URL:-${BEAGLE_STREAM_CLIENT_URL%/*}/SHA256SUMS}}"
GRUB_BACKGROUND_SRC="$ROOT_DIR/thin-client-assistant/usb/assets/grub-background.jpg"
ROOTFS_STAGE_DIR="$BUILD_DIR/rootfs-stage"
THINCLIENT_USER="thinclient"
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"

build_windows_usb_boot_files() {
  local dest="$1"
  local -a modules=(part_msdos fat normal configfile linux gzio test reboot halt serial echo sleep)
  install -d -m 0755 "$dest"
  # Windows cannot run grub-install. Provide a relocatable GRUB for the
  # removable EFI path and a contiguous BIOS core starting at sector one.
  # Do not reuse the optical image's embedded ISO UUID or its El Torito loader.
  # EFI supplies the boot partition. BIOS supplies the disk and the writer
  # always creates partition one. Keep both relative to the selected device.
  # An embedded early GRUB script cannot use normal-mode conditionals.
  grub-mkimage -O x86_64-efi -p /boot/grub -o "$dest/bootx64.efi" \
    efi_gop all_video "${modules[@]}"
  grub-mkimage -O i386-pc -p '(,msdos1)/boot/grub' -o "$dest/core.img" \
    biosdisk "${modules[@]}"
  install -m 0644 /usr/lib/grub/i386-pc/boot.img "$dest/boot.img"
  # Refuse to publish a BIOS pair with a different blocklist layout.
  python3 - "$dest" <<'PY'
from pathlib import Path
import struct
import sys

root = Path(sys.argv[1])
boot = (root / "boot.img").read_bytes()
core = (root / "core.img").read_bytes()
if len(boot) != 512 or boot[510:] != b"\x55\xaa" or struct.unpack_from("<Q", boot, 92)[0] != 1:
    raise SystemExit("Unsupported GRUB BIOS boot sector")
if not 512 < len(core) <= 1024 * 1024 - 512:
    raise SystemExit("GRUB core must fit in the reserved MBR gap")
if struct.unpack_from("<QHH", core, 500) != (2, (len(core) - 1) // 512, 0x820):
    raise SystemExit("GRUB BIOS core does not load contiguous sectors")
PY
  (cd "$dest" && sha256sum boot.img core.img bootx64.efi > SHA256SUMS)
}

build_manual_iso() (
  set -e
  local live_dir="${1:-$DIST_DIR/live}" iso_output="${2:-$DIST_DIR/beagle-os-installer-${THINCLIENT_ARCH}.iso}"
  local staging iso_root grub_cfg name
  staging="$(mktemp -d "$(dirname "$iso_output")/.beagle-iso.XXXXXXXX")"
  trap 'rm -rf "$staging"' EXIT
  iso_root="$staging/root"
  grub_cfg="$iso_root/boot/grub/grub.cfg"
  mkdir -p "$iso_root/boot/grub" "$iso_root/live"
  for name in vmlinuz initrd.img filesystem.squashfs SHA256SUMS; do
    cp --reflink=auto "$live_dir/$name" "$iso_root/live/$name"
  done
  (
    cd "$iso_root/live"
    for name in vmlinuz initrd.img filesystem.squashfs; do
      grep -Eq "^[0-9a-f]{64}  ${name//./\.}$" SHA256SUMS
    done
    [[ "$(wc -l < SHA256SUMS)" -eq 3 ]]
    sha256sum --strict -c SHA256SUMS
  )
  if [[ -f "$GRUB_BACKGROUND_SRC" ]]; then
    install -m 0644 "$GRUB_BACKGROUND_SRC" "$iso_root/boot/grub/background.jpg"
  fi

cat > "$grub_cfg" <<'EOF'
if [ "$grub_platform" = "pc" ]; then
  insmod biosdisk
fi
insmod part_msdos
insmod part_gpt
insmod iso9660
insmod fat
insmod jpeg
insmod all_video
insmod gfxterm
set gfxmode=auto
terminal_output gfxterm
if [ -f /boot/grub/background.jpg ]; then
  background_image /boot/grub/background.jpg
fi
set color_normal=white/black
set color_highlight=cyan/black
set default=0
set timeout_style=menu
set timeout=5
set gfxpayload=text
set beagle_usb_args='live-media=removable live-media-timeout=10 ignore_uuid ip=none usbcore.autosuspend=-1 rootdelay=15 rootwait usb-storage.delay_use=5 idle=nomwait processor.max_cstate=1'
set beagle_visible_args='console=tty0 console=ttyS0,115200n8 loglevel=5 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=1 consoleblank=0 plymouth.enable=0'
set beagle_safe_args='console=tty0 console=ttyS0,115200n8 loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no plymouth.enable=0 nomodeset irqpoll pci=nomsi noapic amd_iommu=off module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi'
set beagle_legacy_args='console=tty0 console=ttyS0,115200n8 loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no plymouth.enable=0 nomodeset irqpoll noapic nolapic amd_iommu=off idle=poll module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi'

menuentry 'Beagle OS Installer' {
  linux /live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $beagle_usb_args $beagle_visible_args systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Installer (compatibility mode)' {
  linux /live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $beagle_usb_args $beagle_safe_args systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Installer (legacy IRQ mode)' {
  linux /live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $beagle_usb_args $beagle_legacy_args systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Installer (copy to RAM compatibility mode)' {
  linux /live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $beagle_usb_args $beagle_safe_args toram systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /live/initrd.img
}
EOF

  build_windows_usb_boot_files "$iso_root/winusb"
  # Joliet keeps long live filenames readable when Windows mounts the ISO.
  grub-mkrescue -o "$staging/image.iso" "$iso_root" -- -volid "BEAGLE_OS" -joliet on >/dev/null
  chmod 0644 "$staging/image.iso" "$iso_root/live/SHA256SUMS"
  sync -f "$staging/image.iso"
  mv -fT "$staging/image.iso" "$iso_output"
  mv -fT "$iso_root/live/SHA256SUMS" "$iso_output.live.sha256"
  sha256sum "${BASH_SOURCE[0]}" | cut -d' ' -f1 >"$staging/builder.sha256"
  mv -fT "$staging/builder.sha256" "$iso_output.builder.sha256"
  if [[ "$#" -eq 0 ]]; then
    for name in "beagle-os-installer.iso" "pve-thin-client-installer-$THINCLIENT_ARCH.iso" "pve-thin-client-installer.iso"; do
      ln "$iso_output" "$staging/alias"
      mv -fT "$staging/alias" "$DIST_DIR/$name"
    done
  fi
)

if [[ "${1:-}" == "--iso-from-live" ]]; then
  [[ "$#" -eq 3 ]] || { echo "usage: $0 --iso-from-live LIVE_DIR DESTINATION.iso" >&2; exit 2; }
  build_manual_iso "$2" "$3"
  exit 0
fi

lock_rc=0
beagle_artifact_lock_acquire "build-thin-client-installer" || lock_rc=$?
if [[ "$lock_rc" -ne 0 ]]; then
  if [[ "$lock_rc" -eq 75 ]]; then
    echo "Skipping duplicate thin-client build because another artifact refresh already holds the lock."
    exit 0
  fi
  exit "$lock_rc"
fi

ensure_root() {
  if [[ "${EUID}" -eq 0 ]]; then
    return 0
  fi

  exec sudo \
    THINCLIENT_ARCH="$THINCLIENT_ARCH" \
    BEAGLE_THINCLIENT_MIN_BUILD_FREE_GIB="$THINCLIENT_MIN_BUILD_FREE_GIB" \
    BEAGLE_THINCLIENT_MIN_DIST_FREE_GIB="$THINCLIENT_MIN_DIST_FREE_GIB" \
    PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_URL="$BEAGLE_STREAM_CLIENT_URL" \
    PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_SHA256="$BEAGLE_STREAM_CLIENT_SHA256" \
    "$0" "$@"
}

verify_sha256() {
  local file_path="$1"
  local expected_sha="$2"
  local label="$3"
  local actual_sha=""

  [[ -n "$expected_sha" ]] || return 0
  actual_sha="$(sha256sum "$file_path" | awk '{print $1}')"
  if [[ "$actual_sha" != "$expected_sha" ]]; then
    echo "Checksum mismatch for ${label}: expected ${expected_sha}, got ${actual_sha}" >&2
    return 1
  fi
}

resolve_release_sha256() {
  local sums_url="$1"
  local asset_url="$2"
  local sums_file="$3"
  local asset_name expected_sha

  asset_name="${asset_url##*/}"
  curl -fL \
    --retry 8 \
    --retry-delay 3 \
    --retry-connrefused \
    --retry-all-errors \
    -o "$sums_file" \
    "$sums_url"
  expected_sha="$(awk -v asset="$asset_name" '$2 == asset || $2 == "dist/" asset { print $1; exit }' "$sums_file")"
  if [[ -z "$expected_sha" ]]; then
    echo "Checksum entry for ${asset_name} missing in ${sums_url}" >&2
    return 1
  fi
  printf '%s\n' "$expected_sha"
}

disable_beagle_enterprise_repo() {
  local found=0
  local file

  while IFS= read -r file; do
    grep -q 'enterprise.beagle.com' "$file" || continue
    cp "$file" "$file.beagle-backup"
    awk '!/enterprise\.beagle\.com/' "$file.beagle-backup" > "$file"
    found=1
  done < <(find /etc/apt -maxdepth 2 -type f \( -name '*.list' -o -name '*.sources' \) 2>/dev/null)

  return $(( ! found ))
}

restore_beagle_enterprise_repo() {
  local backup original

  while IFS= read -r backup; do
    original="${backup%.beagle-backup}"
    mv "$backup" "$original"
  done < <(find /etc/apt -maxdepth 2 -type f -name '*.beagle-backup' 2>/dev/null)
}

apt_update_with_beagle_fallback() {
  install -d -m 1777 /tmp
  chmod 1777 /tmp

  if apt-get update; then
    return 0
  fi

  if ! disable_beagle_enterprise_repo; then
    echo "apt-get update failed and no Beagle enterprise repository fallback was available." >&2
    exit 1
  fi

  if ! apt-get update; then
    restore_beagle_enterprise_repo
    exit 1
  fi
  restore_beagle_enterprise_repo
}

validate_thinclient_xml_configs() {
  local config_dir xml_file error_count=0

  config_dir="$1"
  
  echo "Validating XML configurations in thin-client build..."
  
  while IFS= read -r xml_file; do
    if ! python3 << EOF
import xml.etree.ElementTree as ET
import sys

try:
    ET.parse('$xml_file')
    sys.exit(0)
except ET.ParseError as e:
    print(f"✗ XML Parse Error in $xml_file: {e}", file=sys.stderr)
    print(f"  Line {e.position[0]}, Column {e.position[1]}", file=sys.stderr)
    sys.exit(1)
EOF
    then
      ((error_count++))
    fi
  done < <(find "$config_dir" -type f -name "*.xml" 2>/dev/null)
  
  if [[ "$error_count" -gt 0 ]]; then
    echo "✗ XML validation failed: $error_count file(s) have syntax errors" >&2
    echo "  Fix XML syntax errors before building" >&2
    return 1
  fi
  
  echo "✓ All XML configurations are valid"
  return 0
}

ensure_root "$@"
if ! [[ "$THINCLIENT_LB_BUILD_ATTEMPTS" =~ ^[1-9][0-9]*$ ]]; then
  echo "BEAGLE_THINCLIENT_LB_BUILD_ATTEMPTS must be a positive integer." >&2
  exit 2
fi
ensure_free_space_with_cleanup \
  "thin client live-build workspace" \
  "$BUILD_DIR" \
  "$((THINCLIENT_MIN_BUILD_FREE_GIB * 1024 * 1024))" \
  "$ROOT_DIR" \
  "$BUILD_DIR" \
  "$DIST_DIR"
ensure_free_space_with_cleanup \
  "thin client installer artifacts" \
  "$DIST_DIR" \
  "$((THINCLIENT_MIN_DIST_FREE_GIB * 1024 * 1024))" \
  "$ROOT_DIR" \
  "$BUILD_DIR" \
  "$DIST_DIR"
apt_update_with_beagle_fallback
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  live-build \
  debootstrap \
  squashfs-tools \
  qemu-user \
  xorriso \
  grub2-common \
  grub-pc-bin \
  grub-efi-amd64-bin \
  dosfstools \
  mtools \
  rsync \
  curl \
  ca-certificates \
  build-essential \
  cmake \
  pkg-config \
  libudev-dev \
  libegl1 \
  libopengl0 \
  libharfbuzz0b \
  patchelf

prepare_rootfs_stage() {
  local script_path unit_path

  rm -rf "$ROOTFS_STAGE_DIR"
  install -d -m 0755 "$ROOTFS_STAGE_DIR"

  rsync -a --delete \
    --exclude proc/ \
    --exclude sys/ \
    --exclude dev/ \
    --exclude run/ \
    --exclude tmp/ \
    --exclude boot/ \
    "$BUILD_DIR/chroot/" "$ROOTFS_STAGE_DIR/"

  # live-build can fail before chroot includes are copied into the rootfs.
  # Normalize ownership here so the staged filesystem matches a real image.
  rsync -a --chown=root:root "$BUILD_DIR/config/includes.chroot/" "$ROOTFS_STAGE_DIR/"
  install -d -m 0755 "$ROOTFS_STAGE_DIR/etc/systemd/system/multi-user.target.wants"
  for unit_path in beagle-adb-local.service beagle-android-usb-exporter.service beagle-android-usb-monitor.service beagle-usbip-mux.service; do
    ln -sfn "/etc/systemd/system/$unit_path" "$ROOTFS_STAGE_DIR/etc/systemd/system/multi-user.target.wants/$unit_path"
  done
  install -d -m 0755 \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/runtime" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/installer" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/usb" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/templates"

  # Keep thin-client assets in sync with the repo even when the cached chroot is stale.
  rsync -a --delete --chown=root:root \
    "$ROOT_DIR/thin-client-assistant/runtime/" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/runtime/"
  rsync -a --delete --chown=root:root \
    "$ROOT_DIR/thin-client-assistant/installer/" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/installer/"
  rsync -a --delete --chown=root:root \
    "$ROOT_DIR/thin-client-assistant/usb/" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/usb/"
  rsync -a --delete --chown=root:root \
    "$ROOT_DIR/thin-client-assistant/templates/" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/pve-thin-client/templates/"
  # The NetBridge control agent and the native launcher's request protocol ship together.
  install -D -m 0755 \
    "$LB_TEMPLATE_DIR/config/includes.chroot/usr/local/bin/beagle-netbridge-agent" \
    "$ROOTFS_STAGE_DIR/usr/local/bin/beagle-netbridge-agent"
  install -D -m 0755 \
    "$ROOT_DIR/scripts/lib/trace-guard.sh" \
    "$ROOTFS_STAGE_DIR/usr/local/lib/scripts/lib/trace-guard.sh"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/beagle-thin-client-prepare.service" \
    "$ROOTFS_STAGE_DIR/etc/systemd/system/beagle-thin-client-prepare.service"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/pve-thin-client-prepare.service" \
    "$ROOTFS_STAGE_DIR/etc/systemd/system/pve-thin-client-prepare.service"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/pve-thin-client-network-menu.service" \
    "$ROOTFS_STAGE_DIR/etc/systemd/system/pve-thin-client-network-menu.service"
  install -D -m 0644 \
    "$ROOT_DIR/thin-client-assistant/systemd/beagle-wg-runtime-guard.service" \
    "$ROOTFS_STAGE_DIR/etc/systemd/system/beagle-wg-runtime-guard.service"
  install -d -m 0755 "$ROOTFS_STAGE_DIR/etc/beagle-os"
  cat >"$ROOTFS_STAGE_DIR/etc/beagle-os/build-info" <<EOF
PROJECT=beagle-os
PROJECT_VERSION=$PROJECT_VERSION
BUILD_FLAVOR=thin-client-live
BUILD_ARCH=$THINCLIENT_ARCH
BUILD_CREATED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
EOF
  for script_path in \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-endpoint-report" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-endpoint-dispatch" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-healthcheck" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-support-bundle" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-identity-apply" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-egress-apply" \
    "$ROOT_DIR/beagle-os/overlay/usr/local/sbin/beagle-update-client"
  do
    install -D -m 0755 "$script_path" "$ROOTFS_STAGE_DIR/usr/local/sbin/$(basename "$script_path")"
  done
  for unit_path in \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-endpoint-report.service" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-endpoint-report.timer" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-endpoint-dispatch.service" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-endpoint-dispatch.timer" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-healthcheck.service" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-healthcheck.timer" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-update-scan.service" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-update-scan.timer" \
    "$ROOT_DIR/beagle-os/overlay/etc/systemd/system/beagle-update-confirm.service"
  do
    install -D -m 0644 "$unit_path" "$ROOTFS_STAGE_DIR/etc/systemd/system/$(basename "$unit_path")"
  done

  install -d -m 1777 "$ROOTFS_STAGE_DIR/tmp"
  install -d -m 0755 \
    "$ROOTFS_STAGE_DIR/proc" \
    "$ROOTFS_STAGE_DIR/sys" \
    "$ROOTFS_STAGE_DIR/dev" \
    "$ROOTFS_STAGE_DIR/run"

  chroot "$ROOTFS_STAGE_DIR" /bin/sh -lc "
    id '$THINCLIENT_USER' >/dev/null 2>&1 || \
      useradd -m -s /usr/local/bin/pve-thin-client-login-shell -G audio,video,input,render,plugdev,users,netdev '$THINCLIENT_USER'
    usermod -s /usr/local/bin/pve-thin-client-login-shell '$THINCLIENT_USER'
    printf '%s:%s\n' '$THINCLIENT_USER' 'thinclient' | chpasswd >/dev/null 2>&1 || true
    usermod -U '$THINCLIENT_USER' >/dev/null 2>&1 || passwd -u '$THINCLIENT_USER' >/dev/null 2>&1 || true
    printf 'root:%s\n' 'THINCLIENT' | chpasswd >/dev/null 2>&1 || true
    usermod -U root >/dev/null 2>&1 || passwd -u root >/dev/null 2>&1 || true
    install -d -m 0755 -o '$THINCLIENT_USER' -g '$THINCLIENT_USER' '/home/$THINCLIENT_USER'
  "

  # A partial live-build may leave an older chroot for the fallback image.
  if ! chroot "$ROOTFS_STAGE_DIR" /usr/bin/adb version >/dev/null 2>&1; then
    chroot "$ROOTFS_STAGE_DIR" apt-get -o Acquire::Retries=3 update
    DEBIAN_FRONTEND=noninteractive chroot "$ROOTFS_STAGE_DIR" apt-get -o Acquire::Retries=3 install -y adb
    chroot "$ROOTFS_STAGE_DIR" /usr/bin/adb version >/dev/null
  fi

  # Exercise the native library constructors with the target image libraries
  # and an amd64 CPU without AVX before publishing the installer.
  qemu-x86_64 -cpu qemu64 -L "$ROOTFS_STAGE_DIR" \
    "$ROOTFS_STAGE_DIR/usr/local/bin/beagle-usbip-extender" --version

  chroot "$ROOTFS_STAGE_DIR" /bin/sh -lc "
    command -v grub-install >/dev/null 2>&1
    command -v mkfs.vfat >/dev/null 2>&1
    command -v parted >/dev/null 2>&1
  "

  if [[ -e "$ROOTFS_STAGE_DIR/etc/sudoers.d" ]]; then
    chown root:root "$ROOTFS_STAGE_DIR/etc/sudoers.d"
    chmod 0755 "$ROOTFS_STAGE_DIR/etc/sudoers.d"
  fi
  if [[ -e "$ROOTFS_STAGE_DIR/etc/sudoers.d/pve-thin-client" ]]; then
    chown root:root "$ROOTFS_STAGE_DIR/etc/sudoers.d/pve-thin-client"
    chmod 0440 "$ROOTFS_STAGE_DIR/etc/sudoers.d/pve-thin-client"
  fi

  enable_rootfs_units \
    beagle-endpoint-report.timer \
    beagle-endpoint-dispatch.timer \
    beagle-healthcheck.timer \
    beagle-update-scan.timer \
    beagle-update-confirm.service \
    beagle-runtime-heartbeat.timer \
    beagle-usb-tunnel.service \
    beagle-wg-runtime-guard.service \
    pve-thin-client-network-menu.service \
    pve-thin-client-runtime.service \
    beagle-thin-client-prepare.service \
    pve-thin-client-installer-menu.service \
    pve-thin-client-installer-menu-serial.service \
    systemd-networkd.service \
    systemd-networkd-wait-online.service \
    ssh.service \
    getty@tty1.service

  ensure_rootfs_wants_link beagle-netbridge-agent.service multi-user.target
  ensure_rootfs_wants_link beagle-thin-client-prepare.service multi-user.target
  ensure_rootfs_wants_link pve-thin-client-runtime.service multi-user.target
  ensure_rootfs_wants_link pve-thin-client-installer-menu.service multi-user.target
  ensure_rootfs_wants_link pve-thin-client-installer-menu-serial.service multi-user.target

  # live-build can leave chroot diversions installed, including hostname and
  # start-stop-daemon. Restore them after all chroot package operations.
  python3 "$ROOT_DIR/scripts/lib/finalize_thinclient_rootfs.py" "$ROOTFS_STAGE_DIR" || return 1
}

enable_rootfs_units() {
  local unit unit_path had_units=0
  local -a units_to_enable=()

  for unit in "$@"; do
    unit_path="$ROOTFS_STAGE_DIR/etc/systemd/system/$unit"
    if [[ -e "$unit_path" || -e "$ROOTFS_STAGE_DIR/usr/lib/systemd/system/$unit" || -e "$ROOTFS_STAGE_DIR/lib/systemd/system/$unit" ]]; then
      units_to_enable+=("$unit")
      had_units=1
    fi
  done

  if [[ "$had_units" -eq 1 ]]; then
    systemctl --root="$ROOTFS_STAGE_DIR" enable "${units_to_enable[@]}" >/dev/null
  fi
}

ensure_rootfs_wants_link() {
  local unit="$1"
  local target="$2"
  local unit_path=""

  if [[ -e "$ROOTFS_STAGE_DIR/etc/systemd/system/$unit" ]]; then
    unit_path="/etc/systemd/system/$unit"
  elif [[ -e "$ROOTFS_STAGE_DIR/usr/lib/systemd/system/$unit" ]]; then
    unit_path="/usr/lib/systemd/system/$unit"
  elif [[ -e "$ROOTFS_STAGE_DIR/lib/systemd/system/$unit" ]]; then
    unit_path="/lib/systemd/system/$unit"
  else
    return 0
  fi

  install -d -m 0755 "$ROOTFS_STAGE_DIR/etc/systemd/system/${target}.wants"
  ln -sfn "$unit_path" "$ROOTFS_STAGE_DIR/etc/systemd/system/${target}.wants/$unit"
}

build_live_assets_from_stage() {
  local kernel_image initrd_image
  local -a kernel_images

  mapfile -t kernel_images < <(find "$BUILD_DIR/chroot/boot" -maxdepth 1 -type f -name 'vmlinuz-*' | sort -Vr)
  if [[ "${#kernel_images[@]}" -eq 0 ]]; then
    echo "Thin client build did not produce a kernel." >&2
    return 1
  fi
  kernel_image="${kernel_images[0]}"
  initrd_image="$BUILD_DIR/chroot/boot/initrd.img-${kernel_image##*/vmlinuz-}"
  if [[ ! -s "$kernel_image" || ! -s "$initrd_image" || ! -f "$initrd_image" || -L "$initrd_image" ]]; then
    echo "Thin client kernel has no matching bootable initrd: ${kernel_image##*/}" >&2
    return 1
  fi

  prepare_rootfs_stage

  if [[ ! -x "$ROOTFS_STAGE_DIR/usr/local/bin/beagle-stream-client" ||
        ( ! -x "$ROOTFS_STAGE_DIR/opt/beagle-stream-client/usr/bin/beagle-stream-client" &&
          ! -x "$ROOTFS_STAGE_DIR/opt/beagle-stream-client/usr/bin/beagle-stream" ) ]]; then
    echo "Final thin-client rootfs is missing the native streaming client or its launcher." >&2
    return 1
  fi

  mksquashfs "$ROOTFS_STAGE_DIR" "$DIST_DIR/live/filesystem.squashfs.new" -comp xz -noappend >/dev/null
  cmp "$BUILD_DIR/config/includes.chroot/opt/beagle-stream-client/appimage.sha256" \
    <(unsquashfs -cat "$DIST_DIR/live/filesystem.squashfs.new" opt/beagle-stream-client/appimage.sha256)
  install -m 0644 "$kernel_image" "$DIST_DIR/live/vmlinuz"
  install -m 0644 "$initrd_image" "$DIST_DIR/live/initrd.img"
  mv "$DIST_DIR/live/filesystem.squashfs.new" "$DIST_DIR/live/filesystem.squashfs"

  (
    cd "$DIST_DIR/live"
    sha256sum vmlinuz initrd.img filesystem.squashfs > SHA256SUMS
  )
}

stage_beagle_stream_client_assets() (
  local work_dir target_dir beagle_stream_client_wrapper_path beagle_wrapper_path appimage_url

  work_dir="$(mktemp -d)"
  target_dir="$BUILD_DIR/config/includes.chroot/opt/beagle-stream-client"
  beagle_stream_client_wrapper_path="$BUILD_DIR/config/includes.chroot/usr/local/bin/beagle-stream-client"
  beagle_wrapper_path="$BUILD_DIR/config/includes.chroot/usr/local/bin/beagle-stream"

  trap 'rm -rf -- "$work_dir"' EXIT

  validate_beagle_stream_client_bundle() {
    local appdir="$1"
    local binary=""
    local ldd_output=""

    if [[ -x "$appdir/usr/bin/beagle-stream-client" ]]; then
      binary="$appdir/usr/bin/beagle-stream-client"
    elif [[ -x "$appdir/usr/bin/beagle-stream" ]]; then
      binary="$appdir/usr/bin/beagle-stream"
    else
      echo "BeagleStream AppImage does not contain beagle-stream or beagle-stream-client" >&2
      return 1
    fi

    ldd_output="$(LD_LIBRARY_PATH="$appdir/usr/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}" ldd "$binary" 2>&1 || true)"
    if printf '%s\n' "$ldd_output" | grep -E 'not found|version `[^'"'"']+'"'"' not found' >/dev/null; then
      printf '%s\n' "$ldd_output" >&2
      echo "BeagleStream AppImage has unresolved runtime library dependencies" >&2
      return 1
    fi
  }

  appimage_url="$BEAGLE_STREAM_CLIENT_URL"
  if [[ -n "$BEAGLE_STREAM_CLIENT_URL" ]]; then
    appimage_url="$BEAGLE_STREAM_CLIENT_URL"
  fi

  curl -fL \
    --retry 8 \
    --retry-delay 3 \
    --retry-connrefused \
    --retry-all-errors \
    --continue-at - \
    --speed-limit 5000 \
    --speed-time 30 \
    -o "$work_dir/BeagleStream.AppImage" \
    "$appimage_url"
  if [[ -z "$BEAGLE_STREAM_CLIENT_SHA256" ]]; then
    BEAGLE_STREAM_CLIENT_SHA256="$(resolve_release_sha256 "$BEAGLE_STREAM_CLIENT_SHA256SUMS_URL" "$appimage_url" "$work_dir/SHA256SUMS")"
  fi
  verify_sha256 "$work_dir/BeagleStream.AppImage" "$BEAGLE_STREAM_CLIENT_SHA256" "thin-client beagle-stream-client AppImage"

  chmod +x "$work_dir/BeagleStream.AppImage"
  (
    cd "$work_dir"
    ./BeagleStream.AppImage --appimage-extract >/dev/null
  )

  rm -rf "$target_dir"
  install -d -m 0755 "$target_dir" "$(dirname "$beagle_stream_client_wrapper_path")"
  cp -a "$work_dir/squashfs-root/." "$target_dir/"
  printf '%s\n' "$BEAGLE_STREAM_CLIENT_SHA256" > "$target_dir/appimage.sha256"
  validate_beagle_stream_client_bundle "$target_dir"
  for binary in "$target_dir/usr/bin/beagle-stream-client" "$target_dir/usr/bin/beagle-stream"; do
    [[ -x "$binary" ]] || continue
    patchelf --set-rpath '\$ORIGIN/../lib:/opt/beagle-stream-client/usr/lib' "$binary"
  done
  find "$target_dir" -type d -exec chmod 0755 {} +
  find "$target_dir" -type f -perm /111 -exec chmod 0755 {} +
  find "$target_dir" -type f ! -perm /111 -exec chmod 0644 {} +

  cat > "$beagle_stream_client_wrapper_path" <<'EOF'
#!/bin/sh
set -eu

APPDIR="/opt/beagle-stream-client"
export APPDIR
export QT_PLUGIN_PATH="${APPDIR}/usr/plugins"
export QML2_IMPORT_PATH="${APPDIR}/usr/qml"
export QT_XKB_CONFIG_ROOT="/usr/share/X11/xkb"
export LD_LIBRARY_PATH="${APPDIR}/usr/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

if [ -x "${APPDIR}/usr/bin/beagle-stream-client" ]; then
  exec "${APPDIR}/usr/bin/beagle-stream-client" "$@"
fi

exec "${APPDIR}/usr/bin/beagle-stream" "$@"
EOF
  chmod 0755 "$beagle_stream_client_wrapper_path"

  if [[ -x "$target_dir/usr/bin/beagle-stream" ]]; then
    cat > "$beagle_wrapper_path" <<'EOF'
#!/bin/sh
set -eu

APPDIR="/opt/beagle-stream-client"
export APPDIR
export QT_PLUGIN_PATH="${APPDIR}/usr/plugins"
export QML2_IMPORT_PATH="${APPDIR}/usr/qml"
export QT_XKB_CONFIG_ROOT="/usr/share/X11/xkb"
export LD_LIBRARY_PATH="${APPDIR}/usr/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

exec "${APPDIR}/usr/bin/beagle-stream" "$@"
EOF
    chmod 0755 "$beagle_wrapper_path"
  else
    rm -f "$beagle_wrapper_path"
  fi
)

cleanup_stale_build_mounts() {
  beagle_unmount_recursive_path "$BUILD_DIR/chroot"
}

cleanup_stale_build_mounts
rm -rf "$BUILD_DIR"
install -d -m 0755 "$BUILD_DIR" "$DIST_DIR/live"
rsync -a --delete "$LB_TEMPLATE_DIR/" "$BUILD_DIR/"

[[ "$THINCLIENT_ARCH" == amd64 && "$(uname -m)" == x86_64 ]] || {
  echo 'Android USB/IP backend requires an x86_64 builder and amd64 image' >&2
  exit 1
}
ANDROID_USB_EXTENDER="$(bash "$ROOT_DIR/scripts/ensure-beagle-usbip-extender.sh")"
stage_live_runtime() {
  bash "$ROOT_DIR/scripts/lib/stage-android-usb.sh" "$BUILD_DIR/config/includes.chroot" "$ANDROID_USB_EXTENDER"

  install -d -m 0755 "$BUILD_DIR/config/includes.chroot/usr/local/lib"
  rsync -a --delete \
    --exclude '__pycache__/' \
    --exclude '*.pyc' \
    "$ROOT_DIR/thin-client-assistant/" \
    "$BUILD_DIR/config/includes.chroot/usr/local/lib/pve-thin-client/"
  stage_beagle_stream_client_assets
  chmod 0755 "$BUILD_DIR"
}
stage_live_runtime

# Beagle assembles its own SquashFS and ISO after staging. Running lb binary
# would assemble another image and some builders reject its unused installer.
# Some older live-build helpers link chroot/sbin/start-stop-daemon to
# /bin/true and then write through that absolute link from outside the
# chroot. Give only those builders a private copy of the host executable.
run_thinclient_live_build() {
  local helper
  for helper in /usr/lib/live/build/{lb_chroot_dpkg,chroot_dpkg}; do
    [[ -f "$helper" ]] || continue
    if grep -Eq '>[[:space:]]*chroot/(usr/)?sbin/start-stop-daemon' "$helper"; then
      unshare --mount --propagation private -- bash -euc '
        copy=$(mktemp)
        trap "rm -f -- \"\$copy\"" EXIT
        install -m 0755 /bin/true "$copy"
        mount --bind "$copy" /bin/true
        rm -f -- "$copy"
        lb bootstrap
        exec lb chroot
      '
      return $?
    fi
  done
  lb bootstrap && lb chroot
}

# Validate XML configurations before building
validate_thinclient_xml_configs "$BUILD_DIR/config/includes.chroot" || exit 1

pushd "$BUILD_DIR" >/dev/null
chmod +x auto/config
BUILD_RC=1
attempt=1
while (( attempt <= THINCLIENT_LB_BUILD_ATTEMPTS )); do
  THINCLIENT_ARCH="$THINCLIENT_ARCH" ./auto/config
  lb clean --purge || true
  set +e
  run_thinclient_live_build
  BUILD_RC=$?
  set -e
  if [[ "$BUILD_RC" -eq 0 ]]; then
    break
  fi
  echo "live-build attempt $attempt/$THINCLIENT_LB_BUILD_ATTEMPTS failed with status $BUILD_RC" >&2
  if (( attempt < THINCLIENT_LB_BUILD_ATTEMPTS )); then
    echo "Retrying thin-client live-build after cleanup..." >&2
    cleanup_stale_build_mounts
    # lb clean --purge can remove auto/ in some live-build versions.
    # Re-sync the template so auto/config is present for the next attempt.
    popd >/dev/null
    rsync -a --delete "$LB_TEMPLATE_DIR/" "$BUILD_DIR/"
    stage_live_runtime
    pushd "$BUILD_DIR" >/dev/null
    chmod +x auto/config
  fi
  attempt=$((attempt + 1))
done
if [[ "$BUILD_RC" -ne 0 ]]; then
  echo "live-build failed to prepare the root filesystem. Refusing to package a partial chroot." >&2
  cleanup_stale_build_mounts
  exit "$BUILD_RC"
fi
popd >/dev/null

build_live_assets_from_stage
if [[ "$THINCLIENT_SKIP_MANUAL_ISO" != "1" ]]; then
  build_manual_iso
else
  echo "Skipping thin-client installer ISO assembly; live assets were refreshed only."
fi

chown -R "$OWNER_UID:$OWNER_GID" "$DIST_DIR"
chmod -R u+rwX,go+rX "$DIST_DIR"
find "$DIST_DIR" -type f -name '*.sh' -exec chmod 0755 {} +

echo "Built Beagle OS installer assets in $DIST_DIR"
