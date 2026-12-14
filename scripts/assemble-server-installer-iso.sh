#!/usr/bin/env bash
# Package the Debian live filesystem with the Beagle server menu for BIOS and UEFI.
set -euo pipefail

[[ $# -eq 2 ]] || { echo "Usage: $0 LIVE-BUILD.iso DESTINATION.iso" >&2; exit 64; }
input=$(realpath -e -- "$1")
output=$(realpath -m -- "$2")
root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
menu_dir="$root_dir/server-installer/live-build/config/includes.binary/boot/grub"
mkdir -p "$(dirname "$output")"
stage=$(mktemp -d -- "$(dirname "$output")/.server-iso.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT

for platform in i386-pc x86_64-efi; do
  [[ -f "/usr/lib/grub/$platform/modinfo.sh" ]] || { echo "Missing GRUB platform $platform" >&2; exit 1; }
done
tree="$stage/tree"
mkdir -p "$tree/boot/grub"
xorriso -abort_on FAILURE -osirrox on -indev "$input" \
  -extract /live "$tree/live" -extract /.disk "$tree/.disk"
chmod u+w "$tree/live"
shopt -s nullglob
kernels=("$tree"/live/vmlinuz-*)
[[ ${#kernels[@]} -eq 1 ]] || { echo "Expected one versioned live kernel, found ${#kernels[@]}" >&2; exit 1; }
kernel=${kernels[0]##*/}
initrd="initrd.img-${kernel#vmlinuz-}"
for file in "$kernel" "$initrd" filesystem.squashfs; do
  [[ -s "$tree/live/$file" ]] || { echo "Missing live asset $file" >&2; exit 1; }
done
# Target fetches GP104 itself; never redistribute its files or .deb in the ISO.
unsquashfs -ls "$tree/live/filesystem.squashfs" >"$stage/live-file-list"
if grep -Eq '/nvidia/gp104(/|$)|/firmware-nvidia-graphics(_[^/]*[.]deb|/|$)' "$stage/live-file-list"; then
  echo "The live filesystem must not redistribute NVIDIA GP104 firmware or its Debian package." >&2
  exit 1
fi
# Regular file aliases also work for firmware/ISO readers without Rock Ridge.
ln -fT "$tree/live/$kernel" "$tree/live/vmlinuz"
ln -fT "$tree/live/$initrd" "$tree/live/initrd"
install -m 0644 "$menu_dir/grub.cfg" "$menu_dir/menu.lst" "$tree/boot/grub/"
(cd "$tree" && find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
grub-mkrescue -o "$stage/installer.iso" "$tree" -- -volid BEAGLE_SERVER
"$root_dir/scripts/check-server-iso-boot.sh" "$stage/installer.iso"
chmod 0644 "$stage/installer.iso"
mv -fT -- "$stage/installer.iso" "$output"
