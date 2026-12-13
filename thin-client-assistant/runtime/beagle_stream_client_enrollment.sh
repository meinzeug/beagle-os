#!/usr/bin/env bash

# Shared by the session launcher and the privileged, read-only broker probe.
beagle_stream_enrollment_config() {
  printf '%s\n' "${BEAGLE_STREAM_ENROLLMENT_CONF:-/etc/beagle/enrollment.conf}"
}

beagle_stream_enrollment_value() {
  local key="$1"
  local file

  file="$(beagle_stream_enrollment_config)"
  [[ -r "$file" ]] || return 1

  awk -F= -v key="$key" '
    $1 == key {
      value = substr($0, index($0, "=") + 1)
      gsub(/^"/, "", value)
      gsub(/"$/, "", value)
      gsub(/^'\''/, "", value)
      gsub(/'\''$/, "", value)
      print value
      found = 1
      exit
    }
    END { if (!found) exit 1 }
  ' "$file"
}

beagle_stream_hostless_enabled() {
  local host control_plane token device_id

  control_plane="$(beagle_stream_enrollment_value control_plane 2>/dev/null || true)"
  token="$(beagle_stream_enrollment_value enrollment_token 2>/dev/null || true)"
  device_id="$(beagle_stream_enrollment_value device_id 2>/dev/null || true)"

  # pool_id can be empty for dedicated VM targets (e.g. vm-100).
  [[ -n "$control_plane" && -n "$token" && -n "$device_id" ]] || return 1

  if [[ "${PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_HOSTLESS:-0}" == "1" ]]; then
    return 0
  fi

  if beagle_stream_broker_connection; then
    return 0
  fi

  host="$(beagle_stream_client_host 2>/dev/null || true)"
  [[ -z "$host" ]]
}
