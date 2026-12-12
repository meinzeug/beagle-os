#!/usr/bin/env bash
# Run only in a disposable Linux VM. No argument can designate an existing disk.
# Use a dashboard writer generated for a disposable VM and a synthetic identity.
set -euo pipefail
export LC_ALL=C
umask 077

usage() {
  echo "Usage: $0 live|installer /path/to/VM-writer.sh SHA256-of-live-manifest" >&2
  exit 2
}
fail() { printf 'USB acceptance stopped. %s\n' "$*" >&2; exit 1; }
[[ $# == 3 ]] || usage
case "$1" in
  live) label=BEAGLELIVE; payload=live ;;
  installer) label=BEAGLEOS; payload=pve-thin-client/live ;;
  *) usage ;;
esac
writer=$(realpath -e -- "$2")
expected=$3
[[ -f "$writer" && -x "$writer" && "$expected" =~ ^[0-9a-f]{64}$ ]] || usage
if [[ $EUID != 0 ]] || ! systemd-detect-virt --quiet --vm; then fail "An isolated VM and root are required."; fi

# Do not operate any gadget that belongs to another test or a hardware UDC.
exec 9>/run/beagle-usb-acceptance.lock
flock -n 9 || fail "A writer test already holds the lock."
[[ ! -e /sys/module/g_mass_storage ]] || fail "A mass storage gadget is already loaded."
modprobe dummy_hcd
modprobe usb_storage
controllers=(/sys/class/udc/*)
[[ ${#controllers[@]} == 1 && ${controllers[0]} == /sys/class/udc/dummy_udc.0 ]] ||
  fail "Expected a single dummy USB device controller."

work=$(mktemp -d /var/tmp/beagle-usb.XXXXXXXX)
echo "Private test directory $work"
image=$work/stick.raw
mount_dir=$work/check
mkdir "$mount_dir" "$work/tmp"
truncate -s 8G "$image"
lun=/sys/devices/platform/dummy_udc.0/gadget.0/lun0/file
serial="BEAGLE$(tr -d '-' </proc/sys/kernel/random/uuid |cut -c1-14)"
attached=0
mounted=0

owned() {
  [[ -f "$image" && ! -L "$image" && "$(stat -c %h "$image")" == 1 &&
     -f "$lun" && "$(cat "$lun")" == "$image" ]]
}

cleanup() {
  if (( mounted )); then umount "$mount_dir" || return 1; fi
  if (( attached )) && owned; then modprobe -r g_mass_storage; fi
}
trap cleanup EXIT
check_disk() {
  owned || fail "The USB backing file changed."
  local devices root_source
  mapfile -t devices < <(lsblk -dn -o PATH,TRAN,SERIAL |awk -v wanted="$serial" '$2=="usb" && $3==wanted {print $1}')
  [[ ${#devices[@]} == 1 && "$disk" == "${devices[0]}" ]] || fail "The virtual disk identity changed."
  [[ "$disk" =~ ^/dev/sd[a-z]+$ && -b "$disk" ]] || fail "No simulated device."
  [[ $(readlink -f "/sys/class/block/${disk##*/}") == /sys/devices/platform/dummy_hcd.0/* ]] ||
    fail "Device is outside the simulator."
  [[ "$(lsblk -dn -o RM,RO "$disk"|xargs)" == '1 0' && "$(blockdev --getsize64 "$disk")" == 8589934592 ]] ||
    fail "Expected a writable 8 GiB removable disk."
  [[ -z "$(lsblk -nr -o MOUNTPOINTS "$disk")" ]] || fail "Refusing a mounted device."
  root_source=$(findmnt -rn -o SOURCE /)
  [[ -b "$root_source" ]] || fail "Cannot identify the root disk."
  [[ "$(lsblk -sn -o PATH "$root_source")" != *"$disk"* ]] || fail "Device belongs to the root filesystem."
}

attach() {
  modprobe g_mass_storage file="$image" removable=1 iSerialNumber="$serial" stall=0
  attached=1
  for _ in {1..80}; do
    udevadm settle
    disk=$(lsblk -dn -o PATH,TRAN,SERIAL |awk -v wanted="$serial" '$2=="usb" && $3==wanted {print $1}')
    [[ -n "$disk" ]] && break
    sleep 0.25
  done
  check_disk
}

detach() {
  check_disk
  blockdev --flushbufs "$disk"
  modprobe -r g_mass_storage
  attached=0
  udevadm settle
  for _ in {1..80}; do
    [[ -b "$disk" ]] || return 0
    sleep 0.25
  done
  fail "USB disk did not detach."
}

attach
[[ -z "$(wipefs -n --noheadings "$disk")" ]] || fail "The new device carries signatures."
lsblk -dn -o PATH,TRAN,SERIAL,SIZE,RO,RM,MODEL "$disk"
check_disk
# Keep the writer log private. It may contain URLs that identify the test profile.
TMPDIR="$work/tmp" "$writer" --device "$disk" --yes --require-checksums >"$work/writer.log" 2>&1 ||
  fail "The VM writer failed. See $work/writer.log"
detach
attach
partition="${disk}1"
[[ "$(blkid -s LABEL -o value "$partition")" == "$label" ]] || fail "Unexpected FAT label."
mount -o ro,nosuid,nodev,noexec "$partition" "$mount_dir"
mounted=1
(
  cd "$mount_dir/$payload"
  printf '%s  SHA256SUMS\n' "$expected" |sha256sum --strict -c -
  sha256sum --strict --check SHA256SUMS
  for file in vmlinuz initrd.img filesystem.squashfs; do
    [[ -s "$file" ]]
    awk -v file="$file" '$2==file {found++} END {exit found!=1}' SHA256SUMS
  done
)
[[ -s "$mount_dir/EFI/BOOT/BOOTX64.EFI" && -s "$mount_dir/boot/grub/grub.cfg" ]]
[[ -s "$mount_dir/$payload/preset.env" ]]
cmp "$mount_dir/pve-thin-client/preset.env" "$mount_dir/$payload/preset.env"
if [[ $1 == live ]]; then [[ -s "$mount_dir/pve-thin-client/state/local-auth.env" ]]; fi
umount "$mount_dir"
mounted=0
detach
printf 'BEAGLE_USB_REREAD_PASS %s %s\n' "$1" "$image"
