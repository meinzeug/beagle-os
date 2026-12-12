# Run only through test-thin-client-windows-usb.py. No disk number is accepted.
param(
    [Parameter(Mandatory = $true)][string]$Writer,
    [Parameter(Mandatory = $true)][ValidateSet("installer", "live")][string]$Variant
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:OS -ne 'Windows_NT' -or $env:GITHUB_ACTIONS -ne 'true' -or
    $env:BEAGLE_CI_RUNNER -ne 'github-hosted') {
    throw 'Only disposable GitHub-hosted Windows runners are supported.'
}
$directory = Split-Path -Parent (Resolve-Path -LiteralPath $Writer).Path
if ((Split-Path -Parent $directory) -ne (Resolve-Path -LiteralPath $env:RUNNER_TEMP).Path) {
    throw 'Expected a private test directory under RUNNER_TEMP.'
}
$vhd = Join-Path $directory ("{0}.vhd" -f [Guid]::NewGuid().ToString("N"))
$label = if ($Variant -eq "installer") { "BEAGLEOS" } else { "BEAGLELIVE" }
$cache = Join-Path $directory 'cache'
$create = Join-Path $directory "create-$Variant.txt"

# Only emulate the USB bus type. All storage operations and the writer's
# selections, prompts, safety checks, download, ISO mount and reads are real.
# Do not expose physical drives to the writer, including on an explicit lookup.
function Get-DisposableDisk {
    $image = Get-DiskImage -ImagePath $vhd
    if (-not $image.Attached -or $image.ImagePath -ne $vhd -or $image.Size -ne 8GB) {
        throw 'Test VHD disconnected or replaced.'
    }
    $disks = @($image | Storage\Get-Disk)
    if ($disks.Count -ne 1) { throw 'Expected one VHD.' }
    $disk = $disks[0]
    if ($disk.IsBoot -or $disk.IsSystem -or $disk.Number -eq 0 -or
        $disk.BusType -notin @('File Backed Virtual', 'Virtual') -or
        $disk.Size -ne 8GB -or $disk.LogicalSectorSize -ne 512 -or
        $image.DevicePath -ne "\\.\PhysicalDrive$($disk.Number)") {
        throw "Unexpected VHD geometry or identity ($($disk.BusType), $($disk.Size))."
    }
    return $disk
}

function Get-TestDigest {
    param([string]$File)
    $hash = & python -c "import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())" $File
    if ($LASTEXITCODE -ne 0 -or $hash -notmatch '^[0-9a-f]{64}$') { throw 'Cannot hash test file.' }
    return $hash
}

function Invoke-Writer {
    $original = Get-DisposableDisk
    if ($original.PartitionStyle -ne 'RAW' -or $original.IsReadOnly -or $original.IsOffline) {
        throw 'Expected a new blank writable VHD.'
    }
    function Get-Disk {
        [CmdletBinding()]
        param([int]$Number)
        $current = Get-DisposableDisk
        if (($PSBoundParameters.ContainsKey('Number') -and $Number -ne $current.Number) -or
            $current.Number -ne $original.Number -or $current.Path -ne $original.Path) {
            throw 'Test disk changed while writing.'
        }
        $view = $current | Select-Object Number, Path, SerialNumber, Size, LogicalSectorSize,
            FriendlyName, IsBoot, IsSystem, IsOffline, IsReadOnly, PartitionStyle, OperationalStatus,
            @{Name = "BusType"; Expression = {"USB"}}
        return $view
    }
    & $Writer -DiskNumber $original.Number -WorkingDirectory $cache -Force
}

try {
    if (Test-Path -LiteralPath $vhd) { throw 'VHD path already exists.' }
    @(
        ('create vdisk file="{0}" maximum=8192 type=expandable' -f $vhd),
        ('select vdisk file="{0}"' -f $vhd),
        'attach vdisk'
    ) | Set-Content -LiteralPath $create -Encoding Ascii
    & diskpart.exe /s $create
    if ($LASTEXITCODE -ne 0) { throw 'Unable to attach a fresh VHD.' }

    Invoke-Writer
    Dismount-DiskImage -ImagePath $vhd
    Mount-DiskImage -ImagePath $vhd -Access ReadOnly | Out-Null
    $disk = Get-DisposableDisk
    if (-not $disk.IsReadOnly) { throw 'Expected a read-only VHD after reconnect.' }
    $parts = @(Get-Partition -DiskNumber $disk.Number)
    if ($parts.Count -ne 1 -or $parts[0].Offset -ne 1MB -or -not $parts[0].IsActive) {
        throw 'Missing active partition at 1 MiB.'
    }
    $volume = $parts[0] | Get-Volume
    if ($volume.FileSystem -ne 'FAT32' -or $volume.FileSystemLabel -ne $label -or
        $volume.DriveLetter -notmatch '^[A-Za-z]$') { throw 'FAT32 volume not found.' }
    $target = "$($volume.DriveLetter):\"
    $iso = Join-Path $cache 'beagle-os-installer-amd64.iso'
    $source = Mount-DiskImage -ImagePath $iso -PassThru
    try {
        $root = "$(($source | Get-Volume).DriveLetter):\"
        $live = if ($Variant -eq 'live') { 'live' } else { 'pve-thin-client\live' }
        foreach ($name in @("SHA256SUMS", "vmlinuz", "initrd.img", "filesystem.squashfs")) {
            if ((Get-TestDigest (Join-Path $root "live\$name")) -ne
                (Get-TestDigest (Join-Path $target "$live\$name"))) {
                throw "Reread failed for $name."
            }
        }
        if ((Get-TestDigest (Join-Path $root 'winusb\bootx64.efi')) -ne
            (Get-TestDigest (Join-Path $target 'EFI\BOOT\BOOTX64.EFI'))) {
            throw 'Reread failed for EFI loader.'
        }
        $info = Get-Content -Raw -LiteralPath (Join-Path $target '.beagle-windows-usb.json') | ConvertFrom-Json
        if ($info.writer_variant -ne $Variant -or $info.preset_name -ne 'vm-296') {
            throw 'Unexpected USB profile.'
        }
        $bios = [IO.File]::Open("\\.\PhysicalDrive$($disk.Number)", 'Open', 'Read', 'ReadWrite')
        try {
            $bytes = [byte[]]::new(1MB)
            if ($bios.Read($bytes, 0, $bytes.Length) -ne $bytes.Length) { throw 'Truncated MBR area.' }
            foreach ($name in @('boot.img', 'core.img')) {
                $part = [IO.File]::ReadAllBytes((Join-Path $root "winusb\$name"))
                $offset = if ($name -eq 'boot.img') { 0 } else { 512 }
                $count = if ($name -eq 'boot.img') { 440 } else { $part.Length }
                if ([Convert]::ToBase64String($bytes, $offset, $count) -cne
                    [Convert]::ToBase64String($part, 0, $count)) { throw "Reread failed for $name." }
            }
        } finally { $bios.Dispose() }
    } finally { Dismount-DiskImage -ImagePath $iso }
    Write-Output "BEAGLE_WINDOWS_USB_REREAD_PASS $Variant"
} finally {
    if (Test-Path -LiteralPath $vhd) {
        if ((Get-DiskImage -ImagePath $vhd).Attached) { Dismount-DiskImage -ImagePath $vhd }
        Remove-Item -LiteralPath $vhd -Force
    }
}
