#!/usr/bin/env bash
# Run as root on Linux. All traffic and traffic control stay in a new network namespace.
set -euo pipefail

profile="$(cd "$(dirname "$0")/.." && pwd)/thin-client-assistant/runtime/beagle_stream_client_stream_profile.sh"
unshare --net -- bash -seu -- "$profile" <<'CASES'
export BEAGLE_STREAM_PROFILE_OVERRIDE_ENV=/dev/null
source "$1"
ip link set lo up
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export BEAGLE_STREAM_AUTO_PROFILE_ENV="$scratch/measured.env"
export PVE_THIN_CLIENT_BEAGLE_STREAM_AUTO_QUALITY_PING_COUNT=3
local_display_resolution() { echo 1920x1080; }

run_case() {
  local name=$1 expected=$2 link=$3
  shift 3
  tc qdisc replace dev lo root netem "$@"
  export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS=$link
  beagle_stream_detect_auto_profile 127.0.0.1 > "$scratch/quality"
  source "$BEAGLE_STREAM_AUTO_PROFILE_ENV"
  printf '%-22s %-14s RTT %3s ms, loss %3s%%, %s\n' "$name" "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET" \
    "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_RTT_AVG_MS" "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_PACKET_LOSS" \
    "$(tr '\n' ' ' < "$scratch/quality")"
  [[ "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY_BUCKET" == "$expected" ]]
}

run_case stable-fast-ethernet fast-ethernet 100 delay 12ms rate 100mbit
run_case stable-distant medium 1000 delay 60ms rate 100mbit
run_case limited-link survival 10 delay 5ms rate 10mbit
run_case no-icmp-replies survival 100 loss 100%
# User-selected motion quality is available on stable 100 Mbit Ethernet.
beagle_stream_client_connect_host() { echo 127.0.0.1; }
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LINK_MBPS=100
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PRESET=smooth
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS=60
export PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE=32000
beagle_stream_apply_link_safety_profile
[[ "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS" == 60 && "$PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE" == 32000 ]]
CASES
