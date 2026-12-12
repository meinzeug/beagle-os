import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("finalize_rootfs", ROOT / "scripts/lib/finalize_thinclient_rootfs.py")
rootfs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rootfs)


@pytest.fixture()
def stage(tmp_path):
    root = tmp_path / "stage"
    for folder in ("usr/bin", "usr/sbin", "etc/dpkg/dpkg.cfg.d", "var/lib/dpkg"):
        (root / folder).mkdir(parents=True)
    (root / "var/lib/dpkg/status").touch()
    records = ["/usr/bin/other\n/usr/bin/other.custom\nother-package\n"]
    for tool in rootfs.TOOLS:
        original = root / (tool + ".distrib")
        shutil.copy("/bin/echo", original)
        legacy = tool.removeprefix("usr/")
        records += [f"/{tool}\n/{tool}.distrib\n:\n", f"/{legacy}\n/{legacy}.distrib.usr-is-merged\n:\n"]
    (root / "usr/bin/hostname").write_bytes(rootfs.HOSTNAME_STUB)
    (root / "usr/sbin/start-stop-daemon").symlink_to("/bin/true")
    (root / "usr/sbin/flash-kernel").symlink_to("/bin/true")
    records.append("/usr/sbin/flash-kernel\n/usr/sbin/flash-kernel.distrib\n:\n")
    (root / "var/lib/dpkg/diversions").write_text("".join(records))
    (root / "usr/sbin/policy-rc.d").write_bytes(rootfs.POLICY_STUB)
    (root / "etc/dpkg/dpkg.cfg.d/live-build").write_text("force-unsafe-io\n")
    for filename in ("hostname", "hosts", "hosts.orig", "resolv.conf", "resolv.conf.orig"):
        (root / "etc" / filename).write_text("test-only-builder-name\n")
    return root


def test_finalize_restores_real_binaries_and_only_the_build_diversions(stage):
    assert rootfs.needs_cleanup(stage)
    rootfs.finalize(stage)
    assert not rootfs.needs_cleanup(stage)
    rootfs.finalize(stage)
    for tool in rootfs.TOOLS:
        assert not (stage / tool).is_symlink()
        assert (stage / tool).read_bytes() == Path("/bin/echo").read_bytes()
    assert (stage / "var/lib/dpkg/diversions").read_text() == "/usr/bin/other\n/usr/bin/other.custom\nother-package\n"
    assert not (stage / "usr/sbin/flash-kernel").is_symlink()
    assert not (stage / "usr/sbin/policy-rc.d").exists()
    assert not (stage / "etc/dpkg/dpkg.cfg.d/live-build").exists()
    assert (stage / "etc/resolv.conf").read_bytes() == b""
    assert (stage / "etc/hosts").read_bytes() == rootfs.HOSTS
    assert (stage / "etc/hostname").read_text().strip() == "beagle-os"
    assert not list((stage / "etc").glob("*.orig"))


def test_no_modification_of_resolver_symlink_target_or_custom_policy(stage, tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"untouched")
    path = stage / "etc/resolv.conf"
    path.unlink()
    path.symlink_to(outside)
    policy = stage / "usr/sbin/policy-rc.d"
    policy.write_bytes(b"custom-policy")
    rootfs.finalize(stage)
    assert path.is_symlink() and outside.read_bytes() == b"untouched"
    assert policy.read_bytes() == b"custom-policy"


def test_rejects_missing_originals_and_host_root(stage):
    (stage / "usr/bin/hostname.distrib").unlink()
    with pytest.raises(ValueError, match="hostname"):
        rootfs.finalize(stage)
    with pytest.raises(ValueError, match="separate"):
        rootfs.finalize(Path("/"))


def test_merged_usr_backup_and_unrecoverable_stubs(stage):
    packaged = stage / "usr/sbin/start-stop-daemon.distrib"
    packaged.rename(packaged.with_name(packaged.name + ".usr-is-merged"))
    rootfs.finalize(stage)
    assert (stage / "usr/sbin/start-stop-daemon").read_bytes() == Path("/bin/echo").read_bytes()
    assert not rootfs.needs_cleanup(stage)
    (stage / "usr/sbin/start-stop-daemon").unlink()
    (stage / "usr/sbin/start-stop-daemon").symlink_to("/bin/true")
    assert rootfs.needs_cleanup(stage)
    with pytest.raises(ValueError, match="start-stop-daemon"):
        rootfs.finalize(stage)
