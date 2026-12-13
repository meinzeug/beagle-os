#!/usr/bin/env bash

allocate_bootstrap_dir() {
  local bases=()
  local base=""
  local candidate=""

  [[ -n "${PVE_DCV_BOOTSTRAP_BASE:-}" ]] && bases+=("${PVE_DCV_BOOTSTRAP_BASE}")
  [[ -n "${TMPDIR:-}" ]] && bases+=("${TMPDIR}")
  bases+=("/var/tmp" "/tmp")

  for base in "${bases[@]}"; do
    [[ -d "$base" && -w "$base" ]] || continue
    candidate="$(mktemp -d "$base/pve-dcv-usb.XXXXXX" 2>/dev/null || true)"
    if [[ -n "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done

  mktemp -d -t pve-dcv-usb.XXXXXX
}

bootstrap_repo_root() {
  local tarball extracted payload_name bootstrap_url cache_dir
  if [[ -d "$REPO_ROOT/thin-client-assistant" && -x "$REPO_ROOT/scripts/build-thin-client-installer.sh" ]]; then
    return 0
  fi

  require_tool curl
  require_tool tar

  BOOTSTRAP_DIR="$(allocate_bootstrap_dir)"
  touch "$BOOTSTRAP_DIR/.beagle-usb-work"
  extracted="$BOOTSTRAP_DIR/extracted"
  mkdir -p "$extracted"
  chmod 0755 "$BOOTSTRAP_DIR" "$extracted"

  bootstrap_url="${RELEASE_BOOTSTRAP_URL:-${RELEASE_PAYLOAD_URL:-}}"
  [[ -n "$bootstrap_url" ]] || {
    echo "Standalone mode requires RELEASE_BOOTSTRAP_URL to point at a hosted thin-client USB bootstrap tarball." >&2
    echo "Use the host-provided installer from https://<beagle-host>/beagle-downloads/ or export RELEASE_BOOTSTRAP_URL manually." >&2
    exit 1
  }

  payload_name="$(basename "${bootstrap_url%%\?*}")"
  tarball="$BOOTSTRAP_DIR/$payload_name"
  cache_dir="$BOOTSTRAP_CACHE_DIR"
  if [[ "$payload_name" == *-latest.tar.gz && "${BOOTSTRAP_ALLOW_LATEST_CACHE:-0}" != "1" ]]; then
    cache_dir=""
  fi
  echo "Downloading thin-client bootstrap bundle from $bootstrap_url ..." >&2
  usb_fetch_from_writer "$bootstrap_url" "$tarball" "$cache_dir" || return 1
  tar -xzf "$tarball" -C "$extracted"
  REPO_ROOT="$extracted"
  DIST_DIR="$REPO_ROOT/dist/pve-thin-client-installer"
  ASSET_DIR="$DIST_DIR/live"
  BOOTSTRAPPED_STANDALONE="1"
  PROJECT_VERSION="$(project_version_from_root)"
  GRUB_BACKGROUND_SRC="$REPO_ROOT/thin-client-assistant/usb/assets/grub-background.jpg"
}

payload_has_live_assets() {
  [[ -f "$ASSET_DIR/filesystem.squashfs" && -f "$ASSET_DIR/vmlinuz" && -f "$ASSET_DIR/initrd.img" && -f "$ASSET_DIR/SHA256SUMS" ]]
}

usb_fetch_from_writer() {
  if ! declare -F beagle_usb_fetch >/dev/null; then
    # The standalone writer can predate the downloaded helpers.
    # shellcheck disable=SC1091
    source "$(dirname "${BASH_SOURCE[0]}")/pve-thin-client-usb-installer.sh" --beagle-download-library || return 1
  fi
  beagle_usb_fetch "$@"
}

download_installer_iso() {
  local iso_url="${RELEASE_ISO_URL:-}" iso_name iso_path
  [[ -n "$iso_url" ]] || return 1
  require_tool curl
  require_tool xorriso
  [[ -n "$BOOTSTRAP_DIR" && -d "$BOOTSTRAP_DIR" ]] || BOOTSTRAP_DIR="$(allocate_bootstrap_dir)"
  iso_name="$(basename "${iso_url%%\?*}")"
  iso_path="$BOOTSTRAP_DIR/$iso_name"
  echo "Downloading Beagle installer ISO from $iso_url ..." >&2
  usb_fetch_from_writer "$iso_url" "$iso_path" "${BOOTSTRAP_CACHE_DIR:+$BOOTSTRAP_CACHE_DIR/iso}" || return 1
  printf '%s\n' "$iso_path"
}

populate_live_assets_from_iso() (
  local iso_path staging asset
  [[ -n "${RELEASE_ISO_URL:-}" ]] || return 1
  iso_path="$(download_installer_iso)" || return 1
  install -d -m 0755 "$ASSET_DIR" || return 1
  staging="$(mktemp -d -- "$ASSET_DIR/.beagle-live.XXXXXXXX")" || return 1
  trap 'rm -rf -- "$staging"' EXIT
  if ! xorriso -osirrox on -indev "$iso_path" \
      -extract /live/vmlinuz "$staging/vmlinuz" \
      -extract /live/initrd.img "$staging/initrd.img" \
      -extract /live/filesystem.squashfs "$staging/filesystem.squashfs" \
      -extract /live/SHA256SUMS "$staging/SHA256SUMS" >/dev/null 2>&1; then
    echo "Failed to extract all live files from the installer ISO." >&2
    return 1
  fi
  ASSET_DIR="$staging" validate_live_assets || return 1
  for asset in vmlinuz initrd.img filesystem.squashfs SHA256SUMS; do
    mv -fT -- "$staging/$asset" "$ASSET_DIR/$asset" || return 1
  done
)

ensure_live_assets() {
  if payload_has_live_assets; then
    return 0
  fi

  if [[ -n "${RELEASE_ISO_URL:-}" ]]; then
    populate_live_assets_from_iso || return 1
    return 0
  fi

  if [[ "$BOOTSTRAPPED_STANDALONE" == "1" ]]; then
    echo "Hosted payload bundle is incomplete: missing live installer assets under $ASSET_DIR" >&2
    echo "Refresh host artifacts on the Beagle server and download a fresh installer." >&2
    exit 1
  fi

  "$REPO_ROOT/scripts/build-thin-client-installer.sh"
}

validate_live_assets() {
  if [[ ! -f "$ASSET_DIR/SHA256SUMS" || -L "$ASSET_DIR/SHA256SUMS" ]]; then
    echo "Missing live asset checksum file: $ASSET_DIR/SHA256SUMS" >&2
    exit 1
  fi

  (
    cd "$ASSET_DIR" || exit 1
    for asset in vmlinuz initrd.img filesystem.squashfs; do
      [[ -s "$asset" && -f "$asset" && ! -L "$asset" ]] || { echo "Invalid live asset: $asset" >&2; exit 1; }
      awk -v file="$asset" '$2 == file { n++ } END { exit !(NR == 3 && n == 1) }' SHA256SUMS || {
        echo "Missing or duplicate checksum for $asset" >&2
        exit 1
      }
    done
    sha256sum --strict -c SHA256SUMS
  )
}
