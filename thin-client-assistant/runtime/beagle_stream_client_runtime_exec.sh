#!/usr/bin/env bash

SCRIPT_DIR="${RUNTIME_SCRIPT_DIR:-/usr/local/lib/pve-thin-client/runtime}"
BEAGLE_STREAM_CLIENT_RUNTIME_ENVIRONMENT_SH="${BEAGLE_STREAM_CLIENT_RUNTIME_ENVIRONMENT_SH:-$SCRIPT_DIR/beagle_stream_client_runtime_environment.sh}"
BEAGLE_STREAM_CLIENT_STREAM_PROFILE_SH="${BEAGLE_STREAM_CLIENT_STREAM_PROFILE_SH:-$SCRIPT_DIR/beagle_stream_client_stream_profile.sh}"
# shellcheck disable=SC1090
source "$BEAGLE_STREAM_CLIENT_RUNTIME_ENVIRONMENT_SH"
# shellcheck disable=SC1090
source "$BEAGLE_STREAM_CLIENT_STREAM_PROFILE_SH"

beagle_stream_client_bin() {
  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BIN:-}" == "" ]] && beagle_stream_hostless_enabled; then
    printf '%s\n' "beagle-stream"
    return 0
  fi

  printf '%s\n' "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BIN:-beagle-stream-client}"
}

beagle_stream_client_app() {
  render_template "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_APP:-Desktop}"
}

# shellcheck disable=SC1090
source "$SCRIPT_DIR/beagle_stream_client_enrollment.sh"

# Track status transitions emitted by the native receiver. The calling launcher
# owns video_since, poor_since and restart_reason for one attempt and keeps the file open at
# its current offset so a long session never reprocesses its old log.
beagle_stream_read_status() {
  local fd="$1" now="$2" line
  while IFS= read -r line <&"$fd"; do
    case "${line,,}" in
      *"connection terminated"*|*"error code: -1"*) restart_reason="connection-terminated" ;;
      *"qt critical: failed to connect to "*) restart_reason="stream-host-unreachable" ;;
      *"server certificate mismatch"*|*'"applist" request failed'*|*"failed to find application"*|*"failed to load application"*|*"not been paired"*|*"open moonlight to pair"*|*"unauthorized"*|*"not paired"*) restart_reason="applist-or-pairing" ;;
      *"failed to initialize video capture/encoding"*|*"host returned error:"*"error 503"*) restart_reason="server-capture-unavailable" ;;
      *"received first video packet after "*" ms"*) video_since="$now" ;;
      *"connection status update: 1"*) (( poor_since >= 0 )) || poor_since="$now" ;;
      *"connection status update: 0"*)
        if (( poor_since >= 0 && ${video_since:--1} >= 0 )); then video_since="$now"; fi
        poor_since=-1
        ;;
    esac
  done
  return 0
}

# A running process or negotiated video format alone is not a successful
# session. Give a recovered desktop a fresh budget only after a minute of
# received video without a loss warning or a pending restart.
beagle_stream_retry_window_recovered() {
  local now="$1"
  [[ -z "$restart_reason" ]] && (( video_since >= 0 && poor_since < 0 && now - video_since >= 60 ))
}

# After a forced restart (ENet/control-channel disconnect), poll the Sunshine HTTP
# endpoint until it accepts connections or the timeout expires. This prevents
# "Connection refused (Error 1)" on restart attempt 2 caused by Sunshine briefly
# being unavailable while cleaning up the previous session or restarting.
wait_for_stream_server_ready() {
  local host port target max_wait started remaining timeout
  host="${1:-}"
  port="${2:-}"
  max_wait="${3:-15}"
  if [[ -z "$host" ]]; then
    host="$(beagle_stream_client_connect_host 2>/dev/null || true)"
  fi
  if [[ -z "$port" ]]; then
    port="$(beagle_stream_client_port 2>/dev/null || true)"
  fi
  [[ -n "$host" && -n "$port" ]] || return 0
  if [[ "$host" == *:* && "$host" != \[*\] ]]; then host="[$host]"; fi
  target="http://${host}:${port}/serverinfo"
  started=$SECONDS
  while (( (remaining = max_wait - (SECONDS - started)) > 0 )); do
    timeout=$((remaining < 3 ? remaining : 3))
    if curl -fsS --connect-timeout 2 --max-time "$timeout" "$target" >/dev/null 2>&1; then
      beagle_log_event "beagle-stream-client.server-ready" "host=${host} port=${port} wait=$((SECONDS - started))s"
      return 0
    fi
    remaining=$((max_wait - (SECONDS - started)))
    (( remaining > 0 )) && sleep "$((remaining < 2 ? remaining : 2))"
  done
  beagle_log_event "beagle-stream-client.server-ready-timeout" "host=${host} port=${port} wait=$((SECONDS - started))s"
  return 1
}

# Re-read the lease on every probe. During a live move the destination may
# become authoritative while the old server is already unreachable. Update
# the launcher's host, connect_host and port together, in this shell.
wait_for_brokered_stream_return() {
  local started=$SECONDS limit="${1:-90}" remaining status ready=1 visible=0
  while (( (remaining = limit - (SECONDS - started)) > 0 )); do
    if (( !visible && SECONDS - started >= 4 )); then
      beagle_stream_startup_status_start
      beagle_stream_startup_status_step "10" "Verbindung unterbrochen" "Ihr Desktop wird automatisch wieder verbunden, sobald er erreichbar ist."
      visible=1
    fi
    status=0
    refresh_beagle_stream_client_broker_route || status=$?
    if (( status == 0 )); then
      host="$(beagle_stream_client_host)"
      connect_host="$(beagle_stream_client_connect_host)"
      port="$(beagle_stream_client_port)"
      remaining=$((limit - (SECONDS - started)))
      (( remaining > 0 )) || break
      if wait_for_stream_server_ready "${connect_host:-$host}" "$port" "$((remaining < 2 ? remaining : 2))"; then
        beagle_log_event "beagle-stream-client.session-broker" "route=reconnected host=$host port=$port current_node=${PVE_THIN_CLIENT_SESSION_CURRENT_NODE:-unknown}"
        ready=0
        break
      fi
    else
      case "${BEAGLE_STREAM_CLIENT_SESSION_HTTP_STATUS:-}" in
        000|408|409|423|425|429|5??) ;; # No route yet, including a handoff in progress.
        *) break ;;
      esac
    fi
    remaining=$((limit - (SECONDS - started)))
    (( remaining > 0 )) && sleep "$((remaining < 2 ? remaining : 2))"
  done
  if (( visible )); then beagle_stream_startup_status_stop; fi
  if (( ready != 0 )); then
    beagle_log_event "beagle-stream-client.session-broker" "route=unconfirmed status=${BEAGLE_STREAM_CLIENT_SESSION_HTTP_STATUS:-none}"
  fi
  return "$ready"
}

beagle_stream_congestion_bitrate() {
  local current="$1" reduced
  [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY:-1}" == 1 ]] || return 1
  [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-auto}" == auto ]] || return 1
  case "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET:-auto}" in
    adaptive|auto) ;;
    *) return 1 ;;
  esac
  [[ "$current" =~ ^[1-9][0-9]*$ && "$current" -gt 2000 ]] || return 1
  if (( current <= 2500 )); then
    # Reserve the lowest tier for congestion that persists at the previous floor.
    reduced=2000
  else
    reduced=$((current * 3 / 8))
    (( reduced >= 2500 )) || reduced=2500
  fi
  printf '%s\n' "$reduced"
}

build_stream_args() {
  local resolution fps bitrate packet_size codec decoder audio_config app host connect_host port target frame_pacing vsync
  local -n out_ref="$1"

  # All arguments in this attempt use the same measurement. Keep the requested
  # settings intact so a reconnect can measure again after the cache expires.
  local BEAGLE_STREAM_AUTO_PROFILE_APPLIED=0 BEAGLE_STREAM_LINK_SAFETY_APPLIED=0
  local PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION:-}"
  local PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS:-}"
  local PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE:-}"
  local PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE:-}"
  local PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING:-}"
  local PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC:-}"

  host="$(beagle_stream_client_host)"
  connect_host="$(beagle_stream_client_connect_host)"
  port="$(beagle_stream_client_port)"
  app="$(beagle_stream_client_app)"
  beagle_stream_ensure_auto_profile
  resolution="$(beagle_stream_client_resolution)"
  fps="$(beagle_stream_client_fps)"
  bitrate="$(beagle_stream_client_bitrate)"
  if [[ "${congestion_cap:-0}" =~ ^[1-9][0-9]*$ && "$bitrate" =~ ^[0-9]+$ && "$bitrate" -gt "$congestion_cap" ]]; then
    bitrate="$congestion_cap"
  fi
  stream_attempt_bitrate="$bitrate"
  packet_size="$(beagle_stream_client_packet_size)"
  codec="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_CODEC:-H.264}"
  decoder="$(beagle_stream_client_video_decoder)"
  audio_config="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG:-stereo}"
  frame_pacing="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING:-}"
  vsync="${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC:-}"

  if beagle_stream_hostless_enabled; then
    if [[ -n "${connect_host:-$host}" ]]; then
      target="$(format_beagle_stream_client_target "${connect_host:-$host}" "$port")"
      out_ref=("$(beagle_stream_client_bin)" stream "$target" "$app")
    else
      out_ref=("$(beagle_stream_client_bin)" stream "$app")
    fi
  else
    target="$(format_beagle_stream_client_target "${connect_host:-$host}" "$port")"
    out_ref=("$(beagle_stream_client_bin)" stream "$target" "$app")
  fi

  case "$resolution" in
    720|1080|1440|4K)
      out_ref+=("--$resolution")
      ;;
    *x*)
      out_ref+=(--resolution "$resolution")
      ;;
  esac

  [[ -n "$fps" ]] && out_ref+=(--fps "$fps")
  [[ -n "$bitrate" ]] && out_ref+=(--bitrate "$bitrate")
  [[ -n "$packet_size" ]] && out_ref+=(--packet-size "$packet_size")
  [[ -n "$codec" ]] && out_ref+=(--video-codec "$codec")
  [[ -n "$decoder" ]] && out_ref+=(--video-decoder "$decoder")
  [[ -n "$audio_config" ]] && out_ref+=(--audio-config "$audio_config")
  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUDIO_ON_HOST:-0}" == "1" ]]; then
    out_ref+=(--audio-on-host)
  fi

  if beagle_stream_hostless_enabled; then
    out_ref+=(--display-mode "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_DISPLAY_MODE:-windowed}")
  else
    out_ref+=(--display-mode "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_DISPLAY_MODE:-windowed}")
  fi
  out_ref+=(--keep-awake --capture-system-keys always --no-hdr --no-yuv444)

  if [[ "$frame_pacing" == "1" ]]; then
    out_ref+=(--frame-pacing)
  else
    out_ref+=(--no-frame-pacing)
  fi

  if [[ "$vsync" == "1" ]]; then
    out_ref+=(--vsync)
  else
    out_ref+=(--no-vsync)
  fi

  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_ABSOLUTE_MOUSE:-1}" == "1" ]]; then
    out_ref+=(--absolute-mouse)
  else
    out_ref+=(--no-absolute-mouse)
  fi
  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_QUIT_AFTER:-0}" == "1" ]]; then
    out_ref+=(--quit-after)
  fi
}
