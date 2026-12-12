"""Exercise the actual PowerShell parser, including on Linux CI runners."""

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
WRITER = ROOT / "thin-client-assistant" / "usb" / "pve-thin-client-usb-installer.ps1"
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="PowerShell is unavailable")


def test_windows_writer_parses_and_decodes_shell_quoted_profiles(tmp_path: Path) -> None:
    preset = tmp_path / "profile.env"
    preset.write_text("PVE_THIN_CLIENT_PRESET_VM_NAME='Sam'\"'\"'s desktop'\n", encoding="utf-8")
    check = tmp_path / "check.ps1"
    check.write_text(
        """
param($Source, $Preset)
$ErrorActionPreference = 'Stop'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$null, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
$definition = $ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Parse-PresetEnv'}, $true)
. ([scriptblock]::Create($definition.Extent.Text))
$values = Parse-PresetEnv -PresetPath $Preset
if ($values.PVE_THIN_CLIENT_PRESET_VM_NAME -ne "Sam's desktop") { throw "Invalid preset" }
""",
        encoding="utf-8",
    )
    subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(check), str(WRITER), str(preset)],
        check=True,
        timeout=30,
    )
