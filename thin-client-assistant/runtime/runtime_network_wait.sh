#!/usr/bin/env bash

network_is_ip_literal() {
  python3 - "$1" <<'PY'
import ipaddress
import sys

try:
    ipaddress.ip_address(sys.argv[1].strip("[]"))
except ValueError:
    raise SystemExit(1)
PY
}

extract_host_from_url() {
  python3 - "$1" <<'PY'
from urllib.parse import urlparse
import sys

text = (sys.argv[1] or "").strip()
if not text:
    raise SystemExit(0)

parsed = urlparse(text if "://" in text else f"https://{text}")
if parsed.hostname:
    print(parsed.hostname)
PY
}

dns_wait_targets() {
  local host
  local -a raw_targets=(
    "${PVE_THIN_CLIENT_BEAGLE_HOST:-}"
    "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_HOST:-}"
    "$(extract_host_from_url "${PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_API_URL:-}" 2>/dev/null || true)"
  )

  for host in "${raw_targets[@]}"; do
    [[ -n "$host" ]] || continue
    printf '%s\n' "$host"
  done | awk '!seen[$0]++'
}

current_ipv4_address() {
  local iface="${1:-}"
  local ip_bin

  [[ -n "$iface" ]] || return 1
  ip_bin="$(runtime_ip_bin)"
  "$ip_bin" -4 -o addr show dev "$iface" scope global 2>/dev/null | awk '{print $4}' | head -n1 | cut -d/ -f1
}

wait_for_ipv4_address() {
  local iface="$1"
  local remaining current_ip

  remaining="$(runtime_network_wait_timeout)"
  while (( remaining > 0 )); do
    current_ip="$(current_ipv4_address "$iface" 2>/dev/null || true)"
    if [[ -n "$current_ip" ]]; then
      printf '%s\n' "$current_ip"
      return 0
    fi
    sleep 1
    remaining=$((remaining - 1))
  done
  return 1
}

wait_for_default_route() {
  local iface="$1"
  local remaining ip_bin

  remaining="$(runtime_network_wait_timeout)"
  ip_bin="$(runtime_ip_bin)"
  while (( remaining > 0 )); do
    if "$ip_bin" route show default 2>/dev/null | grep -q .; then
      return 0
    fi
    ensure_static_routes "$iface"
    sleep 1
    remaining=$((remaining - 1))
  done
  return 1
}

wait_for_dns_targets() {
  local budget deadline remaining target getent_bin
  local -a targets=()

  # Count resolver time against one budget, shared by every hostname.
  # A single getent can otherwise outlast the entire retry loop.
  budget="$(runtime_network_wait_timeout)"
  [[ "$budget" =~ ^[1-9][0-9]{0,3}$ ]] || return 1
  deadline=$((SECONDS + budget))
  getent_bin="$(runtime_getent_bin)"
  while IFS= read -r target; do
    [[ -n "$target" ]] || continue
    network_is_ip_literal "$target" || targets+=("$target")
  done < <(dns_wait_targets)
  for target in "${targets[@]}"; do
    while true; do
      remaining=$((deadline - SECONDS))
      (( remaining > 0 )) || return 1
      if timeout --kill-after=1 "$remaining" "$getent_bin" ahostsv4 "$target" >/dev/null 2>&1; then
        break
      fi
      (( SECONDS < deadline )) || return 1
      sleep 1
    done
  done
  return 0
}
