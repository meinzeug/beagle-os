#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Standalone package regression fixtures can provide all settings via environment.
if [[ -f "$ROOT_DIR/scripts/public-deployment-environment.sh" ]]; then
  source "$ROOT_DIR/scripts/public-deployment-environment.sh"
fi
VERSION="$(tr -d ' \n\r' < "$ROOT_DIR/VERSION")"
REMOTE_SSH_TARGET="${BEAGLE_PUBLIC_SSH_TARGET:-}"
REMOTE_DIR="${BEAGLE_PUBLIC_UPDATE_DIR:-/srv/beagle-os/web/beagle-updates}"
HOSTED_BASE_URL="${BEAGLE_HOSTED_DOWNLOADS_BASE_URL:-}"
PUBLIC_BASE_URL="${BEAGLE_PUBLIC_UPDATE_BASE_URL:-https://beagle-os.com/beagle-updates}"
SERVER_INSTALLIMAGE_FILENAME="${BEAGLE_SERVER_INSTALLIMAGE_TARBALL_FILENAME:-Debian-1301-trixie-amd64-beagle-server.tar.gz}"

[[ -n "$REMOTE_SSH_TARGET" ]] || {
  echo "Set BEAGLE_PUBLIC_SSH_TARGET to the public artifact host." >&2
  exit 1
}
[[ -n "$HOSTED_BASE_URL" ]] || {
  echo "Set BEAGLE_HOSTED_DOWNLOADS_BASE_URL to the hosted artifact base URL." >&2
  exit 1
}

# Assemble and verify the hosted artifacts locally, then use the same
# restricted SSH receiver as the release workflow.
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
(
set -euo pipefail
remote_dir="$stage"
hosted_base_url="${HOSTED_BASE_URL%/}"
public_base_url="${PUBLIC_BASE_URL%/}"
version="$VERSION"
server_installimage_filename="$SERVER_INSTALLIMAGE_FILENAME"
usb_installer_sh_filename="pve-thin-client-usb-installer-v${version}.sh"
usb_installer_sh_latest_filename="pve-thin-client-usb-installer-latest.sh"
usb_installer_ps1_filename="pve-thin-client-usb-installer-v${version}.ps1"
usb_installer_ps1_latest_filename="pve-thin-client-usb-installer-latest.ps1"
live_usb_sh_filename="pve-thin-client-live-usb-v${version}.sh"
live_usb_sh_latest_filename="pve-thin-client-live-usb-latest.sh"
live_usb_ps1_filename="pve-thin-client-live-usb-v${version}.ps1"
live_usb_ps1_latest_filename="pve-thin-client-live-usb-latest.ps1"
payload_filename="pve-thin-client-usb-payload-v${version}.tar.gz"
payload_latest_filename="pve-thin-client-usb-payload-latest.tar.gz"
bootstrap_filename="pve-thin-client-usb-bootstrap-v${version}.tar.gz"
bootstrap_latest_filename="pve-thin-client-usb-bootstrap-latest.tar.gz"
installer_iso_filename="beagle-os-installer-amd64.iso"
server_installer_iso_filename="beagle-os-server-installer-amd64.iso"
source_tarball_filename="beagle-os-v${version}.tar.gz"
source_tarball_latest_filename="beagle-os-latest.tar.gz"
kiosk_appimage_filename="beagle-kiosk-v${version}-linux-x64.AppImage"
kiosk_manifest_filename="kiosk-release.json"
kiosk_hash_filename="kiosk-release-hash.txt"
required_thin_client_public_artifacts=(
  "$usb_installer_sh_filename"
  "$usb_installer_sh_latest_filename"
  "$usb_installer_ps1_filename"
  "$usb_installer_ps1_latest_filename"
  "$live_usb_sh_filename"
  "$live_usb_sh_latest_filename"
  "$live_usb_ps1_filename"
  "$live_usb_ps1_latest_filename"
  "$payload_filename"
  "$payload_latest_filename"
  "$bootstrap_filename"
  "$bootstrap_latest_filename"
)

cd "$remote_dir"
tmp_dir="$(mktemp -d)"
cleanup() {
  rm -rf "$tmp_dir"
}
trap cleanup EXIT

curl -fsSL "$hosted_base_url/SHA256SUMS" -o "$tmp_dir/SHA256SUMS"
curl -fsSL "$hosted_base_url/$source_tarball_filename" -o "$tmp_dir/$source_tarball_filename"
curl -fsSL "$hosted_base_url/$usb_installer_sh_filename" -o "$tmp_dir/$usb_installer_sh_filename"
curl -fsSL "$hosted_base_url/$usb_installer_ps1_filename" -o "$tmp_dir/$usb_installer_ps1_filename"
curl -fsSL "$hosted_base_url/$live_usb_sh_filename" -o "$tmp_dir/$live_usb_sh_filename"
curl -fsSL "$hosted_base_url/$live_usb_ps1_filename" -o "$tmp_dir/$live_usb_ps1_filename"
curl -fsSL "$hosted_base_url/$payload_filename" -o "$tmp_dir/$payload_filename"
curl -fsSL "$hosted_base_url/$installer_iso_filename" -o "$tmp_dir/$installer_iso_filename"
curl -fsSL "$hosted_base_url/$server_installer_iso_filename" -o "$tmp_dir/$server_installer_iso_filename"
curl -fsSL "$hosted_base_url/$server_installimage_filename" -o "$tmp_dir/$server_installimage_filename"
curl -fsSL "$hosted_base_url/$kiosk_appimage_filename" -o "$tmp_dir/$kiosk_appimage_filename"
curl -fsSL "$hosted_base_url/$kiosk_manifest_filename" -o "$tmp_dir/$kiosk_manifest_filename"
curl -fsSL "$hosted_base_url/$kiosk_hash_filename" -o "$tmp_dir/$kiosk_hash_filename"

expected_source_tarball="$(awk -v name="$source_tarball_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_usb_installer_sh="$(awk -v name="$usb_installer_sh_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_usb_installer_ps1="$(awk -v name="$usb_installer_ps1_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_live_usb_sh="$(awk -v name="$live_usb_sh_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_live_usb_ps1="$(awk -v name="$live_usb_ps1_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_payload="$(awk -v name="$payload_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_iso="$(awk -v name="$installer_iso_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_server_iso="$(awk -v name="$server_installer_iso_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_server_installimage="$(awk -v name="$server_installimage_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
expected_kiosk="$(awk -v name="$kiosk_appimage_filename" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == name { print $1; exit }' "$tmp_dir/SHA256SUMS")"
actual_source_tarball="$(sha256sum "$tmp_dir/$source_tarball_filename" | awk '{print $1}')"
actual_usb_installer_sh="$(sha256sum "$tmp_dir/$usb_installer_sh_filename" | awk '{print $1}')"
actual_usb_installer_ps1="$(sha256sum "$tmp_dir/$usb_installer_ps1_filename" | awk '{print $1}')"
actual_live_usb_sh="$(sha256sum "$tmp_dir/$live_usb_sh_filename" | awk '{print $1}')"
actual_live_usb_ps1="$(sha256sum "$tmp_dir/$live_usb_ps1_filename" | awk '{print $1}')"
actual_payload="$(sha256sum "$tmp_dir/$payload_filename" | awk '{print $1}')"
actual_iso="$(sha256sum "$tmp_dir/$installer_iso_filename" | awk '{print $1}')"
actual_server_iso="$(sha256sum "$tmp_dir/$server_installer_iso_filename" | awk '{print $1}')"
actual_server_installimage="$(sha256sum "$tmp_dir/$server_installimage_filename" | awk '{print $1}')"
actual_kiosk="$(sha256sum "$tmp_dir/$kiosk_appimage_filename" | awk '{print $1}')"

[[ -n "$expected_source_tarball" && "$actual_source_tarball" == "$expected_source_tarball" ]]
[[ -n "$expected_usb_installer_sh" && "$actual_usb_installer_sh" == "$expected_usb_installer_sh" ]]
[[ -n "$expected_usb_installer_ps1" && "$actual_usb_installer_ps1" == "$expected_usb_installer_ps1" ]]
[[ -n "$expected_live_usb_sh" && "$actual_live_usb_sh" == "$expected_live_usb_sh" ]]
[[ -n "$expected_live_usb_ps1" && "$actual_live_usb_ps1" == "$expected_live_usb_ps1" ]]
[[ -n "$expected_payload" && "$actual_payload" == "$expected_payload" ]]
[[ -n "$expected_iso" && "$actual_iso" == "$expected_iso" ]]
[[ -n "$expected_server_iso" && "$actual_server_iso" == "$expected_server_iso" ]]
[[ -n "$expected_server_installimage" && "$actual_server_installimage" == "$expected_server_installimage" ]]
[[ -n "$expected_kiosk" && "$actual_kiosk" == "$expected_kiosk" ]]

install -m 0644 "$tmp_dir/SHA256SUMS" SHA256SUMS
mv -f "$tmp_dir/$source_tarball_filename" "$source_tarball_filename"
ln -f "$source_tarball_filename" "$source_tarball_latest_filename"
mv -f "$tmp_dir/$usb_installer_sh_filename" "$usb_installer_sh_filename"
ln -f "$usb_installer_sh_filename" "$usb_installer_sh_latest_filename"
mv -f "$tmp_dir/$usb_installer_ps1_filename" "$usb_installer_ps1_filename"
ln -f "$usb_installer_ps1_filename" "$usb_installer_ps1_latest_filename"
mv -f "$tmp_dir/$live_usb_sh_filename" "$live_usb_sh_filename"
ln -f "$live_usb_sh_filename" "$live_usb_sh_latest_filename"
mv -f "$tmp_dir/$live_usb_ps1_filename" "$live_usb_ps1_filename"
ln -f "$live_usb_ps1_filename" "$live_usb_ps1_latest_filename"
mv -f "$tmp_dir/$payload_filename" "$payload_filename"
ln -f "$payload_filename" "$payload_latest_filename"
ln -f "$payload_filename" "$bootstrap_filename"
ln -f "$payload_filename" "$bootstrap_latest_filename"
mv -f "$tmp_dir/$installer_iso_filename" "$installer_iso_filename"
ln -f "$installer_iso_filename" beagle-os-installer.iso
mv -f "$tmp_dir/$server_installer_iso_filename" "$server_installer_iso_filename"
ln -f "$server_installer_iso_filename" beagle-os-server-installer.iso

missing_public_thin_client_artifacts=()
for artifact in "${required_thin_client_public_artifacts[@]}"; do
  if [[ ! -s "$artifact" ]]; then
    missing_public_thin_client_artifacts+=("$artifact")
  fi
done

if [[ "${#missing_public_thin_client_artifacts[@]}" -gt 0 ]]; then
  printf 'Refusing to publish installimage; missing required public thin-client artifacts:\n' >&2
  printf '  %s\n' "${missing_public_thin_client_artifacts[@]}" >&2
  exit 1
fi

mv -f "$tmp_dir/$server_installimage_filename" "$server_installimage_filename"
mv -f "$tmp_dir/$kiosk_appimage_filename" "$kiosk_appimage_filename"
mv -f "$tmp_dir/$kiosk_manifest_filename" "$kiosk_manifest_filename"
mv -f "$tmp_dir/$kiosk_hash_filename" "$kiosk_hash_filename"


extension="beagle-extension-v${version}.zip"
if awk -v file="$extension" '{ f=$2; sub(/^\*/, "", f); sub(/^dist\//, "", f) } f == file {found=1} END {exit !found}' SHA256SUMS; then
  curl -fsSL "$hosted_base_url/$extension" -o "$extension"
fi
)
DIST_DIR="$stage" BEAGLE_PUBLIC_UPDATE_TARGET="$REMOTE_SSH_TARGET:$REMOTE_DIR" \
  bash "$ROOT_DIR/scripts/publish-public-update-artifacts.sh"
