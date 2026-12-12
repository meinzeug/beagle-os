"""Protect the inputs to the Beagle ISO builder from incomplete live-build runs."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

BUILDER = (Path(__file__).resolve().parents[2] / "scripts/build-thin-client-installer.sh").read_text()


def test_only_the_installer_skips_waiting_for_a_network():
    systemd = shutil.which("systemd-analyze")
    if not systemd:
        pytest.skip("systemd-analyze is not installed")
    units = (Path(__file__).resolve().parents[2] / "thin-client-assistant/live-build/config"
             / "includes.chroot/etc/systemd/system")
    dropin = units / "systemd-networkd-wait-online.service.d/10-beagle-installer.conf"
    conditions = [s for s in dropin.read_text().splitlines() if s.startswith("Condition")]
    assert len(conditions) == 1

    def evaluate(cmdline, condition):
        return subprocess.run(
            [systemd, "condition", "--quiet", condition],
            env={**os.environ, "SYSTEMD_PROC_CMDLINE": cmdline}, timeout=10,
        ).returncode

    if evaluate("beagle.probe=1", "ConditionKernelCommandLine=beagle.probe=1"):
        pytest.skip("systemd-analyze does not support a synthetic command line")
    assert evaluate("boot=live ip=none pve_thin_client.mode=installer", conditions[0]) == 1
    assert evaluate("boot=live ip=none pve_thin_client.mode=live", conditions[0]) == 0
    assert evaluate("root=/dev/vda2 ip=none", conditions[0]) == 0


def shell_function(name: str) -> str:
    start = BUILDER.index(f"{name}() {{")
    return BUILDER[start:BUILDER.index("\n}", start) + 2]


@pytest.mark.parametrize(
    ("fail", "expected", "status"),
    [
        ("", ["bootstrap", "chroot", "package"], 0),
        ("bootstrap", ["bootstrap", "cleanup"], 42),
        ("chroot", ["bootstrap", "chroot", "cleanup"], 42),
    ],
)
def test_build_stops_on_a_partial_base_and_skips_the_redundant_iso(tmp_path, fail, expected, status):
    auto = tmp_path / "auto"
    auto.mkdir()
    (auto / "config").write_text("#!/bin/sh\nexit 0\n")
    # Model the direct Debian invocation without assuming which live-build
    # helpers happen to be installed on the developer's or CI machine.
    build = shell_function("run_thinclient_live_build").replace("/usr/lib/live/build/", "./unused/")
    loop = BUILDER[BUILDER.index('pushd "$BUILD_DIR" >/dev/null\nchmod +x auto/config'):]
    loop = loop[:loop.index("\nbuild_live_assets_from_stage\n")]
    harness = """
set -eu
BUILD_DIR=$PWD
THINCLIENT_ARCH=amd64
THINCLIENT_LB_BUILD_ATTEMPTS=1
fail=$1
lb() {
  if [[ "$1" == clean ]]; then return 0; fi
  echo "$1"
  if [[ "$1" == "$fail" ]]; then return 42; fi
}
cleanup_stale_build_mounts() { echo cleanup; }
"""
    result = subprocess.run(
        ["bash", "-c", harness + build + "\n" + loop + "\necho package", "build", fail],
        cwd=tmp_path, check=False, capture_output=True, text=True,
    )
    assert result.returncode == status, result.stderr
    assert result.stdout.splitlines() == expected


def test_select_matching_kernel_and_initrd_without_mixing_versions(tmp_path):
    boot = tmp_path / "chroot/boot"
    boot.mkdir(parents=True)
    for name in ("vmlinuz-6.9", "initrd.img-6.9", "vmlinuz-6.12", "initrd.img-6.11"):
        (boot / name).write_bytes(b"fixture")
    script = """
set -eu
BUILD_DIR=$PWD
prepare_rootfs_stage() {
  echo "${kernel_image##*/} ${initrd_image##*/}"
  exit 0
}
""" + shell_function("build_live_assets_from_stage") + "\nbuild_live_assets_from_stage"
    cmd = ["bash", "-c", script]
    for unsafe in ("missing", "empty", "link"):
        initrd = boot / "initrd.img-6.12"
        initrd.unlink(missing_ok=True)
        if unsafe == "empty":
            initrd.touch()
        elif unsafe == "link":
            initrd.symlink_to(boot / "initrd.img-6.9")
        result = subprocess.run(cmd, check=False, capture_output=True, text=True, cwd=tmp_path)
        assert result.returncode != 0 and "no matching" in result.stderr
    initrd.unlink()
    initrd.write_bytes(b"matching-initrd")
    result = subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=tmp_path)
    assert result.stdout.strip() == "vmlinuz-6.12 initrd.img-6.12"
