#!/usr/bin/env bash

SCRIPT_DIR="${RUNTIME_SCRIPT_DIR:-/usr/local/lib/pve-thin-client/runtime}"
RUNTIME_SYSTEMD_UNITS_SH="${RUNTIME_SYSTEMD_UNITS_SH:-$SCRIPT_DIR/runtime_systemd_units.sh}"
# shellcheck disable=SC1090
source "$RUNTIME_SYSTEMD_UNITS_SH"

runtime_boot_mode_bin() {
  printf '%s\n' "${BEAGLE_BOOT_MODE_BIN:-/usr/local/bin/pve-thin-client-boot-mode}"
}

runtime_getty_tty1_override_dir() {
  printf '%s\n' "${PVE_THIN_CLIENT_GETTY_TTY1_OVERRIDE_DIR:-/etc/systemd/system/getty@tty1.service.d}"
}

runtime_getty_default_override_dir() {
  printf '%s\n' "${PVE_THIN_CLIENT_GETTY_DEFAULT_OVERRIDE_DIR:-/etc/systemd/system/getty@.service.d}"
}

ensure_getty_overrides() {
  local tty1_dir default_dir systemctl_bin override

  tty1_dir="$(runtime_getty_tty1_override_dir)"
  default_dir="$(runtime_getty_default_override_dir)"
  systemctl_bin="$(runtime_systemctl_bin)"

  mkdir -p "$tty1_dir" "$default_dir"
  chmod 0755 "$tty1_dir" "$default_dir" >/dev/null 2>&1 || true

  override='[Service]
ExecStart=
ExecStart=-/usr/local/bin/pve-thin-client-tty-login %I $TERM'
  # The image already has this drop-in. Only reload PID 1 when repairing
  # an older installation or replacing a different tty1 configuration.
  if [[ ! -e "$default_dir/zz-beagle-default.conf" && ! -e "$tty1_dir/autologin.conf" ]] &&
     cmp -s "$tty1_dir/zz-beagle-autologin.conf" - <<<"$override"; then
    return 0
  fi
  printf '%s\n' "$override" >"$tty1_dir/zz-beagle-autologin.conf" || return 1

  rm -f "$default_dir/zz-beagle-default.conf" >/dev/null 2>&1 || true
  rm -f "$tty1_dir/autologin.conf" >/dev/null 2>&1 || true
  "$systemctl_bin" daemon-reload >/dev/null 2>&1 || true
}

normalize_boot_services() {
  local boot_mode systemctl_bin boot_mode_cmd prepare_unit

  systemctl_bin="$(runtime_systemctl_bin)"
  boot_mode_cmd="$(runtime_boot_mode_bin)"
  boot_mode="$("$boot_mode_cmd" 2>/dev/null || printf 'runtime')"
  prepare_unit="beagle-thin-client-prepare.service"
  if ! "$systemctl_bin" list-unit-files "$prepare_unit" >/dev/null 2>&1; then
    prepare_unit="pve-thin-client-prepare.service"
  fi

  # These symlinks are for subsequent boots. Explicit start/stop calls
  # below avoid re-running every generator for each enable or disable.
  case "$boot_mode" in
    runtime)
      "$systemctl_bin" list-unit-files "$prepare_unit" >/dev/null 2>&1 && \
        "$systemctl_bin" --no-reload enable "$prepare_unit" >/dev/null 2>&1 || true
      if "$systemctl_bin" list-unit-files pve-thin-client-runtime.service >/dev/null 2>&1; then
        "$systemctl_bin" reset-failed pve-thin-client-runtime.service >/dev/null 2>&1 || true
        "$systemctl_bin" --no-reload enable pve-thin-client-runtime.service >/dev/null 2>&1 || true
        "$systemctl_bin" start --no-block pve-thin-client-runtime.service >/dev/null 2>&1 || true
      fi
      "$systemctl_bin" list-unit-files pve-thin-client-installer-menu.service >/dev/null 2>&1 && \
        "$systemctl_bin" --no-reload disable pve-thin-client-installer-menu.service >/dev/null 2>&1 || true
      if [[ "$("$systemctl_bin" is-enabled getty@tty1.service 2>/dev/null || true)" == masked* ]]; then
        "$systemctl_bin" unmask getty@tty1.service >/dev/null 2>&1 || true
      fi
      "$systemctl_bin" --no-reload enable getty@tty1.service >/dev/null 2>&1 || true
      "$systemctl_bin" start --no-block getty@tty1.service >/dev/null 2>&1 || true
      ;;
    installer)
      "$systemctl_bin" list-unit-files "$prepare_unit" >/dev/null 2>&1 && \
        "$systemctl_bin" --no-reload enable "$prepare_unit" >/dev/null 2>&1 || true
      "$systemctl_bin" list-unit-files pve-thin-client-installer-menu.service >/dev/null 2>&1 && \
        "$systemctl_bin" --no-reload enable pve-thin-client-installer-menu.service >/dev/null 2>&1 || true
      if "$systemctl_bin" list-unit-files pve-thin-client-runtime.service >/dev/null 2>&1; then
        "$systemctl_bin" stop pve-thin-client-runtime.service >/dev/null 2>&1 || true
        "$systemctl_bin" reset-failed pve-thin-client-runtime.service >/dev/null 2>&1 || true
        "$systemctl_bin" --no-reload disable pve-thin-client-runtime.service >/dev/null 2>&1 || true
      fi
      "$systemctl_bin" --no-reload disable getty@tty1.service >/dev/null 2>&1 || true
      ;;
    *)
      "$systemctl_bin" --no-reload enable getty@tty1.service >/dev/null 2>&1 || true
      ;;
  esac
}
