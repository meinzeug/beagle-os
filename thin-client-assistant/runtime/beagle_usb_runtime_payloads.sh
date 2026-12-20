#!/usr/bin/env bash

is_tunnel_running() {
  local port attach_host user host pgrep_cmd

  port="$(usb_port)"
  [[ -n "$port" ]] || return 1
  attach_host="$(usb_attach_host)"
  user="$(usb_user)"
  host="$(usb_host)"
  pgrep_cmd="$(pgrep_bin)"
  "$pgrep_cmd" -af "${attach_host}:${port}:127[.]0[.]0[.]1:324(0|2)([[:space:]]|$)" | grep -F "${user}@${host}" >/dev/null 2>/dev/null
}

list_local_usb_json() {
  local card busid
  local -a microphones=()
  # Only ALSA devices can be microphones. Avoid running the full policy for
  # every USB peripheral on each NetBridge refresh.
  for card in /sys/bus/usb/devices/*:*/sound/card*; do
    [[ -d "$card" ]] || continue
    busid="${card#/sys/bus/usb/devices/}"
    busid="${busid%%:*}"
    if _is_eligible_for_autobind "$busid"; then
      continue
    elif [[ $? == 2 ]]; then
      microphones+=("$busid")
    fi
  done
  python3 "$SCRIPT_DIR/beagle_usb_inventory.py" "$(usbip_bin)" "${microphones[@]}"
}

render_usb_list_json() {
  local tunnel_state="$1"
  local payload="${2-}"

  if [[ -z "$payload" ]]; then
    payload='{}'
  fi

  python3 - "$(usb_host)" "$(usb_port)" "$(usb_attach_host)" "$tunnel_state" "$payload" <<'PY'
import json
import sys

host, port, attach_host, tunnel_state, payload_text = sys.argv[1:6]
base = {'enabled': True, 'tunnel_host': host, 'tunnel_port': port, 'attach_host': attach_host, 'tunnel_state': tunnel_state}
try:
    payload = json.loads(payload_text)
except Exception:
    payload = {'devices': [], 'device_count': 0, 'bound_count': 0}
base.update(payload)
print(json.dumps(base))
PY
}

render_usb_status_json() {
  local tunnel_state="$1"

  python3 - "$(usb_host)" "$(usb_port)" "$(usb_attach_host)" "$tunnel_state" "$(usb_enabled)" <<'PY'
import json
import sys
print(json.dumps({
  'enabled': sys.argv[5] == '1',
  'tunnel_host': sys.argv[1],
  'tunnel_port': sys.argv[2],
  'attach_host': sys.argv[3],
  'tunnel_state': sys.argv[4],
}))
PY
}
