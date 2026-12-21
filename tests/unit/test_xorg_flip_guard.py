import importlib.util
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "thin-client-assistant/runtime"
SPEC = importlib.util.spec_from_file_location(
    "xorg_flip_guard", RUNTIME / "xorg_flip_guard.py"
)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

FAILURE = (
    b"[360138.858] (WW) AMDGPU(0): flip queue failed: Invalid argument\n"
    b"[360138.858] (WW) AMDGPU(0): Page flip failed: Invalid argument\n"
    b"[360138.858] (EE) AMDGPU(0): present flip failed\n"
)
PROPS = """DisplayPort-0 connected primary 1920x1200+0+0 (normal)
    TearFree: auto
DisplayPort-1 disconnected (normal)
    TearFree: auto
HDMI-A-0 connected (normal)
    TearFree: auto
HDMI-A-1 connected 1280x720+1920+0 (normal)
    TearFree: off
DP-2 connected 1280x720-1280+0 (normal)
    TearFree: on
DP-3 connected 1920x1200+0+1200 (normal)
    link-status: Good
"""


@pytest.fixture
def log(tmp_path, monkeypatch):
    path = tmp_path / "Xorg.0.log"
    monkeypatch.setattr(guard, "XORG_LOG", path)
    monkeypatch.setattr(
        guard, "time", SimpleNamespace(time=guard.time.time, monotonic=lambda: 360149.0)
    )
    return path


def test_fresh_flip_storm_enables_only_active_auto_output_as_session_user(
    log, monkeypatch
):
    log.write_bytes(FAILURE * 16)
    calls = []
    account = SimpleNamespace(pw_uid=1000, pw_gid=1000, pw_dir="/home/thinclient")
    monkeypatch.setattr(guard.pwd, "getpwnam", lambda user: account)

    def run(args, **kw):
        assert kw["user"] == kw["group"] == 1000 and kw["extra_groups"] == []
        assert kw["env"]["DISPLAY"] == ":0"
        assert kw["env"]["XAUTHORITY"] == "/home/thinclient/.Xauthority"
        assert kw["timeout"] <= 2 and kw["check"]
        calls.append(args)
        return SimpleNamespace(stdout=PROPS)

    monkeypatch.setattr(subprocess, "run", run)
    guard.main()
    assert calls == [
        ["/usr/bin/xrandr", "--current", "--props"],
        ["/usr/bin/xrandr", "--output", "DisplayPort-0", "--set", "TearFree", "on"],
    ]
    assert guard.auto_outputs(PROPS.replace("auto", "on")) == []
    assert guard.auto_outputs(PROPS.replace("auto", "off")) == []


@pytest.mark.parametrize(
    "data",
    [
        b"ordinary log\n" * 100,
        FAILURE * 7,
        FAILURE.replace(b"AMDGPU", b"modeset") * 32,
        FAILURE.replace(b"Invalid argument", b"Device busy") * 32,
        FAILURE.replace(b"360138", b"350138") * 32 + b"recent unrelated message\n",
    ],
)
def test_no_change_without_matching_recent_burst(log, data):
    log.write_bytes(data)
    assert not guard.flip_storm(log)
    assert log.read_bytes() == data


def test_real_file_budget_works_with_open_xorg_writer_and_sparse_rewrite(
    log, monkeypatch
):
    monkeypatch.setattr(guard, "LOG_LIMIT", 512 * 1024)
    original = b"Xorg startup\n" + FAILURE * 6000
    with log.open("wb", buffering=0) as writer:
        writer.write(original)
        inode = log.stat().st_ino
        assert guard.flip_storm(log)
        assert log.stat().st_ino == inode
        compact = log.read_bytes()
        assert compact.startswith(original[: guard.KEEP_HEAD])
        assert compact.endswith(original[-guard.KEEP_TAIL :])
        assert len(compact) < guard.LOG_LIMIT
        # A non-append Xorg fd keeps its old write position after ftruncate.
        burst = FAILURE * 16
        writer.write(burst)
        assert log.stat().st_size > guard.LOG_LIMIT
        assert guard.flip_storm(log)
        assert log.stat().st_size == len(original) + len(burst)
        writer.write(FAILURE * 6000)
        assert guard.flip_storm(log)
        assert log.stat().st_size < guard.LOG_LIMIT


def test_trim_works_when_x11_unavailable(log, monkeypatch):
    monkeypatch.setattr(guard, "LOG_LIMIT", 512 * 1024)
    log.write_bytes(FAILURE * 5000)

    def unavailable():
        raise subprocess.TimeoutExpired("xrandr", 2)

    monkeypatch.setattr(guard, "enable_tearfree", unavailable)
    guard.main()
    assert log.stat().st_size < guard.LOG_LIMIT


def test_leave_missing_linked_and_unrelated_oversized_files_alone(log, monkeypatch):
    monkeypatch.setattr(guard, "LOG_LIMIT", 512 * 1024)
    guard.main()
    assert not log.exists()
    target = log.with_name("unrelated")
    original = FAILURE * 5000
    target.write_bytes(original)
    log.symlink_to(target)
    guard.main()
    assert target.read_bytes() == original
    log.unlink()
    os.link(target, log)
    guard.main()
    assert target.read_bytes() == original
    log.unlink()
    unrelated = b"other driver error\n" * 50000
    log.write_bytes(unrelated)
    guard.main()
    assert log.read_bytes() == unrelated


def test_both_images_guard_before_any_heartbeat_writes():
    for base in (
        "thin-client-assistant/live-build/config/includes.chroot",
        "beagle-os/overlay",
    ):
        script = (ROOT / base / "usr/local/sbin/beagle-runtime-heartbeat").read_text()
        assert (
            "flip_guard=/usr/local/lib/pve-thin-client/runtime/xorg_flip_guard.py"
            in script
        )
        invocation = 'timeout -k 1s 5s /usr/bin/python3 -I "$flip_guard" || true'
        assert script.index(invocation) < script.index("install -d")
        assert "timeout -k 1s 3s journalctl -k -b -n 20" in script
