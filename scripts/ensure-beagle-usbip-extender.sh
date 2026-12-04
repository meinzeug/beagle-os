#!/usr/bin/env bash
# Build/cache the pinned server for inclusion in an x86_64 thin-client image.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cache="${BEAGLE_EXTENDER_CACHE_DIR:-$root/.build/beagle-usbip-extender}"
mkdir -p "$cache"
exec 9>"$cache/build.lock"
flock -x 9
digest="$(sha256sum "$root/scripts/build-beagle-usbip-extender.sh" "$root/third_party/usbip-extender/0001-preserve-active-configuration.patch" | sha256sum | cut -d' ' -f1)"
if [[ -x "$cache/extender" && -r "$cache/manifest" ]] && \
   [[ "$(cat "$cache/manifest")" == "$digest $(sha256sum "$cache/extender" | cut -d' ' -f1)" ]]; then
  printf '%s\n' "$cache/extender"
  exit 0
fi
export BEAGLE_EXTENDER_BOOTSTRAP_RUST=1 CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-3}"
export CARGO_TARGET_DIR="$cache/target"
"$root/scripts/build-beagle-usbip-extender.sh" "$cache/extender.new" >&2
mv -f "$cache/extender.new" "$cache/extender"
printf '%s %s\n' "$digest" "$(sha256sum "$cache/extender" | cut -d' ' -f1)" >"$cache/manifest.new"
mv -f "$cache/manifest.new" "$cache/manifest"
printf '%s\n' "$cache/extender"
