#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOSTED_DOWNLOAD_LAYOUT_HELPER="$ROOT_DIR/scripts/lib/hosted_download_layout.sh"
INSTALL_DIR="${INSTALL_DIR:-/opt/beagle}"
CONFIG_DIR="${PVE_DCV_CONFIG_DIR:-/etc/beagle}"
HOST_ENV_FILE="${PVE_DCV_HOST_ENV_FILE:-$CONFIG_DIR/host.env}"
PROXY_ENV_FILE="${PVE_DCV_PROXY_ENV_FILE:-$CONFIG_DIR/beagle-proxy.env}"
SERVER_NAME="${PVE_DCV_PROXY_SERVER_NAME:-$(hostname -f 2>/dev/null || hostname)}"
LISTEN_PORT="${PVE_DCV_PROXY_LISTEN_PORT:-443}"
SITE_PORT="${BEAGLE_SITE_PORT:-443}"
DOWNLOADS_PATH="${PVE_DCV_DOWNLOADS_PATH:-/beagle-downloads}"
# shellcheck disable=SC1090
source "$HOSTED_DOWNLOAD_LAYOUT_HELPER"
HOST_ORIGIN_URL="$(beagle_host_origin_url "$SERVER_NAME" "$LISTEN_PORT")"
DOWNLOADS_BASE_URL="$(beagle_host_downloads_base_url "$SERVER_NAME" "$LISTEN_PORT" "$DOWNLOADS_PATH")"
PUBLIC_ARTIFACT_BASE_URL=""
REQUIRE_PUBLIC_MIRROR=0
if [[ "${1:-}" == "--require-public-mirror" ]]; then
  REQUIRE_PUBLIC_MIRROR=1
  shift
fi
if (( $# )); then
  echo "Usage: $0 [--require-public-mirror]" >&2
  exit 2
fi
FAILURES=0
STATUS_JSON_FILE="$INSTALL_DIR/dist/beagle-downloads-status.json"
REFRESH_STATUS_FILE="${PVE_DCV_STATUS_DIR:-/var/lib/beagle}/refresh.status.json"
REPO_AUTO_UPDATE_STATUS_FILE="${BEAGLE_REPO_AUTO_UPDATE_STATUS_FILE:-${PVE_DCV_STATUS_DIR:-/var/lib/beagle}/repo-auto-update-status.json}"
BEAGLE_MANAGER_ENV_FILE="${PVE_DCV_BEAGLE_MANAGER_ENV_FILE:-$CONFIG_DIR/beagle-manager.env}"
BEAGLE_HOST_PROVIDER="${BEAGLE_HOST_PROVIDER:-beagle}"
USB_TUNNEL_USER="${BEAGLE_USB_TUNNEL_SSH_USER:-beagle-tunnel}"
USB_TUNNEL_HOME="${BEAGLE_USB_TUNNEL_HOME:-}"
USB_TUNNEL_AUTH_ROOT="${BEAGLE_USB_TUNNEL_AUTH_ROOT:-/var/lib/beagle/usb-tunnel/$USB_TUNNEL_USER}"
WEB_UI_INDEX_FILE="${BEAGLE_WEB_UI_INDEX_FILE:-$INSTALL_DIR/website/index.html}"
WEB_UI_CONFIG_FILE="${BEAGLE_WEB_UI_CONFIG_FILE:-$INSTALL_DIR/website/beagle-web-ui-config.js}"
BEAGLE_PROXY_SITE_FILE="${BEAGLE_PROXY_SITE_FILE:-/etc/nginx/sites-available/beagle-proxy.conf}"
BEAGLE_PROXY_TLS_DIR="${BEAGLE_PROXY_TLS_DIR:-$CONFIG_DIR/tls}"
BEAGLE_CONTROL_SERVICE_FILE="${BEAGLE_CONTROL_SERVICE_FILE:-/etc/systemd/system/beagle-control-plane.service}"
BEAGLE_USB_TUNNEL_SSHD_DROPIN="${BEAGLE_USB_TUNNEL_SSHD_DROPIN:-/etc/ssh/sshd_config.d/90-beagle-usb-tunnel.conf}"

host_provider_kind() {
  local kind
  kind="$(printf '%s' "${BEAGLE_HOST_PROVIDER:-beagle}" | tr '[:upper:]' '[:lower:]')"
  case "$kind" in
    ""|pve)
      printf 'beagle\n'
      ;;
    *)
      printf '%s\n' "$kind"
      ;;
  esac
}

load_host_env() {
  if [[ -f "$HOST_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$HOST_ENV_FILE"
  fi
  if [[ -f "$PROXY_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$PROXY_ENV_FILE"
  fi

  SERVER_NAME="${PVE_DCV_PROXY_SERVER_NAME:-$SERVER_NAME}"
  LISTEN_PORT="${PVE_DCV_PROXY_LISTEN_PORT:-$LISTEN_PORT}"
  SITE_PORT="${BEAGLE_SITE_PORT:-$SITE_PORT}"
  DOWNLOADS_PATH="${PVE_DCV_DOWNLOADS_PATH:-$DOWNLOADS_PATH}"
  HOST_ORIGIN_URL="$(beagle_host_origin_url "$SERVER_NAME" "$LISTEN_PORT")"
  DOWNLOADS_BASE_URL="${PVE_DCV_DOWNLOADS_BASE_URL:-$(beagle_host_downloads_base_url "$SERVER_NAME" "$LISTEN_PORT" "$DOWNLOADS_PATH")}"
  PUBLIC_ARTIFACT_BASE_URL="$(beagle_public_artifact_base_url "$DOWNLOADS_BASE_URL" "${BEAGLE_PUBLIC_UPDATE_BASE_URL:-}")"

  if [[ -f "$BEAGLE_MANAGER_ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    source "$BEAGLE_MANAGER_ENV_FILE"
    BEAGLE_HOST_PROVIDER="${BEAGLE_HOST_PROVIDER:-$BEAGLE_HOST_PROVIDER}"
  fi
  USB_TUNNEL_USER="${BEAGLE_USB_TUNNEL_SSH_USER:-$USB_TUNNEL_USER}"
  USB_TUNNEL_HOME="${BEAGLE_USB_TUNNEL_HOME:-$USB_TUNNEL_HOME}"
  USB_TUNNEL_AUTH_ROOT="${BEAGLE_USB_TUNNEL_AUTH_ROOT:-/var/lib/beagle/usb-tunnel/$USB_TUNNEL_USER}"
}

host_tls_cert_file() {
  if [[ -n "${BEAGLE_HOST_TLS_CERT_FILE:-}" ]]; then
    printf '%s\n' "$BEAGLE_HOST_TLS_CERT_FILE"
    return 0
  fi
  if [[ "$(host_provider_kind)" == "beagle" ]]; then
    printf '%s\n' "${PVE_DCV_PROXY_CERT_FILE:-$BEAGLE_PROXY_TLS_DIR/beagle-proxy.crt}"
    return 0
  fi
  printf '%s/beagle-proxy.crt\n' "$BEAGLE_PROXY_TLS_DIR"
}

host_tls_is_self_signed() {
  local tls_cert_file="$1"
  local subject issuer
  [[ -r "$tls_cert_file" ]] || return 1
  subject="$(openssl x509 -in "$tls_cert_file" -noout -subject 2>/dev/null | sed 's/^subject=//')"
  issuer="$(openssl x509 -in "$tls_cert_file" -noout -issuer 2>/dev/null | sed 's/^issuer=//')"
  [[ -n "$subject" && "$subject" == "$issuer" ]]
}

site_origin_url() {
  if [[ "$SITE_PORT" == "443" ]]; then
    printf 'https://%s\n' "$SERVER_NAME"
    return 0
  fi
  printf 'https://%s:%s\n' "$SERVER_NAME" "$SITE_PORT"
}

record_failure() {
  FAILURES=$((FAILURES + 1))
}

check_file() {
  local path="$1"
  if [[ -f "$path" ]]; then
    echo "OK  file  $path"
    return 0
  fi
  echo "ERR file  $path"
  record_failure
}

check_http() {
  local url="$1"
  local auth_header="${2:-}"
  local method="${3:-HEAD}"
  local requirement="${4:-required}"
  local tls_cert_file
  local web_ui_origin
  tls_cert_file="$(host_tls_cert_file)"
  web_ui_origin="$(site_origin_url)"
  local -a curl_args=(curl -fsS --connect-timeout 8 --max-time 25 --output /dev/null)
  [[ -n "$auth_header" ]] && curl_args+=(-H "$auth_header")
  if [[ "$method" == "HEAD" ]]; then
    curl_args+=(-I)
  fi
  if [[ ( "$url" == "${HOST_ORIGIN_URL}/"* || "$url" == "${web_ui_origin}/"* ) && -f "$tls_cert_file" ]]; then
    if [[ "${BEAGLE_ENABLE_HSTS:-0}" =~ ^(1|true|yes|on)$ ]] && ! host_tls_is_self_signed "$tls_cert_file"; then
      curl_args+=(--cacert "$tls_cert_file")
    else
      curl_args+=(--insecure) # tls-bypass-allowlist: first-install host validation must accept bootstrap self-signed proxy certs
    fi
  fi
  if "${curl_args[@]}" "$url" >/dev/null 2>&1; then
    echo "OK  http  $url"
    return 0
  fi
  if [[ "$requirement" == "standby" && "$REQUIRE_PUBLIC_MIRROR" == 0 ]]; then
    echo "WARN standby mirror unavailable  $url"
    return 0
  fi
  echo "ERR http  $url"
  record_failure
}

check_endpoint_media() {
  local filename iso="beagle-os-installer-amd64.iso" mirror="required"
  for filename in pve-thin-client-{usb-installer,live-usb}-host-latest.{sh,ps1} \
      pve-thin-client-usb-payload-latest.tar.gz beagle-downloads-status.json SHA256SUMS; do
    check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "$filename")"
  done
  # Server media are optional on endpoint-only hosts. The downloads
  # directory is public even when a legacy image has no status entry.
  local server_iso="beagle-os-server-installer-amd64.iso"
  if [[ -e "$INSTALL_DIR/dist/$server_iso" || -L "$INSTALL_DIR/dist/$server_iso" ]]; then
    check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "$server_iso")" "" HEAD
    if [[ -f "$INSTALL_DIR/dist/$server_iso" && ! -L "$INSTALL_DIR/dist/$server_iso" ]] &&
        bash "$ROOT_DIR/scripts/check-server-iso-boot.sh" "$INSTALL_DIR/dist/$server_iso" >/dev/null 2>&1; then
      echo "OK  media  $server_iso has BIOS, UEFI and hybrid boot records"
    else
      echo "ERR media  cannot verify BIOS, UEFI and hybrid boot records for $server_iso"
      record_failure
    fi
  fi
  # A locally built ISO is the one used by the dashboard and the writers.
  # The release mirror is required on hosts which depend on its ISO.
  if [[ -e "$INSTALL_DIR/dist/$iso.live.sha256" || -e "$INSTALL_DIR/dist/pve-thin-client-installer/live/SHA256SUMS" ]]; then
    check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "$iso")"
    if [[ -s "$INSTALL_DIR/dist/$iso" && -s "$INSTALL_DIR/dist/$iso.live.sha256" ]] &&
       cmp -s "$INSTALL_DIR/dist/$iso.live.sha256" "$INSTALL_DIR/dist/pve-thin-client-installer/live/SHA256SUMS"; then
      mirror="standby"
    else
      echo "ERR media  ISO and live manifest disagree"
      record_failure
    fi
  fi
  if [[ "$mirror" == required || "${PUBLIC_ARTIFACT_BASE_URL%/}" != "${DOWNLOADS_BASE_URL%/}" ]]; then
    for filename in pve-thin-client-usb-payload-latest.tar.gz "$iso"; do
      check_http "$(beagle_public_release_artifact_url "$PUBLIC_ARTIFACT_BASE_URL" "$filename")" "" HEAD "$mirror"
    done
  fi
}

check_service_active() {
  local service="$1"
  if systemctl is-active --quiet "$service"; then
    echo "OK  svc   $service"
    return 0
  fi
  echo "ERR svc   $service"
  record_failure
}

check_local_control_plane_health() {
  local port
  port="${BEAGLE_MANAGER_LISTEN_PORT:-9088}"
  if curl -fsS --output /dev/null "http://127.0.0.1:${port}/healthz" >/dev/null 2>&1; then
    echo "OK  http  http://127.0.0.1:${port}/healthz"
    return 0
  fi
  echo "ERR http  http://127.0.0.1:${port}/healthz"
  record_failure
}

check_control_plane_novnc_rwpath() {
  if grep -Eq '^[[:space:]]*ReadWritePaths=.*(/etc/beagle/novnc)' "$BEAGLE_CONTROL_SERVICE_FILE"; then
    echo "OK  cfg   beagle-control-plane ReadWritePaths includes /etc/beagle/novnc"
    return 0
  fi
  echo "ERR cfg   beagle-control-plane missing ReadWritePaths=/etc/beagle/novnc"
  record_failure
}

check_control_plane_runtime_imports() {
  local service_dir="$INSTALL_DIR/beagle-host/services"
  local bin_dir="$INSTALL_DIR/beagle-host/bin"
  local required=(
    "service_registry.py"
    "job_queue_service.py"
    "job_worker.py"
    "jobs_http_surface.py"
    "prometheus_metrics.py"
    "health_aggregator.py"
    "structured_logger.py"
  )
  local missing=0
  local module
  for module in "${required[@]}"; do
    if [[ ! -f "$service_dir/$module" ]]; then
      echo "ERR file  $service_dir/$module"
      missing=1
    fi
  done
  if (( missing > 0 )); then
    record_failure
    return 1
  fi

  if python3 - "$bin_dir" "$service_dir" <<'PY' >/dev/null 2>&1
import sys
from pathlib import Path

bin_dir = Path(sys.argv[1])
service_dir = Path(sys.argv[2])
sys.path.insert(0, str(bin_dir))
sys.path.insert(0, str(service_dir))

import service_registry  # noqa: F401

required_attrs = ("job_queue_service", "jobs_http_surface", "structured_logger")
missing = [name for name in required_attrs if not hasattr(service_registry, name)]
if missing:
    raise SystemExit("missing service_registry attrs: " + ",".join(missing))
PY
  then
    echo "OK  py    control-plane service_registry import + job queue exports"
    return 0
  fi
  echo "ERR py    control-plane service_registry import + job queue exports"
  record_failure
  return 1
}

check_internal_callback_host() {
  local current_provider=""
  local callback_host=""

  current_provider="$(host_provider_kind)"
  if [[ "$current_provider" != "beagle" ]]; then
    return 0
  fi

  callback_host="${BEAGLE_INTERNAL_CALLBACK_HOST:-}"
  callback_host="${callback_host//\"/}"
  callback_host="${callback_host//\'/}"

  if [[ -z "$callback_host" ]]; then
    echo "ERR cfg   BEAGLE_INTERNAL_CALLBACK_HOST missing in $BEAGLE_MANAGER_ENV_FILE"
    record_failure
    return 1
  fi

  if [[ "$callback_host" == "localhost" || "$callback_host" == 127.* ]]; then
    echo "ERR cfg   BEAGLE_INTERNAL_CALLBACK_HOST must not be loopback ($callback_host)"
    record_failure
    return 1
  fi

  echo "OK  cfg   BEAGLE_INTERNAL_CALLBACK_HOST=$callback_host"
}

check_status_json() {
  local expected_installer_url=""
  local expected_bootstrap_url=""
  local expected_payload_url=""
  local version=""

  expected_installer_url="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-installer-host-latest.sh")"
  version="$(tr -d ' \n\r' < "$INSTALL_DIR/VERSION")"
  expected_bootstrap_url="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-bootstrap-v${version}.tar.gz")"
  expected_payload_url="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-payload-v${version}.tar.gz")"

  python3 - "$STATUS_JSON_FILE" "$INSTALL_DIR/VERSION" "$expected_installer_url" "$expected_bootstrap_url" "$expected_payload_url" "$SERVER_NAME" "$LISTEN_PORT" "$DOWNLOADS_PATH" "$INSTALL_DIR/dist/pve-thin-client-usb-installer-host-latest.sh" "$INSTALL_DIR/dist/pve-thin-client-usb-payload-latest.tar.gz" "$DOWNLOADS_BASE_URL" "$PUBLIC_ARTIFACT_BASE_URL" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

status_path = Path(sys.argv[1])
version_file = Path(sys.argv[2])
expected_installer_url = sys.argv[3]
expected_bootstrap_url = sys.argv[4]
expected_payload_url = sys.argv[5]
expected_server = sys.argv[6]
expected_port = int(sys.argv[7])
expected_downloads_path = sys.argv[8]
installer_file = Path(sys.argv[9])
payload_file = Path(sys.argv[10])
hosted, public = (url.rstrip("/") for url in sys.argv[11:13])

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

status = json.loads(status_path.read_text())
errors = []
version = version_file.read_text().strip()

if status.get("version") != version:
    errors.append(f"status version mismatch: {status.get('version')} != {version}")
if status.get("installer_url") != expected_installer_url:
    errors.append("installer_url mismatch")
if status.get("bootstrap_url") != expected_bootstrap_url:
    errors.append("bootstrap_url mismatch")
if status.get("payload_url") != expected_payload_url:
    errors.append("payload_url mismatch")
if status.get("server_name") != expected_server:
    errors.append("server_name mismatch")
if int(status.get("listen_port", -1)) != expected_port:
    errors.append("listen_port mismatch")
if status.get("downloads_path") != expected_downloads_path:
    errors.append("downloads_path mismatch")
dist = installer_file.parent
checksums = {}
for line in (dist / "SHA256SUMS").read_text().splitlines():
    digest, sep, name = line.partition("  ")
    if sep:
        if name in checksums:
            errors.append("duplicate SHA256SUMS entry")
        checksums[name] = digest

for field, filename in {
    "installer": installer_file.name,
    "live_usb": "pve-thin-client-live-usb-host-latest.sh",
    "installer_windows": "pve-thin-client-usb-installer-host-latest.ps1",
    "live_usb_windows": "pve-thin-client-live-usb-host-latest.ps1",
}.items():
    file = dist / filename
    if status.get(field + "_filename") != filename or status.get(field + "_url") != f"{hosted}/{filename}":
        errors.append(field + " download mismatch")
    if not file.is_file() or not file.stat().st_size or status.get(field + "_size") != file.stat().st_size:
        errors.append(field + " size mismatch")
    elif checksums.get(filename) != sha256(file):
        errors.append(field + " checksum mismatch")

server_iso = dist / "beagle-os-server-installer-amd64.iso"
if server_iso.exists() or server_iso.name in checksums:
    if server_iso.is_symlink() or not server_iso.is_file() or not server_iso.stat().st_size:
        errors.append("missing server installer")
    elif checksums.get(server_iso.name) != sha256(server_iso):
        errors.append("server installer checksum mismatch")

iso = dist / "beagle-os-installer-amd64.iso"
local_iso = (dist / (iso.name + ".live.sha256")).exists()
if status.get("installer_iso_url") != f"{hosted if local_iso else public}/{iso.name}":
    errors.append("installer_iso_url mismatch")
if local_iso and (not iso.is_file() or not iso.stat().st_size or checksums.get(iso.name) != sha256(iso)):
    errors.append("installer ISO missing or checksum mismatch")
if local_iso:
    # The ISO marker and the loose manifest may both still be from a good
    # build after a failed copy. Verify the actual payload of the next USB.
    live = dist / "pve-thin-client-installer" / "live"
    live_files = {"vmlinuz", "initrd.img", "filesystem.squashfs"}
    try:
        lines = (live / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        entries = [line.split() for line in lines]
        if len(entries) != len(live_files) or any(len(pair) != 2 for pair in entries):
            raise ValueError
        expected = {name: digest for digest, name in entries}
        if set(expected) != live_files:
            raise ValueError
        for name in sorted(live_files):
            path = live / name
            if (path.is_symlink() or not path.is_file() or not path.stat().st_size
                    or sha256(path) != expected[name]):
                errors.append(f"live {name} missing or checksum mismatch")
    except (OSError, ValueError):
        errors.append("invalid or unreadable live SHA256SUMS or files")

if status.get("bootstrap_size") != payload_file.stat().st_size:
    errors.append("bootstrap_size mismatch")
if status.get("payload_size") != payload_file.stat().st_size:
    errors.append("payload_size mismatch")
if status.get("installer_sha256") != checksums.get(installer_file.name):
    errors.append("installer_sha256 mismatch")
payload_digest = sha256(payload_file)
if checksums.get(payload_file.name) != payload_digest:
    errors.append("payload manifest checksum mismatch")
if status.get("bootstrap_sha256") != payload_digest:
    errors.append("bootstrap_sha256 mismatch")
if status.get("payload_sha256") != payload_digest:
    errors.append("payload_sha256 mismatch")

if errors:
    raise SystemExit("; ".join(errors))
PY
}

check_repo_auto_update_status() {
  python3 - "$REPO_AUTO_UPDATE_STATUS_FILE" "$INSTALL_DIR/.beagle-installed-commit" "$INSTALL_DIR/VERSION" <<'PY'
import json
import sys
from pathlib import Path

status_path = Path(sys.argv[1])
commit_path = Path(sys.argv[2])
version_path = Path(sys.argv[3])


def same_commit(left: str, right: str) -> bool:
    left = (left or "").strip()
    right = (right or "").strip()
    if not left or not right:
        return False
    return left == right or (len(left) >= 7 and right.startswith(left)) or (len(right) >= 7 and left.startswith(right))


status = json.loads(status_path.read_text(encoding="utf-8"))
version = version_path.read_text(encoding="utf-8").strip()
installed_commit = commit_path.read_text(encoding="utf-8").strip() if commit_path.is_file() else ""
stable_holding = bool(status.get("stable_channel_holding", False))

errors = []
if not status.get("enabled", False):
    errors.append("repo auto update disabled")
if str(status.get("state") or "").lower() != "healthy":
    errors.append(f"repo state is {status.get('state')!r}, expected healthy")
if bool(status.get("update_available", False)):
    errors.append("repo update still available")
if str(status.get("installed_version") or "").strip() != version:
    errors.append("installed_version mismatch")
if not stable_holding and str(status.get("remote_version") or "").strip() != version:
    errors.append("remote_version mismatch")
if not stable_holding and not same_commit(str(status.get("current_commit") or ""), str(status.get("remote_commit") or "")):
    errors.append("current_commit != remote_commit")
if installed_commit and not same_commit(installed_commit, str(status.get("current_commit") or "")):
    errors.append("installed commit stamp != repo status current_commit")

if errors:
    raise SystemExit("; ".join(errors))
PY
}

check_hosted_installer_binding() {
  local expected_bootstrap_url=""
  local expected_payload_url=""

  expected_payload_url="$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-payload-latest.tar.gz")"
  expected_bootstrap_url="$expected_payload_url"
  if ! grep -Fq "RELEASE_BOOTSTRAP_URL=\"\${RELEASE_BOOTSTRAP_URL:-${expected_bootstrap_url}}\"" "$INSTALL_DIR/dist/pve-thin-client-usb-installer-host-latest.sh"; then
    echo "ERR bind  hosted installer bootstrap URL"
    record_failure
    return 1
  fi
  if ! grep -Fq "INSTALL_PAYLOAD_URL=\"\${INSTALL_PAYLOAD_URL:-${expected_payload_url}}\"" "$INSTALL_DIR/dist/pve-thin-client-usb-installer-host-latest.sh"; then
    echo "ERR bind  hosted installer install payload URL"
    record_failure
    return 1
  fi
  echo "OK  bind  hosted installer bootstrap/payload URLs"
  return 0
}

check_no_legacy_8443() {
  local found=0

  if ss -ltn 2>/dev/null | awk '{print $4}' | grep -Eq '(^|[^0-9])8443$'; then
    echo "ERR port  legacy 8443 listener is active"
    found=1
  fi

  if grep -RIlE --exclude='*.tar.gz' --exclude='*.iso' '(:8443|https?://[^[:space:]"'\''<>]+8443|PVE_DCV_.*8443|BEAGLE_.*8443)' \
    "$INSTALL_DIR/dist/beagle-downloads-status.json" \
    "$INSTALL_DIR/dist/beagle-downloads-index.html" \
    "$INSTALL_DIR/dist"/pve-thin-client-*.sh \
    "$INSTALL_DIR/dist"/pve-thin-client-*.ps1 \
    "$HOST_ENV_FILE" \
    "$PROXY_ENV_FILE" \
    2>/dev/null | grep -q .; then
    echo "ERR cfg   legacy 8443 reference in hosted download artifacts or runtime env"
    found=1
  fi

  if [[ "$found" -eq 0 ]]; then
    echo "OK  cfg   no legacy 8443 listener, hosted download or runtime env reference"
    return 0
  fi

  record_failure
  return 1
}

check_installimage_bootstrap() {
  local done_file="${BEAGLE_INSTALLIMAGE_BOOTSTRAP_DONE_FILE:-/var/lib/beagle/installimage-bootstrap/done}"
  local service="beagle-installimage-bootstrap.service"

  # Only check if the service unit was ever installed (fresh installimage deployments)
  if ! systemctl list-unit-files --no-legend "$service" 2>/dev/null | grep -q "$service"; then
    return 0  # Not an installimage deployment; skip silently
  fi

  if [[ -f "$done_file" ]]; then
    echo "OK  boot  installimage bootstrap completed ($done_file)"
    return 0
  fi

  local svc_state
  svc_state="$(systemctl is-active "$service" 2>/dev/null || true)"
  if [[ "$svc_state" == "failed" ]]; then
    echo "ERR boot  installimage bootstrap service failed (done marker absent, service=failed)"
    record_failure
    return 1
  fi
  if [[ "$svc_state" == "active" || "$svc_state" == "activating" ]]; then
    echo "ERR boot  installimage bootstrap still running — not yet completed"
    record_failure
    return 1
  fi
  echo "ERR boot  installimage bootstrap done marker missing ($done_file)"
  record_failure
  return 1
}

check_beagle_wireguard() {
  local iface="${BEAGLE_WIREGUARD_INTERFACE:-wg-beagle}"
  local port="${BEAGLE_WIREGUARD_PORT:-51820}"
  local endpoint="${BEAGLE_WIREGUARD_SERVER_ENDPOINT:-}"
  local rules nat
  if [[ -f "$CONFIG_DIR/wireguard-firstboot.pending" ]]; then
    echo "ERR vpn   WireGuard setup is still pending"
  elif [[ "${BEAGLE_WIREGUARD_ENABLED:-}" =~ ^(0|false|no|off)$ ]]; then
    echo "SKIP vpn  WireGuard is explicitly disabled"
    return 0
  elif [[ ! "${BEAGLE_WIREGUARD_ENABLED:-}" =~ ^(1|true|yes|on)$ ]]; then
    echo "ERR vpn   WireGuard gateway is not configured"
  elif [[ ! "$port" =~ ^[0-9]{1,5}$ || "$endpoint" != ?*:"$port" ||
          "$(wg show "$iface" listen-port 2>/dev/null || true)" != "$port" ]]; then
    echo "ERR vpn   WireGuard listener does not match the advertised endpoint"
  elif [[ -z "${BEAGLE_WIREGUARD_SERVER_PUBLIC_KEY:-}" ||
          "$(wg show "$iface" public-key 2>/dev/null || true)" != "$BEAGLE_WIREGUARD_SERVER_PUBLIC_KEY" ]]; then
    echo "ERR vpn   WireGuard server identity mismatch"
  else
    rules="$(nft -nn list table inet beagle_guard 2>/dev/null || true)"
    nat="$(nft -nn list table ip "${BEAGLE_WIREGUARD_NFT_TABLE:-beagle_wireguard_nat}" 2>/dev/null || true)"
    if ! grep -Eq "udp dport $port .*accept" <<<"$rules" ||
       ! grep -Fq "iifname \"$iface\" accept" <<<"$rules"; then
      echo "ERR vpn   WireGuard listener or forwarding missing from the host firewall"
    elif ! grep -F 'oifname' <<<"$nat" | grep -q 'masquerade'; then
      echo "ERR vpn   WireGuard source NAT is missing"
    else
      echo "OK  vpn   WireGuard identity, listener, forwarding and source NAT verified"
      return 0
    fi
  fi
  record_failure
}

check_beagle_firewall() {
  local rules=""
  local nft_service=""

  if ! command -v nft >/dev/null 2>&1; then
    echo "ERR fw    nft command missing"
    record_failure
    return 1
  fi

  if ! nft list table inet beagle_guard >/dev/null 2>&1; then
    echo "ERR fw    Beagle firewall table inet beagle_guard missing"
    record_failure
    return 1
  fi

  rules="$(nft list table inet beagle_guard 2>/dev/null || true)"
  nft_service="$(systemctl is-active nftables 2>/dev/null || true)"
  if [[ "$nft_service" != "active" ]]; then
    echo "ERR fw    nftables service is not active"
    record_failure
    return 1
  fi

  if ! grep -Eq 'chain input \{' <<<"$rules" || ! grep -Eq 'policy drop;' <<<"$rules"; then
    echo "ERR fw    Beagle firewall input policy is not drop"
    record_failure
    return 1
  fi

  if ! grep -Eq 'tcp dport (22|\{ 22|22,)' <<<"$rules" || ! grep -Eq 'tcp dport \{ 80, 443 \}|tcp dport \{ 443, 80 \}' <<<"$rules"; then
    echo "ERR fw    Beagle firewall does not allow ssh/http/tls baseline"
    record_failure
    return 1
  fi

  if ! grep -Fq 'ct status dnat' <<<"$rules"; then
    echo "ERR fw    Beagle firewall does not allow explicit DNAT stream forwards"
    record_failure
    return 1
  fi

  echo "OK  fw    Beagle nftables guard is active"
  return 0
}

load_host_env

if [[ -z "$USB_TUNNEL_HOME" ]] && id "$USB_TUNNEL_USER" >/dev/null 2>&1; then
  USB_TUNNEL_HOME="$(getent passwd "$USB_TUNNEL_USER" | cut -d: -f6)"
fi

check_file "$INSTALL_DIR/VERSION"
check_file "$INSTALL_DIR/dist/pve-thin-client-usb-installer-host-latest.sh"
check_file "$INSTALL_DIR/dist/pve-thin-client-usb-payload-latest.tar.gz"
check_file "$INSTALL_DIR/dist/beagle-downloads-status.json"
check_file "$INSTALL_DIR/dist/SHA256SUMS"
check_file "$REFRESH_STATUS_FILE"
check_file "$REPO_AUTO_UPDATE_STATUS_FILE"
check_file "$BEAGLE_CONTROL_SERVICE_FILE"
check_file "$INSTALL_DIR/beagle-host/providers/registry.py"
check_file "$INSTALL_DIR/beagle-host/providers/host_provider_contract.py"
check_file "$INSTALL_DIR/beagle-host/providers/${BEAGLE_HOST_PROVIDER}_host_provider.py"
check_file "$INSTALL_DIR/beagle-host/bin/beagle-usb-tunnel-session"
check_file "$USB_TUNNEL_AUTH_ROOT/authorized_keys"
check_file "$BEAGLE_USB_TUNNEL_SSHD_DROPIN"
check_control_plane_novnc_rwpath
check_control_plane_runtime_imports
check_internal_callback_host

if [[ "$(host_provider_kind)" == "beagle" ]]; then
  check_file "$BEAGLE_PROXY_SITE_FILE"
  check_file "$WEB_UI_INDEX_FILE"
  check_file "$WEB_UI_CONFIG_FILE"
else
  check_file "$BEAGLE_PROXY_SITE_FILE"
  check_file "$(host_tls_cert_file)"
fi

if id "$USB_TUNNEL_USER" >/dev/null 2>&1; then
  echo "OK  user  $USB_TUNNEL_USER"
else
  echo "ERR user  $USB_TUNNEL_USER"
  record_failure
fi

if [[ -n "$BEAGLE_HOST_PROVIDER" ]]; then
  echo "OK  cfg   BEAGLE_HOST_PROVIDER=$BEAGLE_HOST_PROVIDER"
else
  echo "ERR cfg   BEAGLE_HOST_PROVIDER is empty"
  record_failure
fi

check_service_active "beagle-artifacts-refresh.timer"
check_service_active "beagle-control-plane"

if [[ "$(host_provider_kind)" == "beagle" ]]; then
  check_service_active "nginx"
  check_local_control_plane_health
  check_beagle_wireguard
  check_endpoint_media
  check_http "${HOST_ORIGIN_URL}/beagle-api/healthz" "" "GET"
else
  check_local_control_plane_health
  check_service_active "nginx"
  check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-installer-host-latest.sh")"
  check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "pve-thin-client-usb-payload-latest.tar.gz")"
  check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "beagle-downloads-status.json")"
  check_http "$(beagle_hosted_download_url "$DOWNLOADS_BASE_URL" "SHA256SUMS")"
  check_http "$(site_origin_url)/" "" "GET"
fi

check_no_legacy_8443
check_beagle_firewall

if check_status_json; then
  echo "OK  json  $STATUS_JSON_FILE"
else
  echo "ERR json  $STATUS_JSON_FILE"
  record_failure
fi

if check_repo_auto_update_status; then
  echo "OK  json  $REPO_AUTO_UPDATE_STATUS_FILE"
else
  echo "ERR json  $REPO_AUTO_UPDATE_STATUS_FILE"
  record_failure
fi

check_hosted_installer_binding

check_installimage_bootstrap

if (( FAILURES > 0 )); then
  echo "Host validation failed with $FAILURES problem(s)." >&2
  exit 1
fi

echo "Host validation completed successfully."
