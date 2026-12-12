"""Exercise the actual PowerShell parser, including on Linux CI runners."""

import hashlib
import shlex
import shutil
import struct
import subprocess
from pathlib import Path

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


def run_writer_functions(tmp_path: Path, actions: str) -> None:
    harness = tmp_path / "exercise.ps1"
    harness.write_text(
        """
param($Source, $Root)
$ErrorActionPreference = 'Stop'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source, [ref]$null, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
foreach ($fn in $ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]}, $false)) {
    . ([scriptblock]::Create($fn.Extent.Text))
}
function Expect-Failure([scriptblock]$Action) {
    try { & $Action } catch { return }
    throw "Invalid input was accepted: $Action"
}
""" + actions,
        encoding="utf-8",
    )
    subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(harness), str(WRITER), str(tmp_path)],
        check=True,
        timeout=30,
    )


def test_windows_writer_protects_internal_or_swapped_disks_and_invalid_labels(tmp_path: Path) -> None:
    run_writer_functions(tmp_path, r"""
$device = [pscustomobject]@{
    Number = 3; Size = 8GB; Path = 'usb-1'; BusType = 'USB'; LogicalSectorSize = 512
    IsBoot = $false; IsSystem = $false; IsReadOnly = $false; IsOffline = $false; SerialNumber = 'one'
}
function Get-Disk { param([int]$Number) $device }
$expected = Get-UsbDiskIdentity 3
Assert-UsbDiskIdentity 3 $expected
foreach ($field in @('IsBoot', 'IsSystem', 'IsReadOnly', 'IsOffline')) {
    $device.$field = $true
    Expect-Failure { Get-UsbDiskIdentity 3 }
    $device.$field = $false
}
foreach ($bus in @('NVMe', 'Unknown', 'SATA')) {
    $device.BusType = $bus
    Expect-Failure { Get-UsbDiskIdentity 3 }
}
$device.BusType = 'USB'
$device.SerialNumber = 'two'
Expect-Failure { Assert-UsbDiskIdentity 3 $expected }
$device.SerialNumber = 'one'
$device.LogicalSectorSize = 4096
Expect-Failure { Get-UsbDiskIdentity 3 }
$device.LogicalSectorSize = 512
$Force = $true
function Get-AvailableDriveLetter { 'U' }
function Invoke-DiskPartScript { param([string[]]$Commands) $script:commandsUsed = $Commands }
function Get-Volume { [pscustomobject]@{FileSystem = 'FAT32'; FileSystemLabel = 'BEAGLEOS'} }
function Get-Partition { [pscustomobject]@{IsActive = $true; Offset = 1MB; DiskNumber = 3; DriveLetter = 'U'} }
Expect-Failure { Prepare-UsbDisk 3 "USB`nclean" $expected }
if ($commandsUsed) { throw "Invalid label passed to diskpart" }
$part = Prepare-UsbDisk 3 BEAGLEOS $expected
if ($part.DiskNumber -ne 3 -or $commandsUsed -notcontains 'create partition primary offset=1024') { throw "Wrong partition" }
$device.Size = 64GB
$part = Prepare-UsbDisk 3 BEAGLEOS (Get-UsbDiskIdentity 3)
if ($commandsUsed -notcontains 'create partition primary offset=1024 size=32000') { throw "FAT32 limit ignored" }
""")


def test_windows_writer_validates_download_and_replaces_partial_cache(tmp_path: Path) -> None:
    run_writer_functions(tmp_path, r"""
function Get-FileHash { throw 'Unavailable in this Windows PowerShell session.' }
$target = Join-Path $Root "download [1].iso"
[IO.File]::WriteAllText($target, 'partial')
$url = 'https://example.invalid/files/beagle-os-installer-amd64.iso'
$script:hits = 0
$script:content = 'abc'
$script:sum = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  beagle-os-installer-amd64.iso'
function Invoke-WebRequest {
    param([Uri]$Uri, [string]$OutFile, [switch]$UseBasicParsing, [int]$TimeoutSec)
    if ($Uri.AbsoluteUri -eq 'https://example.invalid/files/SHA256SUMS') {
        return @{Content = [Text.Encoding]::ASCII.GetBytes("$script:sum`r`n")}
    }
    if ($Uri.AbsoluteUri -ne $url) { throw "wrong URL" }
    $script:hits++
    [IO.File]::WriteAllText($OutFile, $script:content)
}
Download-Iso $url $target
Download-Iso $url $target
if ($script:hits -ne 1 -or [IO.File]::ReadAllText($target) -ne 'abc') { throw "bad cache" }
$script:sum += "`n" + $script:sum
Expect-Failure { Download-Iso $url $target }
$script:sum = ('0' * 64) + '  beagle-os-installer-amd64.iso'
Expect-Failure { Download-Iso $url $target }
if ((Get-ChildItem -LiteralPath $Root -Filter '*.part') -or [IO.File]::ReadAllText($target) -ne 'abc') {
    throw "Failed download left corrupt files"
}
""")


def test_windows_writer_builds_both_media_and_preserves_partition_table(tmp_path: Path) -> None:
    boot = tmp_path / "winusb"
    live = tmp_path / "live"
    live.mkdir()
    boot.mkdir()
    sector = bytearray(b"X" * 512)
    sector[510:] = b"\x55\xaa"
    struct.pack_into("<Q", sector, 92, 1)
    core = bytearray(b"Y" * 1100)
    struct.pack_into("<QHH", core, 500, 2, 2, 0x820)
    for folder, files in [
        (boot, {"boot.img": sector, "core.img": core, "bootx64.efi": b"EFI"}),
        (live, {"vmlinuz": b"kernel", "initrd.img": b"initrd", "filesystem.squashfs": b"rootfs"}),
    ]:
        manifest = ""
        for name, data in files.items():
            (folder / name).write_bytes(data)
            manifest += f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        (folder / "SHA256SUMS").write_text(manifest, encoding="ascii")
    password = """$NO_EXPANSION `date` Sam's "desk" \\ ok"""
    values = {
        "BEAGLE_STREAM_SERVER_USERNAME": "test",
        "BEAGLE_STREAM_SERVER_PASSWORD": password,
        "THINCLIENT_PASSWORD": password,
        "NETWORK_MODE": "static",
        "NETWORK_STATIC_ADDRESS": "192.0.2.2",
        "NETWORK_STATIC_PREFIX": "25",
        "NETWORK_GATEWAY": "192.0.2.1",
        "NETWORK_INTERFACE": "ens3",
        "HOSTNAME_VALUE": "beagle-test",
        "BEAGLE_STREAM_MODE": "broker",
    }
    profile = "".join(f"PVE_THIN_CLIENT_PRESET_{k}={shlex.quote(v)}\n" for k, v in values.items())
    (tmp_path / "profile.env").write_text(profile, encoding="utf-8")
    run_writer_functions(tmp_path, r"""
$profile = [Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $Root "profile.env")))
$expected = Test-InstallerIso $Root
$disk = [byte[]]::new(2MB)
$disk[440] = 17
$disk[446] = 128
$disk[450] = 12
$disk[455] = 8
$disk[510] = 0x55
$disk[511] = 0xaa
$disk[1MB] = 71
$stream = [IO.MemoryStream]::new($disk)
Expect-Failure { Get-FatVolumeUuid $stream 1MB }
[BitConverter]::GetBytes([UInt16]512).CopyTo($disk, 1MB + 11)
[BitConverter]::GetBytes([UInt32]0x2a11b033).CopyTo($disk, 1MB + 67)
[Text.Encoding]::ASCII.GetBytes('FAT32   ').CopyTo($disk, 1MB + 82)
$disk[1MB + 510] = 0x55
$disk[1MB + 511] = 0xaa
$uuid = Get-FatVolumeUuid $stream 1MB
if ($uuid -cne '2A11-B033') { throw 'Incorrect FAT volume serial' }
$boot = Join-Path $Root "winusb"
Expect-Failure { Write-BiosBootCode $stream $boot 512 }
$disk[446] = 0
Expect-Failure { Write-BiosBootCode $stream $boot 1MB }
if ($disk[0] -ne 0 -or $disk[512] -ne 0) { throw "Bad partition was overwritten" }
$disk[446] = 128
Write-BiosBootCode $stream $boot 1MB
[IO.File]::WriteAllBytes((Join-Path $Root "stick.bin"), $disk)
$stream.Dispose()
Expect-Failure { Assert-UsbProfile 'live' '' }
$invalid = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('PVE_THIN_CLIENT_PRESET_DEFAULT_MODE=BEAGLE_STREAM_CLIENT'))
Expect-Failure { Assert-UsbProfile 'live' $invalid }
$values = Parse-PresetEnv -Encoded $profile
Expect-Failure { Get-LiveBootNetwork $values 'name extra=1' }
$values.PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_PREFIX = '42'
Expect-Failure { Get-LiveBootNetwork $values 'beagle-test' }
foreach ($variant in @('installer', 'live')) {
    $target = Join-Path $Root "writer-$variant"
    Assert-UsbProfile $variant $profile
    Build-InstallerUsb $Root $target $variant $profile $uuid
    Assert-UsbContents $target $variant $profile $expected
    [IO.File]::WriteAllText((Join-Path $target 'EFI/BOOT/BOOTX64.EFI'), 'broken')
    Expect-Failure { Assert-UsbContents $target $variant $profile $expected }
}
$manifest = Join-Path $Root 'live/SHA256SUMS'
[IO.File]::AppendAllText($manifest,[IO.File]::ReadAllText($manifest))
Expect-Failure { Test-InstallerIso $Root }
""")
    raw = (tmp_path / "stick.bin").read_bytes()
    assert raw[:440] == sector[:440]
    assert raw[440] == 17 and raw[446] == 128 and raw[450] == 12 and raw[455] == 8
    assert raw[510:512] == b"\x55\xaa"
    assert raw[512:1612] == core and raw[1048576] == 71
    for variant, path in (("live", "live"), ("installer", "pve-thin-client/live")):
        target = tmp_path / f"writer-{variant}"
        assert (target / path / "preset.env").read_bytes() == profile.encode()
        grub = (target / "boot/grub/grub.cfg").read_bytes()
        assert grub.startswith(b"if ") and b"\r" not in grub
        assert f"linux /{path}/vmlinuz".encode() in grub
        if variant == "live":
            assert b"live-media=/dev/disk/by-uuid/2A11-B033" in grub
            assert b"pve_thin_client.network_tui=1" in grub
            assert b"ip=192.0.2.2::192.0.2.1:255.255.255.128:beagle-test:ens3:none" in grub
    state = tmp_path / "writer-live/pve-thin-client/state"
    assert 'PVE_THIN_CLIENT_CONNECTION_METHOD="broker"' in (state / "thinclient.conf").read_text()
    canonical = (ROOT / "thin-client-assistant/installer/write-config.sh").read_text()
    for path in state.iterdir():
        expected = canonical.split(f'/{path.name}"', 1)[1].split("\nEOF", 1)[0]
        names = {line.split("=")[0] for line in expected.splitlines() if line.startswith("PVE_THIN_CLIENT_")}
        actual = {line.split("=")[0] for line in path.read_text().splitlines() if line.startswith("PVE_THIN_CLIENT_")}
        assert names and actual == names
        assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    if shutil.which("bash"):
        assert subprocess.check_output(
            ["bash", "-c", 'source "$1" && printf %s "$PVE_THIN_CLIENT_RUNTIME_PASSWORD"', "test", state / "local-auth.env"],
            text=True,
        ) == password
