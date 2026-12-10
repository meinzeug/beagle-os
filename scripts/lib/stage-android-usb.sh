#!/usr/bin/env bash
# Install the same Android backends into native, live-build and refreshed images.
set -euo pipefail
stage=${1:?missing image root}
extender=${2:?missing verified extender binary}
desktop_user=${3:-thinclient}
root="$(cd "$(dirname "$0")/../.." && pwd)"
includes="$root/thin-client-assistant/live-build/config/includes.chroot/etc"
units="$stage/etc/systemd/system"
install -D -m 0755 "$extender" "$stage/usr/local/bin/beagle-usbip-extender"
for license in LICENSE-MIT LICENSE-APACHE; do
  install -D -m 0644 "$root/third_party/usbip-extender/$license" "$stage/usr/share/doc/beagle-usbip-extender/$license"
done
install -D -m 0644 "$includes/beagle-android-usb.toml" "$stage/etc/beagle-android-usb.toml"
install -d -m 0755 "$units/multi-user.target.wants"
for unit in beagle-adb-local.service beagle-android-usb-exporter.service beagle-android-usb-monitor.service beagle-usbip-mux.service; do
  install -m 0644 "$includes/systemd/system/$unit" "$units/$unit"
  ln -sfn "/etc/systemd/system/$unit" "$units/multi-user.target.wants/$unit"
done
for unit in beagle-adb-reconnect.service beagle-adb-reconnect.timer; do
  install -m 0644 "$includes/systemd/system/$unit" "$units/$unit"
done
if [[ "$desktop_user" != thinclient ]]; then
  for unit in beagle-adb-local.service beagle-adb-reconnect.service; do
    install -d -m 0755 "$units/$unit.d"
    printf '[Service]\nUser=%s\n' "$desktop_user" > "$units/$unit.d/user.conf"
  done
fi
