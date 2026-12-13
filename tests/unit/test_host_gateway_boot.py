"""The offline ISO must give the first client a working WireGuard gateway."""

import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def test_reconcile_precedes_control_plane_and_follows_guest_network():
    service = (ROOT / "beagle-host/systemd/beagle-wireguard-reconcile.service").read_text()
    installer = (SCRIPTS / "install-beagle-host-services.sh").read_text()
    assert "Before=beagle-control-plane.service" in service
    assert "After=network-online.target" in service and "beagle-libvirt-firstboot.service" in service
    assert "WantedBy=multi-user.target" in service
    assert "apply-beagle-wireguard.sh --reconcile" in service
    assert 'systemctl enable "$BEAGLE_WIREGUARD_RECONCILE_SERVICE"' in installer
    offline = installer.split('touch "$CONFIG_DIR/libvirt-firstboot.pending"', 1)[1].split("  else", 1)[0]
    assert "wireguard-firstboot.pending" in offline and "BEAGLE_FIREWALL_DEFAULT_ENABLED" in offline
    assert 'apply-beagle-wireguard.sh" --enable' not in offline


@pytest.mark.parametrize(("setting", "pending", "expected"), [
    ("", "1", ["gateway", "firewall"]),
    ("", "0", ["gateway"]),
    ("1", None, ["gateway"]),
    ("1", "1", ["gateway", "firewall"]),
    ("0", "1", []),
    ("0", None, []),
    ("", None, []),
])
def test_reconcile_only_initializes_new_or_configured_gateways(tmp_path, setting, pending, expected):
    calls, marker = run_reconcile(tmp_path, setting, pending)
    assert calls == expected
    assert not marker.exists()


@pytest.mark.parametrize(("failure", "expected"), [
    ("gateway", ["gateway"]),
    ("firewall", ["gateway", "firewall"]),
])
def test_failed_gateway_setup_remains_pending(tmp_path, failure, expected):
    calls, marker = run_reconcile(tmp_path, "", "1", failure)
    assert calls == expected and marker.exists()


def run_reconcile(tmp_path, setting, pending, failure=""):
    marker = tmp_path / "wireguard-firstboot.pending"
    if pending is not None:
        marker.write_text(pending + "\n")
    (tmp_path / "beagle-manager.env").write_text(f"BEAGLE_WIREGUARD_ENABLED={setting}\n")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    # Do not let the real gateway implementation or nftables run in a unit test.
    source = (SCRIPTS / "apply-beagle-wireguard.sh").read_text()
    head, tail = source.split("enable_wireguard() {", 1)
    tail = tail.split("\ndisable_wireguard() {", 1)[1]
    gateway = scripts / "apply-beagle-wireguard.sh"
    gateway.write_text(head + """
enable_wireguard() {
    echo gateway >> "$CONFIG_DIR/calls"
    [[ "$FAIL" != gateway ]]
}
disable_wireguard() {""" + tail)
    firewall = scripts / "apply-beagle-firewall.sh"
    firewall.write_text("""#!/bin/bash
set -eu
test "$1" = --enable
echo firewall >> "$BEAGLE_CONFIG_DIR/calls"
[[ "$FAIL" != firewall ]]
""")
    firewall.chmod(0o700)
    env = {"PATH": os.defpath, "BEAGLE_CONFIG_DIR": str(tmp_path), "FAIL": failure}
    result = subprocess.run(["bash", gateway, "--reconcile"], capture_output=True, env=env)
    assert bool(result.returncode) is bool(failure)
    calls = tmp_path / "calls"
    return calls.read_text().splitlines() if calls.exists() else [], marker



@pytest.mark.parametrize(("fault", "expected"), [
    ("", "OK  vpn"), ("disabled", "SKIP vpn"), ("missing", "ERR vpn"), ("pending", "ERR vpn"),
    ("listener", "ERR vpn"), ("identity", "ERR vpn"), ("firewall", "ERR vpn"), ("nat", "ERR vpn"),
    ("endpoint", "ERR vpn"), ("forward", "ERR vpn"),
])
def test_host_checker_validates_effective_gateway_without_printing_keys(tmp_path, fault, expected):
    (tmp_path / "scripts/lib").mkdir(parents=True)
    (tmp_path / "scripts/lib/hosted_download_layout.sh").write_bytes((SCRIPTS / "lib/hosted_download_layout.sh").read_bytes())
    checker = tmp_path / "scripts/check.sh"
    functions = (SCRIPTS / "check-beagle-host.sh").read_text().split("\nload_host_env\n", 1)[0]
    checker.write_text(functions + r'''
BEAGLE_WIREGUARD_ENABLED=1
BEAGLE_WIREGUARD_INTERFACE=wg-beagle
BEAGLE_WIREGUARD_PORT=51820
BEAGLE_WIREGUARD_SERVER_ENDPOINT=desk.invalid:51820
BEAGLE_WIREGUARD_SERVER_PUBLIC_KEY=example-private-test-value
case "$FAULT" in
  disabled) BEAGLE_WIREGUARD_ENABLED=0 ;;
  missing) unset BEAGLE_WIREGUARD_ENABLED ;;
  pending) touch "$CONFIG_DIR/wireguard-firstboot.pending" ;;
  endpoint) BEAGLE_WIREGUARD_SERVER_ENDPOINT=desk.invalid:51900 ;;
esac
wg() {
  test "$1 $2" = "show wg-beagle" || return 1
  case "$3" in
    listen-port) if [[ "$FAULT" = listener ]]; then echo 51699;else echo 51820;fi ;;
    public-key) if [[ "$FAULT" = identity ]]; then echo different;else echo "$BEAGLE_WIREGUARD_SERVER_PUBLIC_KEY";fi ;;
    *) return 1 ;;
  esac
}
nft() {
  case "$*" in
    *"table ip beagle_wireguard_nat") [[ "$FAULT" != nat ]] && echo 'ip saddr 10.88.0.0/16 oifname { "virbr10" } masquerade' ;;
    *"table inet beagle_guard")
      [[ "$FAULT" = firewall ]] || echo 'udp dport 51820 ct state new accept'
      [[ "$FAULT" = forward ]] || echo 'iifname "wg-beagle" accept'
      ;;
    *) return 1 ;;
  esac
}
check_beagle_wireguard
exit "$FAILURES"
''')
    env = {"PVE_DCV_CONFIG_DIR": str(tmp_path), "FAULT": fault, "PATH": os.defpath, "PVE_DCV_PROXY_SERVER_NAME": "test"}
    run = subprocess.run(["bash", checker], capture_output=True, env=env, text=True)
    assert run.returncode == int(expected.startswith("ERR"))
    assert expected in run.stdout
    assert "private-test-value" not in run.stdout + run.stderr

