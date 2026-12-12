#!/usr/bin/env bash
set -euo pipefail

[[ $# -eq 1 ]] || { echo "Usage: $0 SERVER-INSTALLER.iso" >&2; exit 64; }
report=$(LC_ALL=C xorriso -abort_on FAILURE -indev "$1" -report_el_torito plain -report_system_area plain)
for platform in BIOS UEFI; do
  if ! grep -Eq "^El Torito boot img *: +[0-9]+ +$platform +y " <<< "$report"; then
    echo "Missing bootable $platform El Torito entry in $1" >&2
    exit 1
  fi
done
if ! grep -Eq '^System area summary *:.*grub2-mbr' <<< "$report"; then
  echo "Missing GRUB hybrid disk boot record in $1" >&2
  exit 1
fi
echo "Server ISO boot records present (BIOS, UEFI, hybrid disk)."
