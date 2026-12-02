#!/bin/bash
set -euo pipefail
# All links are inside a disposable network namespace.
repo="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "${1:-}" != --inside ]]; then
  exec unshare --mount --net --propagation private bash "$0" --inside
fi
# Require separate mount and network namespaces even if --inside was supplied.
[[ "$(readlink /proc/self/ns/net)" != "$(readlink /proc/1/ns/net)" ]]
[[ "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)" ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
source <(sed '/^source_env_file "\$HOST_ENV_FILE"/,$d' "$repo/scripts/apply-beagle-wireguard.sh")
WG_STATE_DIR="$tmp/server"
WG_IFACE=bgla
WG_PORT=43443
WG_ADDRESS=10.88.0.1/16
mount -t tmpfs -o mode=0700 tmpfs /etc/wireguard
WG_CONF=/etc/wireguard/bgla.conf
WG_MESH_STATE_FILE="$tmp/mesh.json"
MANAGER_ENV_FILE="$tmp/manager.env"
WG_PUBLIC_HOST=localhost
write_sysctl_conf() { :; }
write_nat_rules() { :; }
apply_nat_rules() { :; }
ip link set lo up
ip link add bgla type wireguard
ip link add bglb type wireguard
ip addr add 192.0.2.1/32 dev lo
umask 077
wg genkey > /etc/wireguard/client.key
wg pubkey < /etc/wireguard/client.key > "$tmp/client.pub"
python3 - "$tmp" <<'PY'
from pathlib import Path
import sys,json
d=Path(sys.argv[1])
(d/'mesh.json').write_text(json.dumps({'peers':{'test':{'assigned_ip':'10.88.1.1','public_key':(d/'client.pub').read_text().strip()}}}))
PY
systemctl() { [[ "$1" == enable ]] || { echo "unexpected lifecycle operation $1" >&2; return 13; }; }
enable_wireguard
first="$(ip -o link show dev bgla | cut -d: -f1)"
ip link set bglb up
wg set bglb private-key /etc/wireguard/client.key peer "$(cat "$tmp/server/server_public.key")" endpoint 192.0.2.1:43443 allowed-ips 10.88.0.1/32
ip addr add 10.88.1.1/32 dev bglb
# Transmit an encrypted keepalive to exercise the real handshake.
wg set bglb peer "$(cat "$tmp/server/server_public.key")" persistent-keepalive 1
for _ in {1..15}; do
 handshake=$(wg show bgla latest-handshakes | awk '{print $2}')
 [[ ${handshake:-0} -gt 0 ]] && break
 sleep 0.25
done
[[ ${handshake:-0} -gt 0 ]]
before=$(wg show bgla transfer | awk '{print $2}')
enable_wireguard
[[ "$first" == "$(ip -o link show dev bgla | cut -d: -f1)" ]]
[[ "$(wg show bgla latest-handshakes | awk '{print $2}')" == "$handshake" ]]
sleep 2
after=$(wg show bgla transfer | awk '{print $2}')
(( after > before ))
echo "Live-Abgleich erfolgreich, Interface-Index und Handshake erhalten, empfangene Bytes $before -> $after"
