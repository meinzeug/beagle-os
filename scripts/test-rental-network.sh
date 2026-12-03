#!/usr/bin/env bash
# Real Linux bridge and IP routing with synthetic desktops, clients and services.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
if [[ ${1:-} != --inside ]]; then
  exec unshare --net --mount --pid --fork --mount-proc --propagation private bash "$0" --inside
fi
[[ $$ -eq 1 ]]
mount -t tmpfs -o mode=0755 tmpfs /run
mkdir -p /run/netns
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export BEAGLE_BEAGLE_PROVIDER_STATE_DIR="$tmp/provider" BEAGLE_MANAGER_DATA_DIR="$tmp/manager"
mkdir -p "$tmp/provider/vm-configs/node" "$tmp/manager/vm-secrets" "$tmp/manager/wireguard-mesh"
echo '{"beagle-rental-ip":"192.168.123.12"}' > "$tmp/provider/vm-configs/node/10.json"
echo '{"beagle-rental-ip":"192.168.123.13"}' > "$tmp/provider/vm-configs/node/11.json"
echo '{"usb_tunnel_port":43110}' > "$tmp/manager/vm-secrets/node-10.json"
echo '{"usb_tunnel_port":43111}' > "$tmp/manager/vm-secrets/node-11.json"
echo '{"peers":{"client1":{"vmid":10,"assigned_ip":"10.88.1.1"},"client2":{"vmid":11,"assigned_ip":"10.88.1.2"}}}' > "$tmp/manager/wireguard-mesh/mesh-state.json"
sysctl -qw net.ipv4.ip_forward=1
ip link set lo up
for spec in 'virbr10 192.168.123.1/24' 'wg-beagle 10.88.0.1/16' 'uplink 203.0.113.1/24'; do
  read -r br addr <<< "$spec"
  ip link add "$br" type bridge
  ip addr add "$addr" dev "$br"
  ip link set "$br" up
done
attach() {
  local name=$1 tap=$2 bridge=$3 addr=$4 gw=$5
  ip netns add "$name"
  ip link add "$tap" type veth peer name eth0 netns "$name"
  ip link set "$tap" master "$bridge"
  ip link set "$tap" up
  ip -n "$name" link set lo up
  ip -n "$name" addr add "$addr" dev eth0
  ip -n "$name" link set eth0 up
  ip -n "$name" route add default via "$gw"
}
attach vm1 bgr10 virbr10 192.168.123.12/24 192.168.123.1
attach vm2 bgr11 virbr10 192.168.123.13/24 192.168.123.1
attach peer1 tap-c1 wg-beagle 10.88.1.1/16 10.88.0.1
attach peer2 tap-c2 wg-beagle 10.88.1.2/16 10.88.0.1
attach public tap-wan uplink 203.0.113.2/24 203.0.113.1
"$repo/beagle-host/bin/beagle-rental-network"
"$repo/beagle-host/bin/beagle-rental-network"
listener() {
  local ns=$1 port=$2
  if [[ "$ns" == host ]]; then
    python3 -m http.server "$port" -d "$tmp" >/dev/null 2>&1 &
  else
    ip netns exec "$ns" python3 -m http.server "$port" -d "$tmp" >/dev/null 2>&1 &
  fi
}
listener vm1 47989
listener vm2 47989
listener peer1 47103
listener peer2 47103
listener host 43110
listener host 43111
listener public 8080
sleep .35
check() {
  local expected=$1 ns=$2 destination=$3 outcome=blocked
  local -a scope=()
  if [[ "$ns" != host ]]; then scope=(ip netns exec "$ns"); fi
  if "${scope[@]}" curl --noproxy '*' -fsS --connect-timeout 1 --max-time 2 "http://$destination/" >/dev/null 2>&1; then outcome=allowed; fi
  printf '%-7s -> %-23s %s\n' "$ns" "$destination" "$outcome"
  [[ "$outcome" == "$expected" ]]
}
check allowed host 192.168.123.12:47989
check allowed peer1 192.168.123.12:47989
check allowed peer2 192.168.123.13:47989
check allowed vm1 10.88.1.1:47103
check allowed vm1 192.168.123.1:43110
check allowed vm1 203.0.113.2:8080
check blocked vm1 192.168.123.13:47989
check blocked peer2 192.168.123.12:47989
check blocked vm1 10.88.1.2:47103
check blocked vm1 192.168.123.1:43111
check blocked public 192.168.123.12:47989
