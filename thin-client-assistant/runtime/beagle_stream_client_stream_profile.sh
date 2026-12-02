#!/usr/bin/env bash

beagle_stream_profile_override_env() {
  if [[ -n "${BEAGLE_STREAM_PROFILE_OVERRIDE_ENV:-}" ]]; then
    printf '%s\n' "$BEAGLE_STREAM_PROFILE_OVERRIDE_ENV"
    return 0
  fi
  if declare -F beagle_state_dir >/dev/null 2>&1; then
    printf '%s/stream-profile.env\n' "$(beagle_state_dir)"
    return 0
  fi
  printf '%s\n' "/var/lib/beagle-os/stream-profile.env"
}

BEAGLE_STREAM_PROFILE_OVERRIDE_ENV="$(beagle_stream_profile_override_env)"
if [[ -r "$BEAGLE_STREAM_PROFILE_OVERRIDE_ENV" ]]; then
  # shellcheck disable=SC1090
  source "$BEAGLE_STREAM_PROFILE_OVERRIDE_ENV"
fi

# The local display preference survives manager check-ins and A/B updates.
beagle_stream_local_file="${BEAGLE_NETBRIDGE_STREAM_PROFILE_FILE:-}"
if [[ -z "$beagle_stream_local_file" ]]; then
  beagle_stream_local_dir="/run/live/medium/pve-thin-client/state"
  [[ -d "$beagle_stream_local_dir" ]] || beagle_stream_local_dir="$(dirname "$BEAGLE_STREAM_PROFILE_OVERRIDE_ENV")"
  beagle_stream_local_file="$beagle_stream_local_dir/stream-local-profile.env"
fi
if [[ -r "$beagle_stream_local_file" ]]; then
  # shellcheck disable=SC1090
  source "$beagle_stream_local_file"
fi

beagle_stream_client_video_decoder() {
  local configured
  configured="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_DECODER:-auto}"

  if [[ "$configured" == "auto" ]]; then
    # Hardware decode (VAAPI/VDPAU/Vulkan) requires /dev/dri/renderD128 (render node).
    # card0 is the KMS display node only; without renderD128 there is no working
    # hardware video decoder, so force software to avoid the blocking warning dialog.
    if [[ ! -e /dev/dri/renderD128 ]]; then
      printf 'software\n'
      return 0
    fi
    # renderD128 exists but is not accessible
    if [[ ! -r /dev/dri/renderD128 || ! -w /dev/dri/renderD128 ]]; then
      printf 'software\n'
      return 0
    fi
  fi

  printf '%s\n' "$configured"
}

beagle_stream_auto_profile_state_file() {
  if [[ -n "${BEAGLE_STREAM_AUTO_PROFILE_ENV:-}" ]]; then
    printf '%s\n' "$BEAGLE_STREAM_AUTO_PROFILE_ENV"
    return 0
  fi
  local state_dir="/var/lib/beagle-os"
  if declare -F beagle_state_dir >/dev/null 2>&1; then
    state_dir="$(beagle_state_dir)"
  fi
  if [[ ! -w "$state_dir" && -d "${XDG_RUNTIME_DIR:-/run/user/$UID}" ]]; then
    state_dir="${XDG_RUNTIME_DIR:-/run/user/$UID}"
  fi
  printf '%s/stream-auto-profile.env\n' "$state_dir"
}

beagle_stream_load_measurement() {
  local key value field
  while IFS='=' read -r key value; do
    [[ "$key" == PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_* ]] || continue
    field="${key#PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_}"
    case "$field" in
      BUCKET|TARGET|LINK_MBPS|PACKET_LOSS|RTT_AVG_MS|RTT_MAX_MS|CHECKED_AT)
        printf -v "$key" '%s' "$value"
        ;;
    esac
  done < "$1"
}

beagle_stream_route_device_for_host() {
  local target route
  target="${1:-}"
  [[ -n "$target" ]] || return 1
  route="$(ip route get "$target" 2>/dev/null | head -n 1 || true)"
  awk '{for (idx = 1; idx <= NF; idx++) if ($idx == "dev") {print $(idx + 1); exit}}' <<<"$route"
}

beagle_stream_route_link_mbps() {
  local target dev speed
  target="${1:-}"
  dev="$(beagle_stream_route_device_for_host "$target" 2>/dev/null || true)"
  [[ -n "$dev" && -r "/sys/class/net/$dev/speed" ]] || {
    printf '%s\n' "0"
    return 0
  }
  speed="$(cat "/sys/class/net/$dev/speed" 2>/dev/null || true)"
  [[ "$speed" =~ ^[0-9]+$ ]] || speed=0
  printf '%s\n' "$speed"
}

beagle_stream_effective_link_mbps() {
  local target link_mbps dev route default_dev speed
  target="${1:-}"
  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS:-}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS"
    return 0
  fi

  link_mbps="$(beagle_stream_route_link_mbps "$target" 2>/dev/null || printf '0')"
  if [[ "$link_mbps" =~ ^[0-9]+$ && "$link_mbps" -gt 0 ]]; then
    printf '%s\n' "$link_mbps"
    return 0
  fi

  dev="$(beagle_stream_route_device_for_host "$target" 2>/dev/null || true)"
  [[ "$dev" == wg* ]] || {
    printf '%s\n' "${link_mbps:-0}"
    return 0
  }

  route="$(ip route get 1.1.1.1 2>/dev/null | head -n 1 || true)"
  default_dev="$(awk '{for (idx = 1; idx <= NF; idx++) if ($idx == "dev") {print $(idx + 1); exit}}' <<<"$route")"
  if [[ -n "$default_dev" && -r "/sys/class/net/$default_dev/speed" ]]; then
    speed="$(cat "/sys/class/net/$default_dev/speed" 2>/dev/null || true)"
    [[ "$speed" =~ ^[0-9]+$ ]] || speed=0
    printf '%s\n' "$speed"
    return 0
  fi

  printf '%s\n' "${link_mbps:-0}"
}

beagle_stream_ping_stats() {
  local target output transmitted received loss avg max ping_count ping_timeout ping_cap
  target="${1:-}"
  [[ -n "$target" ]] || return 1
  if ! command -v ping >/dev/null 2>&1; then
    return 1
  fi

  ping_count="${PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_PING_COUNT:-3}"
  ping_timeout="${PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_PING_TIMEOUT:-1}"
  ping_cap="${PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_PING_CAP:-4}"

  if command -v timeout >/dev/null 2>&1; then
    output="$(LC_ALL=C timeout --preserve-status "${ping_cap}" ping -n -c "${ping_count}" -W "${ping_timeout}" "$target" 2>/dev/null || true)"
  else
    output="$(LC_ALL=C ping -n -c "${ping_count}" -W "${ping_timeout}" "$target" 2>/dev/null || true)"
  fi
  transmitted="$(awk '/packets transmitted/ {print $1; exit}' <<<"$output")"
  received="$(awk '/packets transmitted/ {print $4; exit}' <<<"$output")"
  loss="$(awk -F', ' '/packet loss/ {for (idx = 1; idx <= NF; idx++) if ($idx ~ /packet loss/) {gsub(/% packet loss/, "", $idx); print int($idx); exit}}' <<<"$output")"
  avg="$(awk -F'=' '/rtt min\/avg\/max|round-trip min\/avg\/max/ {split($2, values, "/"); print int(values[2] + 0.5); exit}' <<<"$output")"
  max="$(awk -F'=' '/rtt min\/avg\/max|round-trip min\/avg\/max/ {split($2, values, "/"); print int(values[3] + 0.5); exit}' <<<"$output")"
  [[ "$transmitted" =~ ^[0-9]+$ ]] || transmitted=0
  [[ "$received" =~ ^[0-9]+$ ]] || received=0
  [[ "$loss" =~ ^[0-9]+$ ]] || loss=100
  [[ "$avg" =~ ^[0-9]+$ ]] || avg=999
  [[ "$max" =~ ^[0-9]+$ ]] || max=999
  printf '%s %s %s %s %s\n' "$transmitted" "$received" "$loss" "$avg" "$max"
}

beagle_stream_service_reachable() {
  local target="$1" port
  port="$(beagle_stream_client_port 2>/dev/null)" || return 1
  [[ "$port" =~ ^[0-9]+$ && "$port" -gt 0 && "$port" -le 65535 ]] || return 1
  # The configured control port can be available even when ICMP is filtered.
  # A successful connection only establishes reachability, not video bandwidth.
  timeout 2 python3 - "$target" "$port" <<'PYTHON'
import socket
import sys

try:
    with socket.create_connection((sys.argv[1].strip("[]"), int(sys.argv[2])), timeout=1):
        pass
except OSError:
    sys.exit(1)
PYTHON
}

beagle_stream_auto_quality_bucket() {
  local loss avg max link_mbps jitter
  loss="${1:-100}"
  avg="${2:-999}"
  max="${3:-999}"
  link_mbps="${4:-0}"

  # Distance raises the baseline RTT without necessarily reducing throughput.
  # Use delay variation and loss for the stronger quality reductions.
  jitter=$((max > avg ? max - avg : 0))
  if (( loss >= 15 || jitter >= 100 || (link_mbps > 0 && link_mbps < 15) )); then
    printf '%s\n' "survival"
  elif (( loss >= 5 || jitter >= 50 || (link_mbps > 0 && link_mbps < 40) )); then
    printf '%s\n' "low"
  elif (( link_mbps >= 40 && link_mbps < 120 )); then
    printf '%s\n' "fast-ethernet"
  elif (( loss >= 2 || avg >= 80 || jitter >= 30 )); then
    printf '%s\n' "medium"
  elif (( loss >= 1 || avg >= 28 || jitter >= 15 )); then
    printf '%s\n' "high"
  else
    printf '%s\n' "ultra"
  fi
}

beagle_stream_auto_profile_for_bucket() {
  local bucket detected_resolution
  bucket="${1:-medium}"
  detected_resolution="$(local_display_resolution 2>/dev/null || true)"
  case "$bucket" in
    ultra)
      printf 'resolution=%s\nfps=60\nbitrate=45000\npacket_size=1392\nframe_pacing=0\nvsync=0\n' "${detected_resolution:-1920x1080}"
      ;;
    high)
      printf 'resolution=%s\nfps=60\nbitrate=32000\npacket_size=1360\nframe_pacing=0\nvsync=0\n' "${detected_resolution:-1920x1080}"
      ;;
    medium)
      printf 'resolution=1920x1080\nfps=45\nbitrate=22000\npacket_size=1280\nframe_pacing=1\nvsync=0\n'
      ;;
    unmeasured)
      printf 'resolution=1920x1080\nfps=30\nbitrate=8000\npacket_size=1152\nframe_pacing=1\nvsync=0\n'
      ;;
    fast-ethernet)
      printf 'resolution=1920x1080\nfps=30\nbitrate=16000\npacket_size=1152\nframe_pacing=1\nvsync=0\n'
      ;;
    low)
      printf 'resolution=1280x720\nfps=30\nbitrate=10000\npacket_size=1200\nframe_pacing=1\nvsync=0\n'
      ;;
    *)
      printf 'resolution=1280x720\nfps=24\nbitrate=3000\npacket_size=1100\nframe_pacing=1\nvsync=0\n'
      ;;
  esac
}

beagle_stream_detect_auto_profile() {
  local target stats transmitted received loss avg max link_mbps bucket state_file now state_dir temporary
  target="${1:-}"
  [[ -n "$target" ]] || return 1

  stats="$(beagle_stream_ping_stats "$target" 2>/dev/null || true)"
  read -r transmitted received loss avg max <<<"${stats:-0 0 100 999 999}"
  link_mbps="$(beagle_stream_effective_link_mbps "$target" 2>/dev/null || printf '0')"
  bucket="$(beagle_stream_auto_quality_bucket "$loss" "$avg" "$max" "$link_mbps")"
  if (( received == 0 && (link_mbps == 0 || link_mbps >= 15) )) && beagle_stream_service_reachable "$target" 2>/dev/null; then
    bucket=unmeasured
  fi
  now="$(date -Iseconds 2>/dev/null || date)"

  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET="$bucket"
  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_TARGET="$target"
  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_LINK_MBPS="$link_mbps"
  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_PACKET_LOSS="$loss"
  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_RTT_AVG_MS="$avg"
  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_RTT_MAX_MS="$max"
  PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_CHECKED_AT="$now"

  state_file="$(beagle_stream_auto_profile_state_file)"
  state_dir="${state_file%/*}"
  mkdir -p "$state_dir" 2>/dev/null || true
  if temporary="$(mktemp "${state_file}.XXXXXXXX" 2>/dev/null)"; then
    {
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET=%s\n' "$bucket"
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_TARGET=%s\n' "$target"
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_LINK_MBPS=%s\n' "$link_mbps"
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_PACKET_LOSS=%s\n' "$loss"
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_RTT_AVG_MS=%s\n' "$avg"
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_RTT_MAX_MS=%s\n' "$max"
      printf 'PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_CHECKED_AT=%s\n' "$now"
    } >"$temporary" && mv -f -- "$temporary" "$state_file" || rm -f -- "$temporary"
  fi

  beagle_stream_auto_profile_for_bucket "$bucket"
}

beagle_stream_apply_auto_profile() {
  local target profile="" line key value state_file reuse_seconds now_seconds state_mtime state_age profile_from_cache
  [[ "${BEAGLE_STREAM_AUTO_PROFILE_APPLIED:-0}" == "1" ]] && return 0
  BEAGLE_STREAM_AUTO_PROFILE_APPLIED=1

  [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY:-1}" == "1" ]] || return 0
  case "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET:-auto}" in
    auto|adaptive|""|balanced|production|live_smooth) ;;
    *) return 0 ;;
  esac

  target="$(beagle_stream_client_connect_host 2>/dev/null || true)"
  [[ -n "$target" ]] || target="$(beagle_stream_client_host 2>/dev/null || true)"
  [[ -n "$target" ]] || return 0

  state_file="$(beagle_stream_auto_profile_state_file)"
  reuse_seconds="${PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_REUSE_SECONDS:-300}"
  profile_from_cache=0
  if [[ "$reuse_seconds" =~ ^[0-9]+$ && "$reuse_seconds" -gt 0 && -r "$state_file" ]]; then
    beagle_stream_load_measurement "$state_file"
    if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_TARGET:-}" == "$target" ]]; then
      now_seconds="$(date +%s 2>/dev/null || printf '0')"
      state_mtime="$(stat -c %Y "$state_file" 2>/dev/null || printf '0')"
      if [[ "$now_seconds" =~ ^[0-9]+$ && "$state_mtime" =~ ^[0-9]+$ && "$now_seconds" -ge "$state_mtime" ]]; then
        state_age="$((now_seconds - state_mtime))"
        if [[ "$state_age" -le "$reuse_seconds" && -n "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET:-}" ]]; then
          profile="$(beagle_stream_auto_profile_for_bucket "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET" 2>/dev/null || true)"
          profile_from_cache=1
        fi
      fi
    fi
  fi

  if [[ -z "$profile" ]]; then
    profile="$(beagle_stream_detect_auto_profile "$target" 2>/dev/null || true)"
  fi
  [[ -n "$profile" ]] || return 0
  if [[ -r "$state_file" ]]; then
    beagle_stream_load_measurement "$state_file"
  fi
  while IFS='=' read -r key value; do
    case "$key" in
      resolution)
        [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION:-auto}" == "auto" || -z "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION:-}" ]] && PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION="$value"
        ;;
      fps)
        if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS:-auto}" == auto ]] || [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS:-}" =~ ^[0-9]+$ && "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS}" -gt "$value" ]]; then
          PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS="$value"
        fi
        ;;
      bitrate)
        if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-auto}" == auto ]] || [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-}" =~ ^[0-9]+$ && "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE}" -gt "$value" ]]; then
          PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE="$value"
        fi
        ;;
      packet_size)
        if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE:-auto}" == auto ]] || [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE:-}" =~ ^[0-9]+$ && "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE}" -gt "$value" ]]; then
          PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE="$value"
        fi
        ;;
      frame_pacing)
        [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING:-auto}" == "auto" || -z "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING:-}" ]] && PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING="$value"
        ;;
      vsync)
        [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC:-auto}" == "auto" || -z "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC:-}" ]] && PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC="$value"
        ;;
    esac
  done <<<"$profile"

  if [[ "$profile_from_cache" != "1" || "${PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_LOG_CACHED:-0}" == "1" ]] && declare -F beagle_log_event >/dev/null 2>&1; then
    beagle_log_event "beagle-stream-client.auto-quality" "target=${target} bucket=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET:-unknown} resolution=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION:-auto} fps=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS:-auto} bitrate=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-auto}"
  fi
}

beagle_stream_apply_link_safety_profile() {
  local target link_mbps fps bitrate packet_size max_fps max_bitrate max_packet_size
  [[ "${BEAGLE_STREAM_LINK_SAFETY_APPLIED:-0}" == "1" ]] && return 0
  BEAGLE_STREAM_LINK_SAFETY_APPLIED=1

  [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_SAFETY:-1}" == "1" ]] || return 0

  target="$(beagle_stream_client_connect_host 2>/dev/null || true)"
  [[ -n "$target" ]] || target="$(beagle_stream_client_host 2>/dev/null || true)"
  [[ -n "$target" ]] || return 0

  link_mbps="$(beagle_stream_effective_link_mbps "$target" 2>/dev/null || printf '0')"
  [[ "$link_mbps" =~ ^[0-9]+$ && "$link_mbps" -gt 0 && "$link_mbps" -lt 120 ]] || return 0

  fps="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS:-60}"
  bitrate="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-32000}"
  packet_size="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE:-auto}"

  # A negotiated 100 Mbit/s Ethernet link can carry the Full HD desktop
  # profile. Keep headroom for the tunnel, audio and other household traffic.
  if (( link_mbps >= 80 )) && [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET:-auto}" =~ ^(smooth|lan-ultra)$ ]]; then
    # Explicit motion profiles can use up to 40% of a Fast Ethernet link.
    max_fps=60
    max_bitrate=$((link_mbps * 400))
    max_packet_size=1152
  elif (( link_mbps >= 40 )); then
    max_fps=30
    max_bitrate=16000
    max_packet_size=1152
  elif (( link_mbps >= 15 )); then
    max_fps=30
    max_bitrate=10000
    max_packet_size=1152
  else
    max_fps=24
    max_bitrate=3000
    max_packet_size=1100
  fi
  if [[ "$fps" == auto ]] || [[ "$fps" =~ ^[0-9]+$ && "$fps" -gt "$max_fps" ]]; then
    PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS="$max_fps"
  fi
  if [[ "$bitrate" == auto ]] || [[ "$bitrate" =~ ^[0-9]+$ && "$bitrate" -gt "$max_bitrate" ]]; then
    PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE="$max_bitrate"
  fi
  if [[ "$packet_size" == "auto" || -z "$packet_size" || ( "$packet_size" =~ ^[0-9]+$ && "$packet_size" -gt "$max_packet_size" ) ]]; then
    PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE="$max_packet_size"
  fi
  [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING:-auto}" == "auto" || -z "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING:-}" ]] && PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING=1
  [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC:-auto}" == "auto" || -z "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC:-}" ]] && PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC=0

  if declare -F beagle_log_event >/dev/null 2>&1; then
    beagle_log_event "beagle-stream-client.link-safety" "target=${target} link_mbps=${link_mbps} fps=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS} bitrate=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE}"
  fi
}

beagle_stream_ensure_auto_profile() {
  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY:-1}" == "1" ]]; then
    beagle_stream_apply_auto_profile || true
  fi
  beagle_stream_apply_link_safety_profile || true
}

record_decoder_choice() {
  local decoder="$1"
  beagle_log_event "beagle-stream-client.decoder" "decoder=${decoder} codec=${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_CODEC:-auto}"
}

local_display_resolution() {
  if command -v xrandr >/dev/null 2>&1; then
    xrandr --query 2>/dev/null | awk '
      / connected primary / {
        for (i = 1; i <= NF; i++) {
          if ($i ~ /^[0-9]+x[0-9]+\+/) {
            split($i, parts, "+")
            print parts[1]
            exit
          }
        }
      }
      / connected / {
        for (i = 1; i <= NF; i++) {
          if ($i ~ /^[0-9]+x[0-9]+\+/) {
            split($i, parts, "+")
            print parts[1]
            exit
          }
        }
      }
      /^Screen [0-9]+:/ {
        if (match($0, /current [0-9]+ x [0-9]+/)) {
          value = substr($0, RSTART + 8, RLENGTH - 8)
          gsub(/ /, "", value)
          print value
          exit
        }
      }
    '
  fi
}

beagle_stream_client_resolution() {
  local configured detected
  beagle_stream_ensure_auto_profile
  configured="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION:-auto}"

  if [[ "$configured" == "auto" ]] && beagle_stream_hostless_enabled; then
    printf '%s\n' "1920x1080"
    return 0
  fi

  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_RESOLUTION:-1}" == "1" ]]; then
    detected="$(local_display_resolution 2>/dev/null || true)"
    case "$configured" in
      ""|auto|native)
        if [[ -n "$detected" ]]; then
          printf '%s\n' "$detected"
          return 0
        fi
        ;;
      720|1080|1440|4K)
        if [[ -n "$detected" && "$detected" != "1024x768" ]]; then
          printf '%s\n' "$detected"
          return 0
        fi
        ;;
    esac
  fi

  printf '%s\n' "$configured"
}

beagle_stream_client_fps() {
  local configured
  beagle_stream_ensure_auto_profile
  configured="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS:-60}"

  printf '%s\n' "$configured"
}

beagle_stream_client_bitrate() {
  local configured
  beagle_stream_ensure_auto_profile
  configured="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-32000}"

  printf '%s\n' "$configured"
}

beagle_stream_client_packet_size() {
  local configured
  beagle_stream_ensure_auto_profile
  configured="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE:-}"

  if [[ "$configured" == "auto" ]]; then
    configured=""
  fi

  if [[ -n "$configured" ]]; then
    printf '%s\n' "$configured"
    return 0
  fi

  if beagle_stream_hostless_enabled; then
    # Leave packet size unset to use the client default transport behavior.
    printf '%s\n' ""
    return 0
  fi

  printf '%s\n' ""
}
