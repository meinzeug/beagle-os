"""Verify the disposable Windows test setup without touching disks or needing admin rights."""
import base64
import re
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/test-thin-client-windows-usb.py"


def test_render_windows_downloads_for_disposable_guests(tmp_path):
    renderer = runpy.run_path(str(SCRIPT))["render"]
    url = "http://127.0.0.1:19084/beagle-os-installer-amd64.iso"
    scripts = renderer(tmp_path, url)
    assert set(scripts) == {"live", "installer"}
    profiles = set()
    for variant, path in scripts.items():
        text = path.read_text(encoding="utf-8")
        assert path.parent == tmp_path
        assert path.name.endswith("-vm-296.ps1")
        assert f'$DefaultWriterVariant = "{variant}"' in text
        assert f'$DefaultReleaseIsoUrl = "{url}"' in text
        assert '$DefaultInstallerLogToken = ""' in text
        encoded = re.search(r'\$DefaultPresetBase64 = "([a-zA-Z0-9+/=]+)"', text).group(1)
        preset = base64.b64decode(encoded, validate=True).decode("utf-8")
        assert "https://manager.invalid/beagle-api" in preset
        assert "beagle-usb-test" in preset
        profiles.add(preset)
    assert len(profiles) == 2


def test_native_usb_test_refuses_local_host(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("BEAGLE_CI_RUNNER", raising=False)
    with pytest.raises(SystemExit, match="GitHub-hosted Windows"):
        runpy.run_path(str(SCRIPT), run_name="__main__")


def test_diskpart_test_has_an_independent_runner_guard(tmp_path, monkeypatch):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("PowerShell is unavailable")
    monkeypatch.delenv("BEAGLE_CI_RUNNER", raising=False)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    writer = tmp_path / "mock.ps1"
    writer.write_text("throw 'writer unexpectedly executed'")
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT.with_suffix(".ps1")),
         str(writer), "installer"],
        capture_output=True, timeout=30, text=True,
    )
    assert result.returncode != 0
    assert "Only disposable GitHub-hosted" in result.stderr
    assert not list(tmp_path.glob("*.vhd"))
