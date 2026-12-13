#!/usr/bin/env bash
set -euo pipefail

CONFIG_DIR="${BEAGLE_CONFIG_DIR:-/etc/beagle}"
MANAGER_ENV_FILE="${BEAGLE_MANAGER_ENV_FILE:-$CONFIG_DIR/beagle-manager.env}"
HOST_ENV_FILE="${BEAGLE_HOST_ENV_FILE:-$CONFIG_DIR/host.env}"
WG_STATE_DIR="${BEAGLE_WIREGUARD_STATE_DIR:-$CONFIG_DIR/wireguard}"
ACTION="${1:---enable}"

source_env_file() {
  local file="$1"
  if [[ -f "$file" ]]; then
    # shellcheck disable=SC1090
    set -a; source "$file"; set +a
  fi
}

write_env_key() {
  local file="$1"
  local key="$2"
  local value="$3"
  local tmp dir assignment
  printf -v assignment '%s=%q' "$key" "$value"
  if [[ -f "$file" ]] && grep -Fxq -- "$assignment" "$file"; then
    return 0
  fi
  dir="$(dirname "$file")"
  install -d -m 0755 "$dir"
  tmp="$(mktemp -p "$dir" .beagle-env-XXXXXXXX)"
  chmod 0600 "$tmp"
  if [[ -f "$file" ]]; then
    grep -Ev "^${key}=" "$file" >"$tmp" || true
  fi
  printf '%s=%q\n' "$key" "$value" >>"$tmp"
  # Use mv for atomic overwrite — avoids "File exists" race with install -D
  mv -f "$tmp" "$file"
}

detect_uplink_iface() {
  if [[ -n "$WG_UPLINK_IFACE" ]]; then
    printf '%s\n' "$WG_UPLINK_IFACE"
    return 0
  fi
  ip route show default 2>/dev/null | awk '/default/ {print $5; exit}'
}

normalize_csv() {
  printf '%s\n' "$*" | tr ',;' '  ' | xargs -n1 2>/dev/null | sed '/^$/d' | sort -u
}

nft_quote_list() {
  local item
  local first=1
  for item in "$@"; do
    [[ -z "$item" ]] && continue
    if [[ "$first" -eq 0 ]]; then
      printf ', '
    fi
    printf '"%s"' "$item"
    first=0
  done
}

nft_cidr_list() {
  local item
  local first=1
  for item in "$@"; do
    [[ -z "$item" ]] && continue
    if [[ "$first" -eq 0 ]]; then
      printf ', '
    fi
    printf '%s' "$item"
    first=0
  done
}

detect_vm_bridges() {
  local configured="${BEAGLE_PUBLIC_STREAM_LAN_IF:-virbr10}"
  normalize_csv "$configured virbr10 virbr0"
  if command -v ip >/dev/null 2>&1; then
    ip -o link show 2>/dev/null | awk -F': ' '/: virbr[0-9]+:/{print $2}' | cut -d@ -f1 | sort -u
  fi
}

detect_vm_bridge_cidrs() {
  local bridge
  normalize_csv "$WG_VM_BRIDGE_CIDRS"
  if command -v ip >/dev/null 2>&1; then
    while read -r bridge; do
      [[ -n "$bridge" ]] || continue
      ip -o -4 addr show dev "$bridge" 2>/dev/null | awk '{print $4}'
    done < <(detect_vm_bridges | sed '/^$/d' | sort -u)
  fi | sed '/^$/d' | sort -u
}

detect_public_host() {
  if [[ -n "$WG_PUBLIC_HOST" ]]; then
    printf '%s\n' "$WG_PUBLIC_HOST"
    return 0
  fi
  if [[ -n "${BEAGLE_PUBLIC_STREAM_HOST:-}" ]]; then
    printf '%s\n' "${BEAGLE_PUBLIC_STREAM_HOST}"
    return 0
  fi
  hostname -f 2>/dev/null || hostname
}

ensure_keys() {
  local private_key_file public_key_file
  private_key_file="$WG_STATE_DIR/server_private.key"
  public_key_file="$WG_STATE_DIR/server_public.key"
  install -d -m 0700 "$WG_STATE_DIR"
  if [[ ! -s "$private_key_file" ]]; then
    umask 077
    wg genkey >"$private_key_file"
  fi
  if [[ ! -s "$public_key_file" ]]; then
    wg pubkey <"$private_key_file" >"$public_key_file"
  fi
  chmod 0600 "$private_key_file" "$public_key_file"
}

append_mesh_peers() {
  python3 - "$WG_MESH_STATE_FILE" "$WG_SUBNET" <<'PYWG'
import base64
import ipaddress
import json
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    raise SystemExit(0)

def checked_key(value):
    if not isinstance(value, str) or len(base64.b64decode(value, validate=True)) != 32:
        raise ValueError("invalid WireGuard key in mesh state")
    return value

network = ipaddress.IPv4Network(sys.argv[2])
peers = json.loads(path.read_text(encoding="utf-8")).get("peers", {})
for device_id, peer in sorted(peers.items()):
    public_key = checked_key(peer["public_key"])
    assigned_ip = ipaddress.IPv4Address(peer["assigned_ip"])
    if assigned_ip not in network:
        raise ValueError("peer address outside the mesh subnet")
    print()
    print("[Peer]")
    print(f"PublicKey = {public_key}")
    if peer.get("preshared_key"):
        print("PresharedKey =", checked_key(peer["preshared_key"]))
    print(f"AllowedIPs = {assigned_ip}/32")
    endpoint = peer.get("endpoint")
    if endpoint:
        if not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\]):[0-9]{1,5}", endpoint):
            raise ValueError("invalid WireGuard peer endpoint")
        print(f"Endpoint = {endpoint}")
PYWG
}

write_wireguard_conf() {
  local private_key tmp
  private_key="$(cat "$WG_STATE_DIR/server_private.key")"
  install -d -m 0700 "$(dirname "$WG_CONF")"
  umask 077
  tmp="$(mktemp "$(dirname "$WG_CONF")/.beagle-wg.conf.XXXXXXXX")"
  cat >"$tmp" <<EOF
[Interface]
Address = ${WG_ADDRESS}
ListenPort = ${WG_PORT}
PrivateKey = ${private_key}
MTU = ${WG_MTU}
SaveConfig = false
EOF
  if ! append_mesh_peers >>"$tmp"; then
    rm -f -- "$tmp"
    return 1
  fi
  mv -f -- "$tmp" "$WG_CONF"
}

write_sysctl_conf() {
  install -d -m 0755 /etc/sysctl.d
  cat >/etc/sysctl.d/99-beagle-wireguard.conf <<'EOF'
net.ipv4.ip_forward=1
EOF
  sysctl -q -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || true
}

write_nat_rules() {
  local uplink
  local bridges=()
  local bridge_set=""
  uplink="$(detect_uplink_iface)"
  [[ -n "$uplink" ]] || {
    echo "unable to detect WireGuard uplink interface" >&2
    return 1
  }
  mapfile -t bridges < <(detect_vm_bridges | sed '/^$/d' | sort -u)
  if [[ "${#bridges[@]}" -eq 0 ]]; then
    bridges=("virbr10" "virbr0")
  fi
  bridge_set="$(nft_quote_list "${bridges[@]}")"
  install -d -m 0755 "$CONFIG_DIR"
  local bridge_masquerade_rule="ip saddr ${WG_SUBNET} oifname { ${bridge_set} } masquerade"
  cat >"$WG_NFT_FILE" <<EOF
table ip ${WG_NFT_TABLE} {
  chain postrouting {
    type nat hook postrouting priority srcnat; policy accept;
    ${bridge_masquerade_rule}
    ip saddr ${WG_SUBNET} oifname "${uplink}" masquerade
  }
}
EOF
  chmod 0644 "$WG_NFT_FILE"
}

ensure_libvirt_wireguard_no_snat_rules() {
  local cidr
  local marker="beagle-wireguard-no-snat-from-vm-bridges"

  command -v nft >/dev/null 2>&1 || return 0
  nft list chain ip nat LIBVIRT_PRT >/dev/null 2>&1 || return 0

  while read -r cidr; do
    [[ -n "$cidr" ]] || continue
    if ! nft list chain ip nat LIBVIRT_PRT 2>/dev/null | grep -Fq "$marker:$cidr"; then
      nft insert rule ip nat LIBVIRT_PRT ip saddr "$cidr" ip daddr "$WG_SUBNET" return comment "\"$marker:$cidr\""
    fi
  done < <(detect_vm_bridge_cidrs)
}

ensure_libvirt_wireguard_forward_rules() {
  local bridge
  local marker="beagle-wireguard-forward-to-vm-bridges"

  command -v nft >/dev/null 2>&1 || return 0
  nft list chain ip filter FORWARD >/dev/null 2>&1 || return 0

  # libvirt's LIBVIRT_FWI chain rejects new inbound connections to the VM
  # bridges, which blocks thin-client -> guest stream traffic arriving over the
  # WireGuard tunnel. Insert accept rules at the head of the filter FORWARD
  # chain (before the libvirt jumps) so tunnelled clients can reach guests and
  # the guests can reply back through the tunnel.
  while read -r bridge; do
    [[ -n "$bridge" ]] || continue
    if ! nft list chain ip filter FORWARD 2>/dev/null | grep -Fq "$marker:in:$bridge"; then
      nft insert rule ip filter FORWARD iifname "$WG_IFACE" oifname "$bridge" accept comment "\"$marker:in:$bridge\""
    fi
    if ! nft list chain ip filter FORWARD 2>/dev/null | grep -Fq "$marker:out:$bridge"; then
      nft insert rule ip filter FORWARD iifname "$bridge" oifname "$WG_IFACE" accept comment "\"$marker:out:$bridge\""
    fi
  done < <(detect_vm_bridges | sed '/^$/d' | sort -u)
}

apply_nat_rules() {
  if nft list table ip "$WG_NFT_TABLE" >/dev/null 2>&1; then
    { printf 'delete table ip %s\n' "$WG_NFT_TABLE"; cat "$WG_NFT_FILE"; } | nft -f -
  else
    nft -f "$WG_NFT_FILE"
  fi
  ensure_libvirt_wireguard_no_snat_rules
  ensure_libvirt_wireguard_forward_rules
}

enable_wireguard() {
  local public_host public_key endpoint previous_address=""
  if [[ -f "$WG_CONF" ]]; then
    previous_address="$(awk '$1 == "Address" && $2 == "=" {print $3; exit}' "$WG_CONF")"
  fi
  ensure_keys
  write_wireguard_conf
  write_sysctl_conf
  write_nat_rules
  apply_nat_rules
  systemctl enable "wg-quick@${WG_IFACE}" >/dev/null 2>&1 || true
  if wg show "$WG_IFACE" listen-port >/dev/null 2>&1; then
    # Keep established handshakes, roaming endpoint addresses and the tunnel's
    # interface index when refreshing the peer database or installing updates.
    local stripped
    stripped="$(mktemp "$(dirname "$WG_CONF")/.syncconf.XXXXXXXX")"
    if ! wg-quick strip "$WG_CONF" >"$stripped" || ! wg syncconf "$WG_IFACE" "$stripped"; then
      rm -f -- "$stripped"
      return 1
    fi
    rm -f -- "$stripped"
    ip address replace "$WG_ADDRESS" dev "$WG_IFACE"
    ip link set dev "$WG_IFACE" mtu "$WG_MTU" up
    if [[ -n "$previous_address" && "$previous_address" != "$WG_ADDRESS" ]]; then
      ip address del "$previous_address" dev "$WG_IFACE" 2>/dev/null || true
    fi
  else
    systemctl start "wg-quick@${WG_IFACE}" >/dev/null 2>&1 || true
    wg show "$WG_IFACE" listen-port >/dev/null 2>&1 || wg-quick up "$WG_IFACE"
  fi
  public_host="$(detect_public_host)"
  public_key="$(cat "$WG_STATE_DIR/server_public.key")"
  endpoint="${public_host}:${WG_PORT}"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_ENABLED" "1"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_INTERFACE" "$WG_IFACE"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_PORT" "$WG_PORT"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_ADDRESS" "$WG_ADDRESS"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_MTU" "$WG_MTU"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_SUBNET" "$WG_SUBNET"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_CLIENT_DNS" "$WG_CLIENT_DNS"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_ALLOWED_IPS" "$WG_ALLOWED_IPS"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_SERVER_PUBLIC_KEY" "$public_key"
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_SERVER_ENDPOINT" "$endpoint"
}

disable_wireguard() {
  systemctl disable --now "wg-quick@${WG_IFACE}" >/dev/null 2>&1 || true
  nft delete table ip "$WG_NFT_TABLE" >/dev/null 2>&1 || true
  write_env_key "$MANAGER_ENV_FILE" "BEAGLE_WIREGUARD_ENABLED" "0"
}

status_wireguard() {
  if ip link show "$WG_IFACE" >/dev/null 2>&1; then
    echo "active"
  else
    echo "inactive"
  fi
}

case "$ACTION" in
  --enable|enable|--reconcile|--disable|disable)
    install -d -m 0700 "$WG_STATE_DIR"
    exec 8>"$WG_STATE_DIR/apply.lock"
    flock -x 8
    ;;
esac

gateway_settings() {
  WG_IFACE="${BEAGLE_WIREGUARD_INTERFACE:-wg-beagle}"
  WG_PORT="${BEAGLE_WIREGUARD_PORT:-51820}"
  WG_SUBNET="${BEAGLE_WIREGUARD_SUBNET:-10.88.0.0/16}"
  WG_ADDRESS="${BEAGLE_WIREGUARD_ADDRESS:-10.88.0.1/16}"
  WG_CONF="${BEAGLE_WIREGUARD_CONF:-/etc/wireguard/${WG_IFACE}.conf}"
  WG_MTU="${BEAGLE_WIREGUARD_MTU:-1280}"
  WG_NFT_FILE="${BEAGLE_WIREGUARD_NFT_FILE:-$CONFIG_DIR/beagle-wireguard.nft}"
  WG_NFT_TABLE="${BEAGLE_WIREGUARD_NFT_TABLE:-beagle_wireguard_nat}"
  WG_CLIENT_DNS="${BEAGLE_WIREGUARD_CLIENT_DNS:-1.1.1.1}"
  WG_ALLOWED_IPS="${BEAGLE_WIREGUARD_ALLOWED_IPS:-10.88.0.0/16,192.168.123.0/24}"
  WG_VM_BRIDGE_CIDRS="${BEAGLE_WIREGUARD_VM_BRIDGE_CIDRS:-192.168.123.0/24,192.168.122.0/24}"
  WG_MESH_STATE_FILE="${BEAGLE_WIREGUARD_MESH_STATE_FILE:-/var/lib/beagle/beagle-manager/wireguard-mesh/mesh-state.json}"
  WG_UPLINK_IFACE="${BEAGLE_WIREGUARD_UPLINK_IFACE:-}"
  WG_PUBLIC_HOST="${BEAGLE_WIREGUARD_PUBLIC_HOST:-}"
}

# An explicit enable accepts operator overrides. A boot or peer update must
# instead use the address, interface and port persisted by the last setup.
if [[ "$ACTION" == --enable || "$ACTION" == enable ]]; then
  gateway_settings
fi
source_env_file "$HOST_ENV_FILE"
source_env_file "$MANAGER_ENV_FILE"
if [[ "$ACTION" != --enable && "$ACTION" != enable ]]; then
  gateway_settings
fi

case "$ACTION" in
  --enable|enable|--reconcile)
    pending="$CONFIG_DIR/wireguard-firstboot.pending"
    if [[ "$ACTION" == --reconcile ]]; then
      # On reboot, restore forwarding for an existing gateway. Only the
      # offline installer may request initialization without a prior setting.
      case "${BEAGLE_WIREGUARD_ENABLED:-}" in
        1|true|yes|on) ;;
        0|false|no|off)
          rm -f -- "$pending"
          exit 0
          ;;
        "") [[ -f "$pending" ]] || exit 0 ;;
        *) echo "Invalid gateway setting" >&2; exit 1 ;;
      esac
    fi
    enable_wireguard
    if [[ "$ACTION" == --reconcile && -f "$pending" ]]; then
      # The offline nftables file predates the gateway and lacks its UDP
      # listener. Only rebuild that initial baseline, never on a peer change.
      if [[ "$(cat "$pending")" == 1 ]]; then
        PVE_DCV_CONFIG_DIR="$CONFIG_DIR" "$(dirname "$0")/apply-beagle-firewall.sh" --enable
      fi
      rm -f -- "$pending"
    fi
    ;;
  --disable|disable)
    disable_wireguard
    ;;
  --status|status)
    status_wireguard
    ;;
  *)
    echo "Usage: $0 [--enable|--disable|--reconcile|--status]" >&2
    exit 2
    ;;
esac
