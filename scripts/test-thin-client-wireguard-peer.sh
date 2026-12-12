#!/usr/bin/env bash
# Verify launcher readiness against two real WireGuard interfaces in isolated namespaces.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
if (( EUID != 0 )); then echo 'Run as root to create temporary network namespaces.' >&2; exit 2; fi
work="$(mktemp -d)"
left="beagle-tc-${work##*.}"
right="beagle-vm-${work##*.}"
made_left=0
made_right=0
cleanup() {
  if (( made_left )); then ip netns del "$left"; fi
  if (( made_right )); then ip netns del "$right"; fi
  rm -rf -- "$work"
}
trap cleanup EXIT
umask 077
ip netns add "$left"
made_left=1
ip netns add "$right"
made_right=1
ip -n "$left" link add transport type veth peer name transport netns "$right"
for ns in "$left" "$right"; do
  ip -n "$ns" link set lo up
  ip -n "$ns" link set transport up
  ip -n "$ns" link add session type wireguard
  ip -n "$ns" link set session up
done
ip -n "$left" addr add 192.0.2.1/30 dev transport
ip -n "$right" addr add 192.0.2.2/30 dev transport
ip -n "$left" addr add 198.18.0.1/30 dev session
ip -n "$right" addr add 198.18.0.2/30 dev session
wg genkey > "$work/client"
wg genkey > "$work/server"
wg genpsk > "$work/psk"
client_pub="$(wg pubkey < "$work/client")"
server_pub="$(wg pubkey < "$work/server")"
extra_peer="$(wg genkey | wg pubkey)"
cat "$work/server" | ip netns exec "$right" wg set session private-key /dev/stdin listen-port 51111
cat "$work/psk" | ip netns exec "$right" wg set session peer "$client_pub" preshared-key /dev/stdin allowed-ips 198.18.0.1/32
cat "$work/client" | ip netns exec "$left" wg set session private-key /dev/stdin peer "$extra_peer" allowed-ips 198.18.1.1/32
{
  printf '[Interface]\n[Peer]\nPublicKey = %s\nEndpoint = 192.0.2.2:51111\n' "$server_pub"
  printf 'AllowedIPs = 198.18.0.2/32\nPersistentKeepalive = 25\nPresharedKey = '
  cat "$work/psk"
} > "$work/session.conf"
export WG_CONF="$work/session.conf" BEAGLE_WG_PEER_RESTORE_STATE_FILE="$work/peer.env"
export PVE_THIN_CLIENT_BEAGLE_EGRESS_INTERFACE=session PVE_THIN_CLIENT_BEAGLE_EGRESS_TYPE=wireguard
# Source the real functions without starting either runtime's desktop entry point.
sed -n '/^wireguard_peer_restore_state_file()/,/^prepare_runtime_reentry=0/{ /^prepare_runtime_reentry=0/!p; }' \
  "$root/thin-client-assistant/runtime/prepare-runtime.sh" > "$work/prepare"
sed -n '/^wireguard_peer_restore_state_file()/,/^stop_stale_beagle_stream_processes()/{ /^stop_stale_beagle_stream_processes()/!p; }' \
  "$root/thin-client-assistant/runtime/launch-beagle-stream-client.sh" > "$work/launcher"
ip netns exec "$left" unshare --uts bash -eu -o pipefail -s -- "$work" "$server_pub" "$extra_peer" <<'SESSION'
hostname localhost
work="$1" expected="$2" extra="$3"
beagle_log_event() { :; }
source "$work/prepare"
write_wireguard_peer_restore_state
if grep -Fqxf "$work/psk" "$BEAGLE_WG_PEER_RESTORE_STATE_FILE"; then exit 1; fi
source "$work/launcher"
for attempt in 1 2; do
  ensure_beagle_stream_wireguard_ready
  wg show session peers | grep -Fxq "$expected"
  wg show session peers | grep -Fxq "$extra"
  ping -I session -n -q -c 2 -W 2 198.18.0.2 >/dev/null
  wg set session peer "$expected" remove
  if ping -I session -n -q -c 1 -W 1 198.18.0.2 >/dev/null 2>&1; then exit 1; fi
done
# Exercise the legacy public state without a PSK marker.
sed -i '/^WG_PEER_PSK_REQUIRED=/d' "$BEAGLE_WG_PEER_RESTORE_STATE_FILE"
ensure_beagle_stream_wireguard_ready
ping -I session -n -q -c 1 -W 2 198.18.0.2 >/dev/null
# An unrelated existing peer must not make an invalid required peer ready.
sed -i 's/^WG_PEER_PUBLIC_KEY=.*/WG_PEER_PUBLIC_KEY=invalid/' "$BEAGLE_WG_PEER_RESTORE_STATE_FILE"
if ensure_beagle_stream_wireguard_ready >/dev/null 2>&1; then exit 1; fi
SESSION
echo 'WireGuard peer activation, encrypted traffic, explicit removal, recovery and failed readiness passed.'
