from __future__ import annotations

import os
import shutil
import sys
import subprocess
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
SCRIPT = ROOT_DIR / "scripts" / "apply-beagle-firewall.sh"


def test_firewall_includes_wireguard_rules_when_enabled(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    nft_conf = tmp_path / "nftables.conf"
    nft_rules = tmp_path / "beagle-firewall.nft"
    config_dir.mkdir(parents=True)
    (config_dir / "beagle-manager.env").write_text(
        "\n".join(
            [
                "BEAGLE_WIREGUARD_ENABLED=1",
                "BEAGLE_WIREGUARD_INTERFACE=wg-beagle",
                "BEAGLE_WIREGUARD_PORT=51820",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PVE_DCV_CONFIG_DIR"] = str(config_dir)
    env["BEAGLE_NFTABLES_CONF"] = str(nft_conf)
    env["BEAGLE_FIREWALL_RULE_FILE"] = str(nft_rules)

    subprocess.run(["bash", str(SCRIPT), "--write-only"], cwd=str(ROOT_DIR), env=env, check=True)

    rendered = nft_rules.read_text(encoding="utf-8")
    assert 'udp dport 51820' in rendered
    assert 'iifname "wg-beagle" accept' in rendered


def test_firewall_script_adds_libvirt_forward_compatibility_for_wireguard() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert "ensure_libvirt_wireguard_forward_rules()" in script
    assert "delete_nft_rules_by_comment()" in script
    assert 'nft -a list chain "$family" "$table" "$chain"' in script
    assert 'nft delete rule "$family" "$table" "$chain" handle "$handle"' in script
    assert 'nft insert rule ip filter FORWARD iifname "$wg_iface" oifname "$bridge" accept comment "beagle-wireguard-forward-to-${bridge}"' in script
    assert 'nft insert rule ip filter FORWARD iifname "$bridge" oifname "$wg_iface" accept comment "beagle-wireguard-forward-from-${bridge}"' in script
    assert 'nft insert rule ip filter LIBVIRT_FWI iifname "$wg_iface" oifname "$bridge" accept comment "beagle-wireguard-to-${bridge}"' in script
    assert 'nft insert rule ip filter LIBVIRT_FWO iifname "$bridge" oifname "$wg_iface" accept comment "beagle-wireguard-from-${bridge}"' in script


def test_firewall_defensively_removes_legacy_public_stream_dnat_table() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert 'LEGACY_PUBLIC_STREAM_TABLE="${BEAGLE_LEGACY_PUBLIC_STREAM_TABLE:-beagle_stream}"' in script
    assert 'nft delete table inet "$LEGACY_PUBLIC_STREAM_TABLE" >/dev/null 2>&1 || true' in script


def test_firewall_write_only_includes_public_stream_drop_guard(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    nft_conf = tmp_path / "nftables.conf"
    nft_rules = tmp_path / "beagle-firewall.nft"
    config_dir.mkdir(parents=True)

    env = os.environ.copy()
    env["PVE_DCV_CONFIG_DIR"] = str(config_dir)
    env["BEAGLE_NFTABLES_CONF"] = str(nft_conf)
    env["BEAGLE_FIREWALL_RULE_FILE"] = str(nft_rules)
    env["BEAGLE_PUBLIC_STREAM_GUARD_ADDR"] = "46.4.96.80"

    subprocess.run(["bash", str(SCRIPT), "--write-only"], cwd=str(ROOT_DIR), env=env, check=True)

    rendered = nft_rules.read_text(encoding="utf-8")
    assert "type filter hook prerouting priority -110; policy accept;" in rendered
    assert "ip daddr 46.4.96.80 tcp dport { 49995, 50000, 50001, 50021 } drop" in rendered
    assert "ip daddr 46.4.96.80 udp dport { 50009, 50010, 50011, 50012, 50013, 50014, 50015 } drop" in rendered


def test_firewall_write_only_allows_vm_usb_audio_camera_reverse_ports(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    nft_conf = tmp_path / "nftables.conf"
    nft_rules = tmp_path / "beagle-firewall.nft"
    config_dir.mkdir(parents=True)

    env = os.environ.copy()
    env["PVE_DCV_CONFIG_DIR"] = str(config_dir)
    env["BEAGLE_NFTABLES_CONF"] = str(nft_conf)
    env["BEAGLE_FIREWALL_RULE_FILE"] = str(nft_rules)

    subprocess.run(["bash", str(SCRIPT), "--write-only"], cwd=str(ROOT_DIR), env=env, check=True)

    rendered = nft_rules.read_text(encoding="utf-8")
    assert "tcp dport { 43100, 43200, 53100, 8091 }" in rendered


def test_web_ingress_budget_is_per_port_and_per_source_in_all_install_paths(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    nft_rules = tmp_path / "rules.nft"
    env = os.environ | {
        "PVE_DCV_CONFIG_DIR": str(config_dir),
        "BEAGLE_NFTABLES_CONF": str(tmp_path / "nftables.conf"),
        "BEAGLE_FIREWALL_RULE_FILE": str(nft_rules),
    }
    subprocess.run(["bash", str(SCRIPT), "--write-only"], cwd=ROOT_DIR, env=env, check=True)
    installer_bin = (
        ROOT_DIR / "server-installer/live-build/config/includes.chroot/usr/local/bin"
    )
    for source in (
        nft_rules,
        installer_bin / "beagle-live-server-bootstrap",
        installer_bin / "beagle-server-installer",
    ):
        rendered = source.read_text(encoding="utf-8")
        assert "tcp dport { 80, 443 } ct state new limit" not in rendered, source
        for family, selector in ((4, "ip"), (6, "ip6")):
            for port in (80, 443):
                name = f"web{family}_{port}_rate"
                assert (
                    f"set {name} {{\n"
                    f"    type ipv{family}_addr;\n"
                    "    flags dynamic,timeout;\n"
                    "    timeout 2m;\n"
                    "    size 65536;\n"
                    "  }"
                ) in rendered, source
                assert (
                    f"tcp dport {port} ct state new update @{name} "
                    f"{{ {selector} saddr limit rate 300/minute burst 300 packets }} accept"
                ) in rendered, source


def test_web_ingress_isolation_in_private_network_namespace(tmp_path: Path) -> None:

    capability = (subprocess.run(
        ["unshare", "-Urn", "nft", "list", "ruleset"], capture_output=True
    ) if all(shutil.which(command) for command in ("unshare", "nft", "ip")) else None)
    if capability is None or capability.returncode:
        import pytest

        pytest.skip("isolated nftables network namespace is unavailable")

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    nft_rules = tmp_path / "rules.nft"
    env = os.environ | {
        "PVE_DCV_CONFIG_DIR": str(config_dir),
        "BEAGLE_NFTABLES_CONF": str(tmp_path / "nftables.conf"),
        "BEAGLE_FIREWALL_RULE_FILE": str(nft_rules),
    }
    subprocess.run(["bash", str(SCRIPT), "--write-only"], cwd=ROOT_DIR, env=env, check=True)
    # Exercise the actual generated rules with a smaller test budget and no loopback
    # bypass. Both modifications are confined to this private network namespace.
    rendered = nft_rules.read_text(encoding="utf-8")
    isolated = rendered.replace('    iifname "lo" accept\n', "").replace(
        "rate 300/minute burst 300 packets", "rate 1/hour burst 1 packets"
    )
    nft_rules.write_text(isolated, encoding="utf-8")
    probe = r"""
import socket
import subprocess
import sys
subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
for address in ("fd00::1/128", "fd00::2/128", "fd00::3/128"):
    subprocess.run(["ip", "-6", "addr", "add", address, "dev", "lo", "nodad"], check=True)
subprocess.run(["nft", "-c", "-f", sys.argv[1]], check=True)
subprocess.run(["nft", "-f", sys.argv[1]], check=True)
for family, ips in [(socket.AF_INET, ("127.0.0.1", "127.0.0.2", "127.0.0.3")),
                    (socket.AF_INET6, ("fd00::1", "fd00::2", "fd00::3"))]:
    server, first, second = ips
    def connect(source, port):
        with socket.socket(family) as client:
            client.settimeout(0.35)
            client.bind((source, 0))
            try:
                client.connect((server, port))
            except TimeoutError:
                return False
            return True

    with socket.socket(family) as http, socket.socket(family) as https:
        for port, listener in [(80, http), (443, https)]:
            listener.bind((server, port))
            listener.listen(8)
        assert connect(first, 80), ("initial HTTP", family)
        assert not connect(first, 80), ("HTTP rate limit", family)
        assert connect(second, 80), ("HTTP second source", family)
        assert connect(first, 443), ("HTTPS isolated from HTTP", family)
        assert not connect(first, 443), ("HTTPS rate limit", family)
        assert connect(second, 443), ("HTTPS second source", family)
"""
    subprocess.run(
        ["unshare", "-Urn", sys.executable, "-c", probe, str(nft_rules)],
        check=True,
        timeout=20,
    )
