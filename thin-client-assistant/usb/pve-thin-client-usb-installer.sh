#!/usr/bin/env bash
# Keep this function in the standalone file. A new writer has to fetch its
# first bundle before any external shell helpers are available.
beagle_usb_fetch() (
  set -euo pipefail
  local url="$1" destination="$2" cache_dir="${3:-}"
  local name="${destination##*/}" base="${url%%\?*}"
  local expected="" cached="" staged="" attempt result status
  local -a headers=()
  [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && "$name" == "${base##*/}" ]] || {
    echo "Invalid USB download filename." >&2
    return 1
  }
  if [[ "${BOOTSTRAP_DISABLE_CACHE:-0}" == 1 ]]; then
    cache_dir=""
    headers=(-H 'Cache-Control: no-cache' -H 'Pragma: no-cache')
  fi

  local temporary
  temporary="$(mktemp -d -- "${destination%/*}/.beagle-download.XXXXXXXX")" || return 1
  trap 'rm -rf -- "$temporary"; if [[ -n "$staged" ]]; then rm -f -- "$staged"; fi' EXIT
  if curl -fsSL --retry 2 --retry-delay 1 --max-time 60 "${headers[@]}" \
      -o "$temporary/SHA256SUMS" -- "${base%/*}/SHA256SUMS"; then
    # Match the entire filename. Similar aliases, signatures and duplicate
    # entries must never be treated as the requested artifact.
    expected="$(awk -v file="$name" '
      $2 == file || $2 == "*" file {
        count++
        if (NF != 2 || length($1) != 64 || $1 !~ /^[0-9a-fA-F]+$/) bad=1
        hash=tolower($1)
      }
      END { if (bad || count > 1) exit 1; if (count == 1) print hash }
    ' "$temporary/SHA256SUMS")" || {
      echo "Invalid or duplicate checksum for $name." >&2
      return 1
    }
  fi
  if [[ -z "$expected" ]]; then
    if [[ "${REQUIRE_CHECKSUMS:-0}" == 1 || "$base" == */beagle-downloads/* ]]; then
      echo "Checksum verification is required but SHA256SUMS has no usable entry for $name." >&2
      return 1
    fi
    echo "Warning: no checksum for $name. Bypassing the download cache." >&2
    cache_dir=""
  fi

  if [[ -n "$cache_dir" ]] && mkdir -p -- "$cache_dir" 2>/dev/null; then
    cached="$cache_dir/$name"
    if [[ -f "$cached" && ! -L "$cached" ]] &&
        cp --reflink=auto -- "$cached" "$temporary/data" &&
        (cd "$temporary" && printf '%s  data\n' "$expected" | sha256sum --strict -c --status -); then
      echo "Using verified cached $name." >&2
      mv -fT -- "$temporary/data" "$destination" || return 1
      if declare -F beagle_installer_log_event >/dev/null; then
        beagle_installer_log_event "bootstrap_cache_hit" "bootstrap" "ok" "$cached"
      fi
      return 0
    fi
    # Never resume a different build, even if it has exactly the same size.
    rm -f -- "$temporary/data" || return 1
  fi

  for attempt in 1 2 3 4; do
    # A separate invocation reads the new offset after a timeout or EOF.
    if status="$(curl -fSL --connect-timeout 15 --speed-limit 1024 --speed-time 90 \
        --continue-at - "${headers[@]}" --write-out '%{http_code}' \
        -o "$temporary/data" -- "$url")"; then
      break
    else
      result=$?
    fi
    case "$result:$status" in
      33:*|36:*|22:416) rm -f -- "$temporary/data" || return 1 ;;
      5:*|6:*|7:*|16:*|18:*|28:*|52:*|55:*|56:*|92:*|22:408|22:429|22:500|22:502|22:503|22:504) ;;
      *) return "$result" ;;
    esac
    if [[ "$attempt" == 4 ]]; then return "$result"; fi
    sleep 2
  done
  [[ -s "$temporary/data" ]] || return 1
  if [[ -n "$expected" ]] && ! (cd "$temporary" && printf '%s  data\n' "$expected" | sha256sum --strict -c --status -); then
    echo "Checksum mismatch for $name. The previous cache was preserved." >&2
    return 1
  fi
  mv -fT -- "$temporary/data" "$destination" || return 1
  # The cache is optional. Only publish complete, verified files by rename.
  if [[ -n "$cached" ]] && staged="$(mktemp -- "$cache_dir/.beagle-cache.XXXXXXXX" 2>/dev/null)"; then
    if cp --reflink=auto -- "$destination" "$staged" && mv -fT -- "$staged" "$cached"; then
      staged=""
    else
      echo "Warning: failed to cache $name." >&2
    fi
  fi
)

# A previously downloaded writer may have extracted a more recent helper.
if [[ "${BASH_SOURCE[0]}" != "$0" && "${1:-}" == --beagle-download-library ]]; then
  return 0
fi

set -euo pipefail

SCRIPT_BASENAME="$(basename "${BASH_SOURCE[0]}")"
REPO_ROOT="${PVE_THIN_CLIENT_REPO_ROOT:-/usr/local/lib}"
USB_MANIFEST_HELPER_RELATIVE="thin-client-assistant/usb/usb_manifest.py"
USB_WRITER_SOURCES_HELPER_RELATIVE="thin-client-assistant/usb/usb_writer_sources.sh"
USB_WRITER_BOOTSTRAP_HELPER_RELATIVE="thin-client-assistant/usb/usb_writer_bootstrap.sh"
USB_WRITER_WRITE_STAGE_HELPER_RELATIVE="thin-client-assistant/usb/usb_writer_write_stage.sh"
USB_WRITER_DEVICE_SELECTION_HELPER_RELATIVE="thin-client-assistant/usb/usb_writer_device_selection.sh"
DIST_DIR="$REPO_ROOT/dist/pve-thin-client-installer"
ASSET_DIR="$DIST_DIR/live"
USB_WRITER_VARIANT="${PVE_THIN_CLIENT_USB_WRITER_VARIANT:-${PVE_THIN_CLIENT_USB_WRITER_VARIANT_DEFAULT:-}}"
if [[ -z "$USB_WRITER_VARIANT" ]]; then
  case "$SCRIPT_BASENAME" in
    *live-usb*.sh)
      USB_WRITER_VARIANT="live"
      ;;
    *)
      USB_WRITER_VARIANT="installer"
      ;;
  esac
fi
case "$USB_WRITER_VARIANT" in
  installer|live)
    ;;
  *)
    echo "Unsupported USB writer variant: $USB_WRITER_VARIANT" >&2
    exit 1
    ;;
esac
USB_LABEL="${USB_LABEL:-$([[ "$USB_WRITER_VARIANT" == "live" ]] && printf 'BEAGLELIVE' || printf 'BEAGLEOS')}"
TARGET_DEVICE="${TARGET_DEVICE:-}"
ASSUME_YES="0"
LIST_DEVICES="0"
LIST_JSON="0"
DRY_RUN="0"
REQUIRE_CHECKSUMS="0"
ALLOW_NON_USB_DEVICE="0"
ALLOW_SYSTEM_DISK="0"
RELEASE_PAYLOAD_URL="${RELEASE_PAYLOAD_URL:-}"
INSTALL_PAYLOAD_URL="${INSTALL_PAYLOAD_URL:-${RELEASE_PAYLOAD_URL:-}}"
RELEASE_BOOTSTRAP_URL="${RELEASE_BOOTSTRAP_URL:-${RELEASE_PAYLOAD_URL:-}}"
RELEASE_ISO_URL="${RELEASE_ISO_URL:-}"
BOOTSTRAP_DISABLE_CACHE="${PVE_DCV_BOOTSTRAP_DISABLE_CACHE:-0}"
BOOTSTRAP_ALLOW_LATEST_CACHE="${PVE_DCV_BOOTSTRAP_ALLOW_LATEST_CACHE:-0}"
INSTALLER_LOG_URL="${BEAGLE_INSTALLER_LOG_URL:-}"
INSTALLER_LOG_TOKEN="${BEAGLE_INSTALLER_LOG_TOKEN:-}"
INSTALLER_LOG_SESSION_ID="${BEAGLE_INSTALLER_LOG_SESSION_ID:-}"
BOOTSTRAP_CACHE_DIR="${PVE_DCV_BOOTSTRAP_CACHE_DIR:-${XDG_CACHE_HOME:-${HOME:-/root}/.cache}/pve-dcv-usb}"
BOOTSTRAP_DIR="${PVE_DCV_BOOTSTRAP_DIR:-}"
BOOTSTRAPPED_STANDALONE="0"
SKIP_CONFIRMATION="${PVE_DCV_SKIP_CONFIRMATION:-0}"
MIN_DEVICE_BYTES="${MIN_DEVICE_BYTES:-4294967296}"
PVE_THIN_CLIENT_PRESET_NAME="${PVE_THIN_CLIENT_PRESET_NAME:-}"
PVE_THIN_CLIENT_PRESET_B64="${PVE_THIN_CLIENT_PRESET_B64:-}"
GRUB_BACKGROUND_SRC="$REPO_ROOT/thin-client-assistant/usb/assets/grub-background.jpg"
CURRENT_STAGE="init"

beagle_json_escape() {
  local value="$1"
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$value" <<'PY'
import json
import sys
print(json.dumps(sys.argv[1], ensure_ascii=True)[1:-1])
PY
    return 0
  fi
  printf '%s' "$value" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr -d '\000-\037'
}

beagle_installer_log_event() {
  local event="${1:-event}"
  local stage="${2:-${CURRENT_STAGE:-unknown}}"
  local status="${3:-info}"
  local message="${4:-}"
  local payload=""

  [[ -n "$INSTALLER_LOG_URL" && -n "$INSTALLER_LOG_TOKEN" ]] || return 0
  command -v curl >/dev/null 2>&1 || return 0

  payload="$(printf '{"session_id":"%s","event":"%s","stage":"%s","status":"%s","message":"%s","script":"%s","writer_variant":"%s"}' \
    "$(beagle_json_escape "$INSTALLER_LOG_SESSION_ID")" \
    "$(beagle_json_escape "$event")" \
    "$(beagle_json_escape "$stage")" \
    "$(beagle_json_escape "$status")" \
    "$(beagle_json_escape "$message")" \
    "$(beagle_json_escape "$SCRIPT_BASENAME")" \
    "$(beagle_json_escape "$USB_WRITER_VARIANT")")"

  curl --fail --silent --show-error --location --max-time 5 \
    --header "Authorization: Bearer $INSTALLER_LOG_TOKEN" \
    --header "Content-Type: application/json" \
    --data "$payload" \
    "$INSTALLER_LOG_URL" >/dev/null 2>&1 || true
}

cleanup() {
  if [[ -n "$BOOTSTRAP_DIR" && -d "$BOOTSTRAP_DIR" && -f "$BOOTSTRAP_DIR/.beagle-usb-work" &&
        "${BOOTSTRAP_DIR##*/}" == pve-dcv-usb.?????? ]]; then
    rm -rf -- "$BOOTSTRAP_DIR"
  fi
}

beagle_installer_on_error() {
  local rc="$?"
  local line="${1:-unknown}"
  beagle_installer_log_event "script_failed" "${CURRENT_STAGE:-unknown}" "error" "line=$line rc=$rc"
  return "$rc"
}

beagle_installer_on_exit() {
  local rc="$?"
  trap - EXIT ERR
  if [[ "$rc" -eq 0 ]]; then
    beagle_installer_log_event "script_completed" "complete" "ok" "USB writer script completed"
  fi
  cleanup
  exit "$rc"
}

trap 'beagle_installer_on_error $LINENO' ERR
trap beagle_installer_on_exit EXIT

beagle_installer_log_event "script_started" "init" "ok" "USB writer script started"

have_usb_writer_helpers() {
  [[ -f "$REPO_ROOT/$USB_MANIFEST_HELPER_RELATIVE" ]] &&
    [[ -f "$REPO_ROOT/$USB_WRITER_SOURCES_HELPER_RELATIVE" ]] &&
    [[ -f "$REPO_ROOT/$USB_WRITER_BOOTSTRAP_HELPER_RELATIVE" ]] &&
    [[ -f "$REPO_ROOT/$USB_WRITER_WRITE_STAGE_HELPER_RELATIVE" ]] &&
    [[ -f "$REPO_ROOT/$USB_WRITER_DEVICE_SELECTION_HELPER_RELATIVE" ]]
}

validate_usb_writer_helpers() {
  local write_stage_helper="$REPO_ROOT/$USB_WRITER_WRITE_STAGE_HELPER_RELATIVE"

  [[ -f "$write_stage_helper" ]] || return 0

  if grep -q 'module_blacklist=sdhci,sdhci_pci,sdhci_acpi' "$write_stage_helper" &&
     ! grep -q 'rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi' "$write_stage_helper"; then
    echo "Stale USB helper payload detected: SDHCI blacklist is present but incomplete in usb_writer_write_stage.sh" >&2
    echo "Refusing to continue because this payload can still hang on Lenovo/AMD SDHCI interrupt timeouts." >&2
    echo "Please re-download the USB script to get the updated version with both blacklist syntaxes." >&2
    exit 1
  fi
}

allocate_helper_bootstrap_dir() {
  local base=""
  local candidate=""

  for base in "${TMPDIR:-}" /var/tmp /tmp; do
    [[ -n "$base" && -d "$base" && -w "$base" ]] || continue
    candidate="$(mktemp -d "$base/pve-dcv-usb.XXXXXX" 2>/dev/null || true)"
    if [[ -n "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done

  mktemp -d -t pve-dcv-usb.XXXXXX
}

bootstrap_usb_writer_helpers() {
  local bootstrap_url payload_name tarball extracted cache_dir

  if have_usb_writer_helpers; then
    validate_usb_writer_helpers
    beagle_installer_log_event "bootstrap_helpers_present" "bootstrap" "ok" "USB writer helpers are bundled"
    return 0
  fi

  if [[ -n "$BOOTSTRAP_DIR" && -d "$BOOTSTRAP_DIR/extracted" ]]; then
    REPO_ROOT="$BOOTSTRAP_DIR/extracted"
    DIST_DIR="$REPO_ROOT/dist/pve-thin-client-installer"
    ASSET_DIR="$DIST_DIR/live"
    BOOTSTRAPPED_STANDALONE="1"
    GRUB_BACKGROUND_SRC="$REPO_ROOT/thin-client-assistant/usb/assets/grub-background.jpg"
    if have_usb_writer_helpers; then
      validate_usb_writer_helpers
      beagle_installer_log_event "bootstrap_reused" "bootstrap" "ok" "$BOOTSTRAP_DIR"
      return 0
    fi
  fi

  CURRENT_STAGE="bootstrap"
  command -v curl >/dev/null 2>&1 || {
    echo "Missing required tool for standalone USB installer: curl" >&2
    exit 1
  }
  command -v tar >/dev/null 2>&1 || {
    echo "Missing required tool for standalone USB installer: tar" >&2
    exit 1
  }

  bootstrap_url="${RELEASE_BOOTSTRAP_URL:-${RELEASE_PAYLOAD_URL:-}}"
  [[ -n "$bootstrap_url" ]] || {
    echo "Standalone USB installer is missing bundled helpers and has no RELEASE_BOOTSTRAP_URL." >&2
    echo "Download the host-provided installer again or export RELEASE_BOOTSTRAP_URL manually." >&2
    exit 1
  }

  BOOTSTRAP_DIR="$(allocate_helper_bootstrap_dir)"
  touch "$BOOTSTRAP_DIR/.beagle-usb-work"
  extracted="$BOOTSTRAP_DIR/extracted"
  mkdir -p "$extracted"
  chmod 0755 "$BOOTSTRAP_DIR" "$extracted"

  payload_name="$(basename "${bootstrap_url%%\?*}")"
  [[ -n "$payload_name" ]] || payload_name="pve-thin-client-usb-bootstrap.tar.gz"
  tarball="$BOOTSTRAP_DIR/$payload_name"
  cache_dir="$BOOTSTRAP_CACHE_DIR"
  if [[ "$payload_name" == *-latest.tar.gz && "$BOOTSTRAP_ALLOW_LATEST_CACHE" != "1" ]]; then
    cache_dir=""
  fi
  echo "Bootstrapping USB installer helpers from $bootstrap_url ..." >&2
  beagle_installer_log_event "bootstrap_download_started" "bootstrap" "running" "$bootstrap_url"
  beagle_usb_fetch "$bootstrap_url" "$tarball" "$cache_dir" || return 1

  tar -xzf "$tarball" -C "$extracted"
  REPO_ROOT="$extracted"
  DIST_DIR="$REPO_ROOT/dist/pve-thin-client-installer"
  ASSET_DIR="$DIST_DIR/live"
  BOOTSTRAPPED_STANDALONE="1"
  GRUB_BACKGROUND_SRC="$REPO_ROOT/thin-client-assistant/usb/assets/grub-background.jpg"
  beagle_installer_log_event "bootstrap_download_completed" "bootstrap" "ok" "$payload_name"

  have_usb_writer_helpers || {
    echo "Bootstrap bundle from $bootstrap_url does not contain the expected USB writer helpers." >&2
    exit 1
  }
  validate_usb_writer_helpers
}

project_version_from_root() {
  if [[ -f "$REPO_ROOT/VERSION" ]]; then
    tr -d ' \n\r' < "$REPO_ROOT/VERSION"
    return 0
  fi

  printf 'dev\n'
}

usage() {
  local media_label="$USB_WRITER_VARIANT"
  cat <<EOF
Usage: $0 [--device /dev/sdX] [--list-devices] [--yes] [--allow-non-usb] [--allow-system-disk]
       [--json] [--dry-run] [--label NAME] [--require-checksums]

Writes a bootable Beagle OS ${media_label} USB stick.
The script can be started as a normal user and escalates to sudo only for the write phase.
EOF
}

rerun_as_root() {
  local sudo_args=()
  if [[ "${EUID}" -eq 0 ]]; then
    return 0
  fi

  if ! command -v sudo >/dev/null 2>&1; then
    echo "sudo is required for USB write operations." >&2
    exit 1
  fi

  [[ -n "$TARGET_DEVICE" ]] && sudo_args+=(--device "$TARGET_DEVICE")
  [[ "$LIST_DEVICES" == "1" ]] && sudo_args+=(--list-devices)
  [[ "$LIST_JSON" == "1" ]] && sudo_args+=(--json)
  [[ "$ASSUME_YES" == "1" ]] && sudo_args+=(--yes)
  [[ "$DRY_RUN" == "1" ]] && sudo_args+=(--dry-run)
  [[ "$REQUIRE_CHECKSUMS" == "1" ]] && sudo_args+=(--require-checksums)
  [[ "$ALLOW_NON_USB_DEVICE" == "1" ]] && sudo_args+=(--allow-non-usb)
  [[ "$ALLOW_SYSTEM_DISK" == "1" ]] && sudo_args+=(--allow-system-disk)
  beagle_installer_log_event "privilege_escalation" "privilege" "running" "re-running through sudo"
  exec sudo \
    USB_LABEL="$USB_LABEL" \
    RELEASE_PAYLOAD_URL="$RELEASE_PAYLOAD_URL" \
    INSTALL_PAYLOAD_URL="$INSTALL_PAYLOAD_URL" \
    RELEASE_BOOTSTRAP_URL="$RELEASE_BOOTSTRAP_URL" \
    RELEASE_ISO_URL="$RELEASE_ISO_URL" \
    BEAGLE_INSTALLER_LOG_URL="$INSTALLER_LOG_URL" \
    BEAGLE_INSTALLER_LOG_TOKEN="$INSTALLER_LOG_TOKEN" \
    BEAGLE_INSTALLER_LOG_SESSION_ID="$INSTALLER_LOG_SESSION_ID" \
    PVE_DCV_SKIP_CONFIRMATION="$SKIP_CONFIRMATION" \
    PVE_DCV_BOOTSTRAP_DIR="$BOOTSTRAP_DIR" \
    PVE_DCV_BOOTSTRAP_CACHE_DIR="$BOOTSTRAP_CACHE_DIR" \
    PVE_DCV_BOOTSTRAP_BASE="${PVE_DCV_BOOTSTRAP_BASE:-}" \
    MIN_DEVICE_BYTES="$MIN_DEVICE_BYTES" \
    PVE_THIN_CLIENT_PRESET_NAME="$PVE_THIN_CLIENT_PRESET_NAME" \
    PVE_THIN_CLIENT_PRESET_B64="$PVE_THIN_CLIENT_PRESET_B64" \
    "$0" "${sudo_args[@]}"
}

require_tool() {
  local tool="$1"
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Missing required tool: $tool" >&2
    exit 1
  fi
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --device)
        TARGET_DEVICE="$2"
        shift 2
        ;;
      --list-devices)
        LIST_DEVICES="1"
        shift
        ;;
      --json)
        LIST_JSON="1"
        shift
        ;;
      --yes|--force)
        ASSUME_YES="1"
        shift
        ;;
      --dry-run)
        DRY_RUN="1"
        shift
        ;;
      --require-checksums)
        REQUIRE_CHECKSUMS="1"
        shift
        ;;
      --label)
        USB_LABEL="$2"
        shift 2
        ;;
      --allow-non-usb)
        ALLOW_NON_USB_DEVICE="1"
        shift
        ;;
      --allow-system-disk)
        ALLOW_SYSTEM_DISK="1"
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        echo "Unknown argument: $1" >&2
        usage
        exit 1
        ;;
    esac
  done
}

list_candidate_devices() {
  lsblk -dn -P -o NAME,SIZE,MODEL,TYPE,RM,TRAN
}

list_candidate_devices_tsv() {
  lsblk -J -d -o NAME,SIZE,MODEL,TYPE,RM,TRAN | python3 -c '
import json
import sys

try:
    payload = json.load(sys.stdin)
except Exception:
    raise SystemExit(1)

separator = "\x1f"

for item in payload.get("blockdevices", []):
    rm = item.get("rm", 0)
    if isinstance(rm, bool):
        rm = "1" if rm else "0"
    else:
        rm = str(rm or "0")

    values = [
        str(item.get("name", "") or ""),
        str(item.get("size", "") or ""),
        str(item.get("model", "") or ""),
        str(item.get("type", "") or ""),
        rm,
        str(item.get("tran", "") or ""),
    ]
    print(separator.join(values))
'
}

print_devices_json() {
  lsblk -J -d -o PATH,SIZE,MODEL,TYPE,RM,TRAN
}

print_devices() {
  local name size model type rm transport

  printf '%-12s %-8s %-32s %-4s %-3s %s\n' "DEVICE" "SIZE" "MODEL" "RM" "USB" "TRANSPORT"
  while IFS=$'\x1f' read -r name size model type rm transport; do
    [[ "$type" == "disk" ]] || continue
    printf '%-12s %-8s %-32s %-4s %-3s %s\n' \
      "/dev/${name}" \
      "${size:-unknown}" \
      "${model:-disk}" \
      "${rm:-0}" \
      "$([[ "${transport:-}" == "usb" ]] && printf 'yes' || printf 'no')" \
      "${transport:-unknown}"
  done < <(list_candidate_devices_tsv)
}

count_usb_candidates() {
  local count=0
  local name size model type rm transport

  while IFS=$'\x1f' read -r name size model type rm transport; do
    [[ "$type" == "disk" ]] || continue
    if [[ "${rm:-0}" == "1" || "${transport:-}" == "usb" ]]; then
      count=$((count + 1))
    fi
  done < <(list_candidate_devices_tsv)
  printf '%s\n' "$count"
}

have_graphical_dialog() {
  [[ -n "${DISPLAY:-}" ]] && command -v zenity >/dev/null 2>&1
}

detect_tty_path() {
  local tty_path="/dev/tty"

  if [[ -r "$tty_path" && -w "$tty_path" ]]; then
    printf '%s\n' "$tty_path"
  fi
}

have_tui_dialog() {
  local tty_path="${1:-}"
  [[ -n "$tty_path" ]] && command -v whiptail >/dev/null 2>&1
}

run_whiptail() {
  local tty_path="$1"
  shift

  whiptail "$@" --output-fd 3 \
    3>&1 \
    1>"$tty_path" \
    2>"$tty_path" \
    <"$tty_path"
}

zenity_env() {
  local zenity_config_dir="$1"

  env \
    HOME="$zenity_config_dir" \
    XDG_CONFIG_HOME="$zenity_config_dir" \
    XDG_CACHE_HOME="$zenity_config_dir/.cache" \
    XDG_DATA_HOME="$zenity_config_dir/.local/share" \
    XDG_RUNTIME_DIR="$zenity_config_dir/runtime" \
    XDG_CURRENT_DESKTOP="" \
    DESKTOP_SESSION="" \
    GSETTINGS_BACKEND=memory \
    GIO_USE_VFS=local \
    GTK_THEME="${PVE_DCV_ZENITY_THEME:-Adwaita}" \
    GTK_PATH="" \
    GTK_RC_FILES=/dev/null \
    GTK2_RC_FILES=/dev/null \
    GTK_USE_PORTAL=0 \
    NO_AT_BRIDGE=1
}

extract_block_device_from_text() {
  local text="$1"
  printf '%s\n' "$text" | grep -Eo '/dev/[[:alnum:]_.+:/-]+' | tail -n1
}

run_zenity() {
  local zenity_config_dir=""
  local zenity_stderr=""
  local output=""
  local status=0

  zenity_config_dir="$(mktemp -d "${TMPDIR:-/tmp}/pve-dcv-zenity.XXXXXX")"
  zenity_stderr="$zenity_config_dir/stderr.log"
  mkdir -p \
    "$zenity_config_dir/gtk-3.0" \
    "$zenity_config_dir/.cache" \
    "$zenity_config_dir/.local/share" \
    "$zenity_config_dir/runtime"
  chmod 0700 "$zenity_config_dir/runtime"

  output="$(zenity_env "$zenity_config_dir" zenity "$@" 2>"$zenity_stderr")" || status=$?

  if [[ "$status" -ne 0 && "$status" -ne 1 ]] && command -v dbus-run-session >/dev/null 2>&1; then
    status=0
    : >"$zenity_stderr"
    output="$(
      DBUS_SESSION_BUS_ADDRESS="" \
      zenity_env "$zenity_config_dir" \
      dbus-run-session -- \
      zenity "$@" 2>"$zenity_stderr"
    )" || status=$?
  fi

  if [[ -n "$output" ]]; then
    printf '%s\n' "$output"
  fi

  if [[ "$status" -ne 0 && "$status" -ne 1 && -s "$zenity_stderr" ]]; then
    cat "$zenity_stderr" >&2
  fi

  rm -rf "$zenity_config_dir"
  return "$status"
}

install_dependencies() {
  local missing=()
  local need_packages="0"
  local tool

  for tool in wipefs parted mkfs.vfat grub-install rsync partprobe udevadm xorriso; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      missing+=("$tool")
      need_packages="1"
    fi
  done

  if [[ ! -d /usr/lib/grub/i386-pc || ! -d /usr/lib/grub/x86_64-efi ]]; then
    need_packages="1"
  fi

  if [[ "$need_packages" != "1" ]]; then
    return 0
  fi

  DEBIAN_FRONTEND=noninteractive apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y \
    dosfstools \
    e2fsprogs \
    parted \
    grub-pc-bin \
    grub-efi-amd64-bin \
    efibootmgr \
    xorriso \
    rsync
}

print_write_plan() {
  usb_writer_print_write_plan
}

CURRENT_STAGE="argument_parse"
parse_args "$@"
if [[ "$LIST_DEVICES" == "1" ]]; then
  CURRENT_STAGE="device_listing"
  beagle_installer_log_event "device_listing_started" "$CURRENT_STAGE" "running" "listing candidate USB devices"
  if [[ "$LIST_JSON" == "1" ]]; then
    print_devices_json
  else
    print_devices
  fi
  beagle_installer_log_event "device_listing_completed" "$CURRENT_STAGE" "ok" "candidate USB devices listed"
  exit 0
fi
if [[ "$USB_WRITER_VARIANT" == live && -z "$PVE_THIN_CLIENT_PRESET_B64" ]]; then
  echo "Live USB requires a VM profile. Download Live USB from the selected VM in the Beagle dashboard." >&2
  exit 1
fi

bootstrap_usb_writer_helpers
PROJECT_VERSION="$(project_version_from_root)"

usb_manifest_helper() {
  printf '%s\n' "$REPO_ROOT/$USB_MANIFEST_HELPER_RELATIVE"
}

usb_writer_sources_helper() {
  printf '%s\n' "$REPO_ROOT/$USB_WRITER_SOURCES_HELPER_RELATIVE"
}

usb_writer_bootstrap_helper() {
  printf '%s\n' "$REPO_ROOT/$USB_WRITER_BOOTSTRAP_HELPER_RELATIVE"
}

usb_writer_write_stage_helper() {
  printf '%s\n' "$REPO_ROOT/$USB_WRITER_WRITE_STAGE_HELPER_RELATIVE"
}

usb_writer_device_selection_helper() {
  printf '%s\n' "$REPO_ROOT/$USB_WRITER_DEVICE_SELECTION_HELPER_RELATIVE"
}

# shellcheck source=./usb_writer_sources.sh
source "$(usb_writer_sources_helper)"
# shellcheck source=./usb_writer_bootstrap.sh
source "$(usb_writer_bootstrap_helper)"
# shellcheck source=./usb_writer_write_stage.sh
source "$(usb_writer_write_stage_helper)"
# shellcheck source=./usb_writer_device_selection.sh
source "$(usb_writer_device_selection_helper)"

beagle_installer_log_event "arguments_parsed" "argument_parse" "ok" "arguments parsed"
require_tool lsblk
if [[ -z "$TARGET_DEVICE" ]]; then
  CURRENT_STAGE="device_selection"
  TARGET_DEVICE="$(choose_device)"
fi
if [[ "$SKIP_CONFIRMATION" != "1" ]]; then
  CURRENT_STAGE="device_confirmation"
  confirm_device_selection
  SKIP_CONFIRMATION="1"
fi
CURRENT_STAGE="privilege"
rerun_as_root
CURRENT_STAGE="device_validation"
confirm_device
beagle_installer_log_event "device_confirmed" "$CURRENT_STAGE" "ok" "$TARGET_DEVICE"
CURRENT_STAGE="bootstrap"
bootstrap_repo_root
CURRENT_STAGE="dependencies"
install_dependencies
beagle_installer_log_event "dependencies_ready" "$CURRENT_STAGE" "ok" "required USB writer dependencies are present"
CURRENT_STAGE="asset_download"
ensure_live_assets
validate_live_assets
echo "Downloads completed. Writing Beagle OS installer USB to $TARGET_DEVICE ..."
beagle_installer_log_event "assets_ready" "$CURRENT_STAGE" "ok" "installer assets are ready"
CURRENT_STAGE="usb_write"
write_usb
beagle_installer_log_event "usb_write_completed" "$CURRENT_STAGE" "ok" "$TARGET_DEVICE"
echo "USB stick completed: $TARGET_DEVICE"
echo "USB installer media prepared on $TARGET_DEVICE"
