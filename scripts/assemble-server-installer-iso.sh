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
# Require the unmodified Debian firmware and its redistribution notice in the live SquashFS.
for path in usr/lib/firmware/nvidia/gp104/{acr/ucode_load.bin,gr/fecs_bl.bin,sec2/sig-1.bin,sec2/sig.bin,nvdec/scrubber.bin} \
  usr/share/doc/firmware-nvidia-graphics/copyright; do
  if ! bytes=$(unsquashfs -cat "$tree/live/filesystem.squashfs" "$path" | wc -c) || (( bytes == 0 )); then
    echo "Missing or empty live GPU firmware asset: $path" >&2
    exit 1
  fi
done
# Regular file aliases also work for firmware/ISO readers without Rock Ridge.
ln -fT "$tree/live/$kernel" "$tree/live/vmlinuz"
ln -fT "$tree/live/$initrd" "$tree/live/initrd"
install -m 0644 "$menu_dir/grub.cfg" "$menu_dir/menu.lst" "$tree/boot/grub/"
(cd "$tree" && find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
grub-mkrescue -o "$stage/installer.iso" "$tree" -- -volid BEAGLE_SERVER
"$root_dir/scripts/check-server-iso-boot.sh" "$stage/installer.iso"
chmod 0644 "$stage/installer.iso"
mv -fT -- "$stage/installer.iso" "$output"
