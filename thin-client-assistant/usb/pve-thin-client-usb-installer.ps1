[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [int]$DiskNumber = -1,
    [switch]$ListDisks,
    [switch]$Force,
    [string]$UsbLabel = "",
    [string]$WorkingDirectory = "",
    [string]$ReleaseIsoUrl = "",
    [string]$WriterVariant = "",
    [string]$PresetName = "",
    [string]$PresetBase64 = "",
    [string]$InstallerLogUrl = "",
    [string]$InstallerLogToken = "",
    [string]$InstallerLogSessionId = ""
)

$ErrorActionPreference = "Stop"

$DefaultReleaseIsoUrl = "__BEAGLE_DEFAULT_RELEASE_ISO_URL__"
$DefaultWriterVariant = "__BEAGLE_DEFAULT_WRITER_VARIANT__"
$DefaultPresetName = "__BEAGLE_DEFAULT_PRESET_NAME__"
$DefaultPresetBase64 = "__BEAGLE_DEFAULT_PRESET_B64__"
$DefaultInstallerLogUrl = "__BEAGLE_DEFAULT_INSTALLER_LOG_URL__"
$DefaultInstallerLogToken = "__BEAGLE_DEFAULT_INSTALLER_LOG_TOKEN__"
$DefaultInstallerLogSessionId = "__BEAGLE_DEFAULT_INSTALLER_LOG_SESSION_ID__"
$script:BeagleInstallerStage = "init"

function Write-Step {
    param([string]$Message)
    Write-Host ("[Beagle OS] {0}" -f $Message)
}

function Send-InstallerLog {
    param(
        [string]$Event,
        [string]$Stage = $script:BeagleInstallerStage,
        [string]$Status = "info",
        [string]$Message = "",
        [hashtable]$Details = @{}
    )

    if ([string]::IsNullOrWhiteSpace($InstallerLogUrl) -or [string]::IsNullOrWhiteSpace($InstallerLogToken)) {
        return
    }

    try {
        $body = [ordered]@{
            session_id = $InstallerLogSessionId
            event = $Event
            stage = $Stage
            status = $Status
            message = $Message
            script = [IO.Path]::GetFileName($PSCommandPath)
            writer_variant = $WriterVariant
            details = $Details
        } | ConvertTo-Json -Depth 5
        Invoke-RestMethod `
            -Uri $InstallerLogUrl `
            -Method Post `
            -Headers @{ Authorization = ("Bearer {0}" -f $InstallerLogToken) } `
            -ContentType "application/json" `
            -Body $body `
            -TimeoutSec 5 | Out-Null
    } catch {
        # Installer logging must never block USB provisioning.
    }
}

function Resolve-WriterVariant {
    param(
        [string]$RequestedVariant,
        [string]$DefaultVariant
    )

    $candidate = [string]$RequestedVariant
    if ([string]::IsNullOrWhiteSpace($candidate)) {
        $candidate = [string]$DefaultVariant
    }
    if ([string]::IsNullOrWhiteSpace($candidate) -or $candidate -like "__BEAGLE_DEFAULT_*") {
        $scriptName = [IO.Path]::GetFileName($PSCommandPath)
        if ($scriptName -match 'live-usb') {
            $candidate = 'live'
        } else {
            $candidate = 'installer'
        }
    }
    $normalized = $candidate.Trim().ToLowerInvariant()
    if ($normalized -notin @('installer', 'live')) {
        throw "Unsupported WriterVariant: $candidate"
    }
    return $normalized
}

if ([string]::IsNullOrWhiteSpace($ReleaseIsoUrl)) {
    $ReleaseIsoUrl = $DefaultReleaseIsoUrl
}
if ([string]::IsNullOrWhiteSpace($PresetName)) {
    $PresetName = $DefaultPresetName
}
if ([string]::IsNullOrWhiteSpace($PresetBase64)) {
    $PresetBase64 = $DefaultPresetBase64
}
if ([string]::IsNullOrWhiteSpace($InstallerLogUrl)) {
    $InstallerLogUrl = $DefaultInstallerLogUrl
}
if ([string]::IsNullOrWhiteSpace($InstallerLogToken)) {
    $InstallerLogToken = $DefaultInstallerLogToken
}
if ([string]::IsNullOrWhiteSpace($InstallerLogSessionId)) {
    $InstallerLogSessionId = $DefaultInstallerLogSessionId
}
if ($InstallerLogUrl -like "__BEAGLE_DEFAULT_*") {
    $InstallerLogUrl = ""
}
if ($InstallerLogToken -like "__BEAGLE_DEFAULT_*") {
    $InstallerLogToken = ""
}
if ($InstallerLogSessionId -like "__BEAGLE_DEFAULT_*") {
    $InstallerLogSessionId = ""
}
if ($PresetBase64 -like "__BEAGLE_DEFAULT_*") { $PresetBase64 = "" }
if ($PresetName -like "__BEAGLE_DEFAULT_*") { $PresetName = "" }
if ($ReleaseIsoUrl -like "__BEAGLE_DEFAULT_*") { $ReleaseIsoUrl = "" }
$WriterVariant = Resolve-WriterVariant -RequestedVariant $WriterVariant -DefaultVariant $DefaultWriterVariant
if ([string]::IsNullOrWhiteSpace($UsbLabel)) {
    $UsbLabel = if ($WriterVariant -eq "live") { "BEAGLELIVE" } else { "BEAGLEOS" }
}

trap {
    Send-InstallerLog -Event "script_failed" -Stage $script:BeagleInstallerStage -Status "error" -Message $_.Exception.Message
    break
}

Send-InstallerLog -Event "script_started" -Stage "init" -Status "ok" -Message "Windows USB writer script started"

function Assert-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Administratorrechte sind erforderlich. PowerShell als Administrator starten."
    }
}

function Test-UsbDisk {
    param($Disk)
    # Get-Disk can return internal NVMe/SATA disks for explicit -DiskNumber.
    return $null -ne $Disk -and $Disk.Number -ge 0 -and $Disk.Size -ge 4GB -and
        $Disk.BusType -in @("USB", "SD", "MMC") -and $Disk.LogicalSectorSize -eq 512 -and
        -not ($Disk.IsBoot -or $Disk.IsSystem -or $Disk.IsReadOnly -or $Disk.IsOffline) -and
        -not [string]::IsNullOrWhiteSpace($Disk.Path)
}

function Get-UsbDiskIdentity {
    param([int]$Number)
    $disk = Get-Disk -Number $Number -ErrorAction Stop
    if (-not (Test-UsbDisk $disk)) {
        throw "Bitte ein beschreibbares USB- oder SD-Medium ab 4 GiB mit 512-Byte-Sektoren auswaehlen."
    }
    # PartitionStyle and the MBR disk signature change during formatting.
    return ($disk.Number, $disk.Path, $disk.SerialNumber, $disk.BusType, $disk.Size -join "|")
}

function Assert-UsbDiskIdentity {
    param([int]$Number, [string]$Expected)
    if ((Get-UsbDiskIdentity $Number) -cne $Expected) {
        throw "Das USB-Ziel hat sich geaendert. Vorgang abgebrochen."
    }
}

function Get-UsbDiskCandidates {
    return @(Get-Disk | Where-Object { Test-UsbDisk $_ } | Sort-Object Number)
}

function Show-DiskTable {
    $table = Get-UsbDiskCandidates | Select-Object Number, FriendlyName, BusType, PartitionStyle,
        @{ Name = "SizeGB"; Expression = { [Math]::Round($_.Size / 1GB, 1) } },
        IsBoot, IsSystem, IsReadOnly, OperationalStatus
    if (-not $table) {
        Write-Host "Keine passenden USB-Zielmedien gefunden."
        return
    }
    $table | Format-Table -AutoSize | Out-Host
}

function Resolve-WorkingDirectory {
    if (-not [string]::IsNullOrWhiteSpace($WorkingDirectory)) {
        New-Item -ItemType Directory -Path $WorkingDirectory -Force | Out-Null
        return (Resolve-Path -LiteralPath $WorkingDirectory).Path
    }
    $root = Join-Path $env:TEMP "beagle-usb"
    New-Item -ItemType Directory -Path $root -Force | Out-Null
    $leaf = "run-{0}" -f ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    $path = Join-Path $root $leaf
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    return $path
}

function Get-BeagleSha256 {
    param([string]$Path)
    # Windows PowerShell may lack the Get-FileHash module function. Read the
    # whole file as a stream and release the handle before moving or mounting it.
    $stream = [IO.File]::OpenRead($Path)
    try {
        $algorithm = [Security.Cryptography.SHA256]::Create()
        try {
            return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace("-", "")
        } finally {
            $algorithm.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

function Download-Iso {
    param([string]$Url, [string]$TargetPath)
    $script:BeagleInstallerStage = "iso_download"
    $uri = [Uri]$Url
    if (-not $uri.IsAbsoluteUri -or $uri.Scheme -notin @("http", "https")) {
        throw "Ungueltige ISO-URL."
    }
    $name = [IO.Path]::GetFileName($uri.AbsolutePath)
    $sumUrl = [Uri]::new($uri, "SHA256SUMS")
    $content = (Invoke-WebRequest -Uri $sumUrl -UseBasicParsing -TimeoutSec 60).Content
    if ($content -is [byte[]]) { $content = [Text.Encoding]::ASCII.GetString($content) }
    $pattern = "(?m)^([a-fA-F0-9]{64}) [ *]" + [regex]::Escape($name) + "\r?$"
    $entries = [regex]::Matches($content, $pattern)
    if ($entries.Count -ne 1) { throw "Eindeutige SHA256-Pruefsumme fuer das ISO fehlt." }
    $expected = $entries[0].Groups[1].Value
    if ((Test-Path -LiteralPath $TargetPath -PathType Leaf) -and
        (Get-BeagleSha256 $TargetPath) -eq $expected) {
        Write-Step "Verwende bereits geprueftes ISO."
        Send-InstallerLog -Event "iso_download_cached" -Stage $script:BeagleInstallerStage -Status "ok"
        return
    }

    $partial = "$TargetPath.$([Guid]::NewGuid().ToString('N')).part"
    Write-Step "Lade Beagle OS Installer ISO herunter ..."
    Send-InstallerLog -Event "iso_download_started" -Stage $script:BeagleInstallerStage -Status "running"
    try {
        Invoke-WebRequest -Uri $uri -OutFile $partial -UseBasicParsing
        if ((Get-BeagleSha256 $partial) -ne $expected) {
            throw "ISO-Pruefsumme stimmt nicht. Bitte Download erneut starten."
        }
        Move-Item -LiteralPath $partial -Destination $TargetPath -Force
        Send-InstallerLog -Event "iso_download_completed" -Stage $script:BeagleInstallerStage -Status "ok"
    } finally {
        Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
    }
}

function Get-MountedIsoLetter {
    param([string]$ImagePath)
    $mount = Mount-DiskImage -ImagePath $ImagePath -StorageType ISO -PassThru
    try {
        for ($i = 0; $i -lt 30; $i++) {
            $volume = $mount | Get-Volume -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($volume -and $volume.DriveLetter -match '^[A-Za-z]$') {
                return @{ DiskImage = $mount; DriveLetter = ("{0}:\" -f $volume.DriveLetter) }
            }
            Start-Sleep -Seconds 1
        }
        throw "Das ISO hat keinen Laufwerksbuchstaben erhalten."
    } catch {
        Dismount-DiskImage -ImagePath $ImagePath -ErrorAction SilentlyContinue | Out-Null
        throw
    }
}

function Get-VerifiedHashes {
    param([string]$Directory, [string[]]$Names)
    $manifestPath = Join-Path $Directory "SHA256SUMS"
    $hashes = @{}
    foreach ($line in Get-Content -LiteralPath $manifestPath -Encoding ASCII -ErrorAction Stop) {
        if ($line -notmatch '^([a-fA-F0-9]{64}) [ *]([a-zA-Z0-9_.-]+)$' -or
            $Matches[2] -notin $Names -or $hashes.ContainsKey($Matches[2])) {
            throw "Ungueltige oder doppelte Eintraege in $manifestPath."
        }
        $hashes[$Matches[2]] = $Matches[1]
    }
    if ($hashes.Count -ne $Names.Count) { throw "Unvollstaendige Pruefsummen in $manifestPath." }
    foreach ($name in $Names) {
        $path = Join-Path $Directory $name
        $file = Get-Item -LiteralPath $path -ErrorAction Stop
        if ($file.Length -le 0 -or $file.Length -ge 4GB -or
            (Get-BeagleSha256 $path) -ne $hashes[$name]) {
            throw "Fehlerhafte oder fuer FAT32 ungeeignete Datei $name."
        }
    }
    return $hashes
}

function Test-InstallerIso {
    param([string]$SourceDrive)
    $boot = Join-Path $SourceDrive "winusb"
    if (-not (Test-Path -LiteralPath (Join-Path $boot "SHA256SUMS") -PathType Leaf)) {
        throw "Dieses ISO enthaelt keine Windows-USB-Bootdateien. Bitte das aktuelle ISO verwenden."
    }
    $liveHashes = Get-VerifiedHashes (Join-Path $SourceDrive "live") @("vmlinuz", "initrd.img", "filesystem.squashfs")
    $bootHashes = Get-VerifiedHashes $boot @("boot.img", "core.img", "bootx64.efi")
    $null = Get-BiosImages $boot
    return @{ Live = $liveHashes; Boot = $bootHashes }
}

function Invoke-DiskPartScript {
    param([string[]]$Commands)

    $scriptPath = Join-Path $env:TEMP ("beagle-diskpart-{0}.txt" -f ([Guid]::NewGuid().ToString("N")))
    try {
        [IO.File]::WriteAllLines($scriptPath, $Commands, [Text.Encoding]::ASCII)
        $output = & diskpart /s $scriptPath 2>&1
        $exitCode = $LASTEXITCODE
        if ($exitCode -ne 0) {
            throw "diskpart ist fehlgeschlagen (ExitCode $exitCode): $($output -join '; ')"
        }
        return $output
    } finally {
        Remove-Item -LiteralPath $scriptPath -Force -ErrorAction SilentlyContinue
    }
}

function Get-AvailableDriveLetter {
    $used = @(
        Get-Volume |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_.DriveLetter) } |
            ForEach-Object { ([string]$_.DriveLetter).ToUpperInvariant() }
    )
    foreach ($candidate in @("U", "V", "W", "X", "Y", "Z", "T", "S", "R", "Q", "P")) {
        if ($used -notcontains $candidate) {
            return $candidate
        }
    }
    throw "Kein freier Laufwerksbuchstabe fuer den USB-Datentraeger gefunden."
}

function Prepare-UsbDisk {
    param([int]$TargetDiskNumber, [string]$Label, [string]$Expected)
    if ($Label -notmatch '\A[A-Za-z0-9_-]{1,11}\z') { throw "Ungueltige FAT32-Bezeichnung." }
    $script:BeagleInstallerStage = "usb_prepare"
    Assert-UsbDiskIdentity $TargetDiskNumber $Expected
    $disk = Get-Disk -Number $TargetDiskNumber -ErrorAction Stop
    Write-Step ("Bereite USB-Datentraeger {0} ({1}, {2:N1} GiB) vor ..." -f $TargetDiskNumber, $disk.FriendlyName, ($disk.Size / 1GB))
    Send-InstallerLog -Event "usb_prepare_started" -Stage $script:BeagleInstallerStage -Status "running" -Message ("disk={0}" -f $TargetDiskNumber)
    if (-not $Force) {
        $confirmation = Read-Host ("Alle Daten auf Datentraeger {0} werden geloescht. Zum Fortfahren YES eingeben" -f $TargetDiskNumber)
        if ($confirmation -cne "YES") { throw "Abgebrochen." }
    }
    $driveLetter = Get-AvailableDriveLetter
    $partitionCommand = "create partition primary offset=1024"
    if ($disk.Size -gt 32GB) {
        # Older Windows versions cannot format larger FAT32 volumes.
        $partitionCommand += " size=32000"
        Write-Step "Fuer FAT32 werden 32000 MiB verwendet. Der restliche Speicher bleibt frei."
    }
    Assert-UsbDiskIdentity $TargetDiskNumber $Expected
    Invoke-DiskPartScript @(
        "select disk $TargetDiskNumber",
        "clean",
        "convert mbr",
        $partitionCommand,
        "active",
        "format fs=fat32 quick label=$Label",
        "assign letter=$driveLetter"
    ) | Out-Null

    for ($i = 0; $i -lt 30; $i++) {
        $volume = Get-Volume -DriveLetter $driveLetter -ErrorAction SilentlyContinue
        $partition = Get-Partition -DriveLetter $driveLetter -ErrorAction SilentlyContinue
        if ($volume -and $partition) {
            if ($partition.DiskNumber -ne $TargetDiskNumber -or -not $partition.IsActive -or
                $partition.Offset -ne 1MB -or $volume.FileSystem -ne "FAT32" -or $volume.FileSystemLabel -ne $Label) {
                throw "Die formatierte Partition stimmt nicht mit dem USB-Ziel ueberein."
            }
            Assert-UsbDiskIdentity $TargetDiskNumber $Expected
            Send-InstallerLog -Event "usb_prepare_completed" -Stage $script:BeagleInstallerStage -Status "ok" -Message ("drive={0}:" -f $driveLetter)
            return $partition
        }
        Start-Sleep -Seconds 1
    }
    throw "Laufwerk $driveLetter`: konnte nicht bestaetigt werden."
}

function Get-BiosImages {
    param([string]$BootFolder)
    $boot = [IO.File]::ReadAllBytes((Join-Path $BootFolder "boot.img"))
    $core = [IO.File]::ReadAllBytes((Join-Path $BootFolder "core.img"))
    if ($boot.Length -ne 512 -or $boot[510] -ne 0x55 -or $boot[511] -ne 0xaa -or
        [BitConverter]::ToUInt64($boot, 92) -ne 1 -or $core.Length -le 512 -or $core.Length -gt (1MB - 512) -or
        [BitConverter]::ToUInt64($core, 500) -ne 2 -or
        [BitConverter]::ToUInt16($core, 508) -ne ([Math]::Ceiling($core.Length / 512) - 1) -or
        [BitConverter]::ToUInt16($core, 510) -ne 0x820) {
        throw "Die GRUB-Bootdateien sind mit diesem USB-Layout nicht kompatibel."
    }
    return @{ Boot = $boot; Core = $core }
}

function Write-BiosBootCode {
    param([IO.Stream]$Disk, [string]$BootFolder, [UInt64]$PartitionOffset)
    $images = Get-BiosImages $BootFolder
    $size = 512 + 512 * [Math]::Ceiling($images.Core.Length / 512)
    $buffer = [byte[]]::new($size)
    $Disk.Position = 0
    if ($PartitionOffset -ne 1MB -or $size -gt $PartitionOffset -or
        $Disk.Read($buffer, 0, 512) -ne 512 -or $buffer[510] -ne 0x55 -or $buffer[511] -ne 0xaa -or
        $buffer[446] -ne 0x80 -or $buffer[450] -notin @(0x0b, 0x0c) -or
        [BitConverter]::ToUInt32($buffer, 454) * 512 -ne $PartitionOffset -or
        $buffer[466] -ne 0 -or $buffer[482] -ne 0 -or $buffer[498] -ne 0) {
        throw "Kein eindeutiges aktives MBR/FAT32-Ziel mit 1 MiB Bootbereich."
    }
    # Keep DiskPart's disk signature, partition table and MBR end marker.
    [Array]::Copy($images.Boot, 0, $buffer, 0, 440)
    [Array]::Copy($images.Core, 0, $buffer, 512, $images.Core.Length)
    $Disk.Position = 512
    $Disk.Write($buffer, 512, $size - 512)
    $Disk.Position = 0
    $Disk.Write($buffer, 0, 512)
    if ($Disk -is [IO.FileStream]) { $Disk.Flush($true) } else { $Disk.Flush() }
    $actual = [byte[]]::new($size)
    $Disk.Position = 0
    if ($Disk.Read($actual, 0, $size) -ne $size -or
        [Convert]::ToBase64String($actual) -cne [Convert]::ToBase64String($buffer)) {
        throw "Ruecklesen des BIOS-Bootbereichs fehlgeschlagen."
    }
}

function Get-FatVolumeUuid {
    param([IO.Stream]$Disk, [UInt64]$PartitionOffset)
    $vbr = [byte[]]::new(512)
    $Disk.Position = $PartitionOffset
    if ($Disk.Read($vbr, 0, 512) -ne 512 -or $vbr[510] -ne 0x55 -or $vbr[511] -ne 0xaa -or
        [BitConverter]::ToUInt16($vbr, 11) -ne 512 -or
        [Text.Encoding]::ASCII.GetString($vbr, 82, 8) -ne "FAT32   ") {
        throw "Die FAT32-Startpartition konnte nicht gelesen werden."
    }
    # Linux blkid renders the FAT32 volume serial as XXXX-XXXX.
    return ("{0:X4}-{1:X4}" -f [BitConverter]::ToUInt16($vbr, 69), [BitConverter]::ToUInt16($vbr, 67))
}

function Install-UsbBootCode {
    param($Partition, [string]$Expected, [string]$BootFolder)
    $number = [int]$Partition.DiskNumber
    Assert-UsbDiskIdentity $number $Expected
    $drive = [IO.File]::Open("\\.\PhysicalDrive$number", [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::ReadWrite)
    try {
        Assert-UsbDiskIdentity $number $Expected
        $uuid = Get-FatVolumeUuid $drive $Partition.Offset
        Write-BiosBootCode $drive $BootFolder $Partition.Offset
        return $uuid
    } finally {
        $drive.Dispose()
    }
}

function Copy-IsoFile {
    param(
        [string]$SourceDrive,
        [string]$RelativePath,
        [string]$TargetPath
    )
    $sourcePath = Join-Path $SourceDrive $RelativePath
    if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
        throw "Fehlende ISO-Datei $RelativePath."
    }
    $parent = Split-Path -Parent $TargetPath
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    Copy-Item -LiteralPath $sourcePath -Destination $TargetPath -Force
}

function Write-PresetFiles {
    param(
        [string]$TargetDrive,
        [string]$PresetBase64Value,
        [string]$Variant
    )
    if ([string]::IsNullOrWhiteSpace($PresetBase64Value)) {
        return
    }
    $bytes = [Convert]::FromBase64String($PresetBase64Value)
    $presetDir = Join-Path $TargetDrive "pve-thin-client"
    New-Item -ItemType Directory -Path $presetDir -Force | Out-Null
    [IO.File]::WriteAllBytes((Join-Path $presetDir "preset.env"), $bytes)

    $secondaryPresetPath = if ($Variant -eq "live") {
        Join-Path $TargetDrive "live\preset.env"
    } else {
        Join-Path $TargetDrive "pve-thin-client\live\preset.env"
    }
    $secondaryDir = Split-Path -Parent $secondaryPresetPath
    New-Item -ItemType Directory -Path $secondaryDir -Force | Out-Null
    [IO.File]::WriteAllBytes($secondaryPresetPath, $bytes)
}

function Parse-PresetEnv {
    param([string]$PresetPath, [string]$Encoded)
    $utf8 = [Text.UTF8Encoding]::new($false, $true)
    if ($PresetPath) {
        $text = [IO.File]::ReadAllText($PresetPath, $utf8)
    } else {
        $text = $utf8.GetString([Convert]::FromBase64String($Encoded))
    }
    $result = @{}
    foreach ($rawLine in $text.Split("`n")) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#")) { continue }
        if ($line -cnotmatch '^(PVE_THIN_CLIENT_PRESET_[A-Z0-9_]+)=(.*)$' -or
            $result.ContainsKey($Matches[1]) -or $line.Contains([char]0)) {
            throw "Ungueltige oder doppelte Zeile im VM-Profil."
        }
        $key = $Matches[1]
        $value = $Matches[2]
        # The dashboard serializes each assignment using Python shlex.quote.
        if ($value.Length -ge 2 -and $value.StartsWith("'") -and $value.EndsWith("'")) {
            $value = $value.Substring(1, $value.Length - 2)
            $quotedApostrophe = "'`"'`"'"
            if ($value.Replace($quotedApostrophe, "").Contains("'")) { throw "Ungueltige Profilwerte." }
            $value = $value.Replace($quotedApostrophe, "'")
        } elseif ($value -cnotmatch '^[a-zA-Z0-9_@%+=:,./-]*$') {
            throw "Ungueltige Profilwerte."
        }
        $result[$key] = $value
    }
    if ($result.Count -eq 0) { throw "Leeres VM-Profil." }
    return $result
}

function Get-LiveBootNetwork {
    param([hashtable]$Preset, [string]$ComputerName)
    $networkMode = Get-PresetValue $Preset "PVE_THIN_CLIENT_PRESET_NETWORK_MODE" "dhcp"
    $interface = Get-PresetValue $Preset "PVE_THIN_CLIENT_PRESET_NETWORK_INTERFACE" "eth0"
    if ($ComputerName -notmatch '\A[a-z0-9][a-z0-9.-]*\z' -or $interface -notmatch '\A[a-z0-9_.:-]+\z') {
        throw "Ungueltiger Hostname oder ungueltige Netzwerkschnittstelle."
    }
    # DHCP runs in the runtime network menu after wireless devices are available.
    if ($networkMode -eq "dhcp") { return "ip=none" }
    $address = Get-PresetValue $Preset "PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_ADDRESS"
    $gateway = Get-PresetValue $Preset "PVE_THIN_CLIENT_PRESET_NETWORK_GATEWAY"
    $prefix = Get-PresetValue $Preset "PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_PREFIX" "24"
    if ($networkMode -ne "static" -or $prefix -notmatch '^(?:[0-9]|[12][0-9]|3[0-2])$' -or -not $address) {
        throw "Ungueltige statische Netzwerkkonfiguration."
    }
    foreach ($value in @($address, $gateway)) {
        if ($value -and ($value -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or
            ([Net.IPAddress]::Parse($value)).ToString() -ne $value)) {
            throw "Ungueltige IPv4-Adresse."
        }
    }
    $bits = ("1" * [int]$prefix).PadRight(32, "0")
    $mask = (0..3 | ForEach-Object { [Convert]::ToByte($bits.Substring(8 * $_, 8), 2) }) -join "."
    return ("ip={0}::{1}:{2}:{3}:{4}:none" -f $address, $gateway, $mask, $ComputerName, $interface)
}

function Assert-UsbProfile {
    param([string]$Variant, [string]$PresetBase64Value)
    if (-not $PresetBase64Value) {
        if ($Variant -eq "live") { throw "Fuer einen Live-Stick wird ein VM-Profil benoetigt." }
        return
    }
    $values = Parse-PresetEnv -Encoded $PresetBase64Value
    if ((Get-PresetValue $values "PVE_THIN_CLIENT_PRESET_DEFAULT_MODE" "BEAGLE_STREAM_CLIENT") -ne "BEAGLE_STREAM_CLIENT") {
        throw "Nicht unterstuetzter Verbindungsmodus."
    }
    if ($Variant -eq "live") {
        foreach ($field in @("BEAGLE_STREAM_SERVER_USERNAME", "BEAGLE_STREAM_SERVER_PASSWORD", "THINCLIENT_PASSWORD")) {
            if (-not (Get-PresetValue $values "PVE_THIN_CLIENT_PRESET_$field")) {
                throw "Im Live-Profil fehlt $field."
            }
        }
        $name = Get-PresetValue $values "PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE" "beagle-live"
        $null = Get-LiveBootNetwork $values $name
    }
}

function Get-PresetValue {
    param(
        [hashtable]$Preset,
        [string]$Key,
        [string]$Default = ""
    )
    if ($Preset.ContainsKey($Key) -and -not [string]::IsNullOrWhiteSpace([string]$Preset[$Key])) {
        return [string]$Preset[$Key]
    }
    return [string]$Default
}

function Write-LiveRuntimeState {
    param(
        [string]$TargetDrive,
        [string]$PresetBase64Value
    )

    if ([string]::IsNullOrWhiteSpace($PresetBase64Value)) {
        throw "Live USB creation requires an embedded VM preset."
    }

    $values = Parse-PresetEnv -Encoded $PresetBase64Value
    $stateDir = Join-Path $TargetDrive "pve-thin-client\state"
    New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
    $mode = Get-PresetValue $values "PVE_THIN_CLIENT_PRESET_DEFAULT_MODE" "BEAGLE_STREAM_CLIENT"
    $method = if ($values.PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_MODE -eq "broker") { "broker" } else { "direct" }
    # Values in these files are double-quoted Bash assignments. Preserve
    # punctuation in passwords and profile names without expanding it.
    $preset = @{}
    foreach ($key in $values.Keys) {
        $preset[$key] = $values[$key].Replace('\', '\\').Replace('"', '\"').Replace('`', '\`').Replace('$', '\$')
    }

    $thinclientConf = @(
        '# pve-thin-client runtime configuration'
        ('PVE_THIN_CLIENT_MODE="{0}"' -f $mode)
        ('PVE_THIN_CLIENT_RUNTIME_USER="thinclient"' )
        ('PVE_THIN_CLIENT_AUTOSTART="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_AUTOSTART" "1"))
        ('PVE_THIN_CLIENT_PROFILE_NAME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_PROFILE_NAME" "default"))
        ('PVE_THIN_CLIENT_HOSTNAME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE" "beagle-live"))
        ('PVE_THIN_CLIENT_CONNECTION_METHOD="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_CONNECTION_METHOD" $method))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_HOST="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_HOST"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_LOCAL_HOST="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_LOCAL_HOST"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PORT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_PORT"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_APP="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_APP" "Desktop"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BIN="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_BIN" "beagle-stream-client"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RESOLUTION="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_RESOLUTION" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FPS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_FPS" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_BITRATE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_BITRATE" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_CODEC="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_VIDEO_CODEC" "H.264"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VIDEO_DECODER="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_VIDEO_DECODER" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_CLIENT_HOST="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_CLIENT_HOST"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_PACKET_SIZE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_PACKET_SIZE" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUTO_QUALITY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_AUTO_QUALITY" "1"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_DISPLAY_MODE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_DISPLAY_MODE" "windowed"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_FRAME_PACING="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_FRAME_PACING" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_VSYNC="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_VSYNC" "auto"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_DISABLE_VULKAN="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_DISABLE_VULKAN" "1"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_RENDER_DRIVER="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_RENDER_DRIVER" "opengl"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_SERVER_API_URL="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_FALLBACK_BEAGLE_STREAM_SERVER_API_URL"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_AUDIO_CONFIG" "stereo"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_ABSOLUTE_MOUSE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_ABSOLUTE_MOUSE" "1"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_QUIT_AFTER="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_CLIENT_QUIT_AFTER" "0"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_API_URL="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_API_URL"))
        ('PVE_THIN_CLIENT_BEAGLE_SCHEME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_SCHEME" "https"))
        ('PVE_THIN_CLIENT_BEAGLE_HOST="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_HOST"))
        ('PVE_THIN_CLIENT_BEAGLE_PORT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_PORT" "8006"))
        ('PVE_THIN_CLIENT_BEAGLE_NODE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_NODE"))
        ('PVE_THIN_CLIENT_BEAGLE_VMID="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_VMID"))
        ('PVE_THIN_CLIENT_BEAGLE_REALM="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_REALM" "pam"))
        ('PVE_THIN_CLIENT_BEAGLE_VERIFY_TLS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_VERIFY_TLS" "1"))
        ('PVE_THIN_CLIENT_BEAGLE_MANAGER_URL="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_MANAGER_URL"))
        ('PVE_THIN_CLIENT_BEAGLE_MANAGER_PINNED_PUBKEY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_MANAGER_PINNED_PUBKEY"))
        ('PVE_THIN_CLIENT_BEAGLE_ENROLLMENT_URL="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_ENROLLMENT_URL"))
        ('PVE_THIN_CLIENT_BEAGLE_UPDATE_ENABLED="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_UPDATE_ENABLED" "1"))
        ('PVE_THIN_CLIENT_BEAGLE_UPDATE_CHANNEL="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_UPDATE_CHANNEL" "stable"))
        ('PVE_THIN_CLIENT_BEAGLE_UPDATE_BEHAVIOR="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_UPDATE_BEHAVIOR" "prompt"))
        ('PVE_THIN_CLIENT_BEAGLE_UPDATE_FEED_URL="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_UPDATE_FEED_URL"))
        ('PVE_THIN_CLIENT_BEAGLE_UPDATE_VERSION_PIN="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_UPDATE_VERSION_PIN"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_MODE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_MODE" "full"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_TYPE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_TYPE" "wireguard"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_INTERFACE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_INTERFACE" "wg-beagle"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_DOMAINS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_DOMAINS"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_RESOLVERS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_RESOLVERS"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_ALLOWED_IPS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_ALLOWED_IPS"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_ADDRESS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_ADDRESS"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_DNS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_DNS"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_PUBLIC_KEY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PUBLIC_KEY"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_ENDPOINT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_ENDPOINT"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_PERSISTENT_KEEPALIVE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PERSISTENT_KEEPALIVE" "25"))
        ('PVE_THIN_CLIENT_IDENTITY_HOSTNAME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_IDENTITY_HOSTNAME"))
        ('PVE_THIN_CLIENT_IDENTITY_TIMEZONE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_IDENTITY_TIMEZONE"))
        ('PVE_THIN_CLIENT_IDENTITY_LOCALE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_IDENTITY_LOCALE"))
        ('PVE_THIN_CLIENT_IDENTITY_KEYMAP="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_IDENTITY_KEYMAP"))
        ('PVE_THIN_CLIENT_IDENTITY_CHROME_PROFILE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_IDENTITY_CHROME_PROFILE" "default"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_ENABLED="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_ENABLED"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_HOST="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_HOST"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_USER="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_USER"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_PORT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_PORT"))
        ('PVE_THIN_CLIENT_BEAGLE_AUDIO_INPUT_PORT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_AUDIO_INPUT_PORT"))
        ('PVE_THIN_CLIENT_BEAGLE_CAMERA_STREAM_PORT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_CAMERA_STREAM_PORT"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_EXTRA_REVERSE_FORWARDS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_EXTRA_REVERSE_FORWARDS"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_ATTACH_HOST="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_ATTACH_HOST"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_PRIVATE_KEY_FILE=""')
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_KNOWN_HOSTS_FILE=""')
    ) -join "`n"

    $networkEnv = @(
        ('PVE_THIN_CLIENT_NETWORK_MODE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_NETWORK_MODE" "dhcp"))
        ('PVE_THIN_CLIENT_NETWORK_INTERFACE="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_NETWORK_INTERFACE"))
        ('PVE_THIN_CLIENT_NETWORK_STATIC_ADDRESS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_ADDRESS"))
        ('PVE_THIN_CLIENT_NETWORK_STATIC_PREFIX="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_NETWORK_STATIC_PREFIX" "24"))
        ('PVE_THIN_CLIENT_NETWORK_GATEWAY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_NETWORK_GATEWAY"))
        ('PVE_THIN_CLIENT_NETWORK_DNS_SERVERS="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_NETWORK_DNS_SERVERS" "1.1.1.1 8.8.8.8"))
    ) -join "`n"

    $credentialsEnv = @(
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_PRIVATE_KEY_B64="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_PRIVATE_KEY_B64"))
        ('PVE_THIN_CLIENT_BEAGLE_USB_TUNNEL_KNOWN_HOST_B64="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USB_TUNNEL_KNOWN_HOST_B64"))
        ('PVE_THIN_CLIENT_CONNECTION_USERNAME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_USERNAME"))
        ('PVE_THIN_CLIENT_CONNECTION_PASSWORD="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_PASSWORD"))
        ('PVE_THIN_CLIENT_CONNECTION_TOKEN="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_TOKEN"))
        ('PVE_THIN_CLIENT_BEAGLE_MANAGER_TOKEN="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_MANAGER_TOKEN"))
        ('PVE_THIN_CLIENT_BEAGLE_ENROLLMENT_TOKEN="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_ENROLLMENT_TOKEN"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_PRIVATE_KEY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PRIVATE_KEY"))
        ('PVE_THIN_CLIENT_BEAGLE_EGRESS_WG_PRESHARED_KEY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_EGRESS_WG_PRESHARED_KEY"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_USERNAME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_USERNAME"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_PASSWORD="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PASSWORD"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_PINNED_PUBKEY="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_PINNED_PUBKEY"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_NAME="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_NAME"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_STREAM_PORT="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_STREAM_PORT"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_UNIQUEID="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_UNIQUEID"))
        ('PVE_THIN_CLIENT_BEAGLE_STREAM_SERVER_CERT_B64="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_BEAGLE_STREAM_SERVER_CERT_B64"))
    ) -join "`n"

    $localAuthEnv = ('PVE_THIN_CLIENT_RUNTIME_PASSWORD="{0}"' -f (Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_THINCLIENT_PASSWORD"))

    [IO.File]::WriteAllText((Join-Path $stateDir "thinclient.conf"), $thinclientConf + "`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $stateDir "network.env"), $networkEnv + "`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $stateDir "credentials.env"), $credentialsEnv + "`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $stateDir "local-auth.env"), $localAuthEnv + "`n", [Text.UTF8Encoding]::new($false))
}

function Write-GrubConfig {
    param(
        [string]$TargetDrive,
        [string]$Variant,
        [string]$PresetBase64Value,
        [string]$VolumeUuid
    )

    $grubDir = Join-Path $TargetDrive "boot\grub"
    New-Item -ItemType Directory -Path $grubDir -Force | Out-Null

    if ($Variant -eq "live") {
        $preset = Parse-PresetEnv -Encoded $PresetBase64Value
        $hostname = Get-PresetValue $preset "PVE_THIN_CLIENT_PRESET_HOSTNAME_VALUE" "beagle-live"
        $network = Get-LiveBootNetwork $preset $hostname
        $runtimeBootMediaArgs = "live-media=removable live-media-path=live live-media-timeout=5 ignore_uuid $network usbcore.autosuspend=-1 rootdelay=15 rootwait usb-storage.delay_use=5 idle=nomwait processor.max_cstate=1 mmc_core.use_spi_crc=N"
        if ($VolumeUuid -notmatch '\A[0-9A-F]{4}-[0-9A-F]{4}\z') { throw "Ungueltige FAT32-UUID." }
        $ramMediaArgs = $runtimeBootMediaArgs.Replace("live-media=removable", "live-media=/dev/disk/by-uuid/$VolumeUuid")
        $runtimeVisibleArgs = "loglevel=5 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=1 consoleblank=0 console=tty0 console=ttyS0,115200n8 plymouth.enable=0"
        $runtimeSafeArgs = "loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=0 console=tty0 console=ttyS0,115200n8 plymouth.enable=0 nomodeset irqpoll pci=nomsi noapic amd_iommu=off module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"
        $runtimeLegacyArgs = "loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=0 console=tty0 console=ttyS0,115200n8 plymouth.enable=0 nomodeset irqpoll noapic nolapic amd_iommu=off idle=poll module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"
        $content = @"
if [ "`$grub_platform" = "pc" ]; then
  insmod biosdisk
fi
insmod part_msdos
insmod fat
terminal_output console
set default=0
set timeout=5
set gfxpayload=text

menuentry 'Beagle OS Live' {
    linux /live/vmlinuz boot=live components username=thinclient hostname=$hostname $runtimeBootMediaArgs $runtimeVisibleArgs pve_thin_client.mode=runtime pve_thin_client.network_tui=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Live (safe mode)' {
    linux /live/vmlinuz boot=live components username=thinclient hostname=$hostname $runtimeBootMediaArgs $runtimeSafeArgs pve_thin_client.mode=runtime pve_thin_client.network_tui=1
  initrd /live/initrd.img
}

menuentry 'Beagle OS Live (legacy IRQ mode)' {
    linux /live/vmlinuz boot=live components username=thinclient hostname=$hostname $runtimeBootMediaArgs $runtimeLegacyArgs pve_thin_client.mode=runtime pve_thin_client.network_tui=1
    initrd /live/initrd.img
}

menuentry 'Beagle OS Live (copy to RAM compatibility mode)' {
    linux /live/vmlinuz boot=live components username=thinclient hostname=$hostname $ramMediaArgs $runtimeSafeArgs toram pve_thin_client.mode=runtime pve_thin_client.network_tui=1
  initrd /live/initrd.img
}
"@
    } else {
        $timeout = if ([string]::IsNullOrWhiteSpace($PresetBase64Value) -and [string]::IsNullOrWhiteSpace($PresetName)) { "5" } else { "0" }
                $installerBootMediaArgs = "live-media=removable live-media-path=pve-thin-client/live live-media-timeout=5 ignore_uuid ip=none usbcore.autosuspend=-1 rootdelay=15 rootwait usb-storage.delay_use=5 idle=nomwait processor.max_cstate=1"
                $installerVisibleArgs = "console=tty0 console=ttyS0,115200n8 loglevel=5 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no vt.global_cursor_default=1 consoleblank=0 plymouth.enable=0"
                $installerSafeArgs = "console=tty0 console=ttyS0,115200n8 loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no plymouth.enable=0 nomodeset irqpoll pci=nomsi noapic amd_iommu=off module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"
                $installerLegacyArgs = "console=tty0 console=ttyS0,115200n8 loglevel=7 systemd.show_status=1 systemd.gpt_auto=0 systemd.ssh_auto=no plymouth.enable=0 nomodeset irqpoll noapic nolapic amd_iommu=off idle=poll module_blacklist=sdhci,sdhci_pci,sdhci_acpi rd.driver.blacklist=sdhci,sdhci_pci,sdhci_acpi"
                $content = @"
if [ "`$grub_platform" = "pc" ]; then
  insmod biosdisk
fi
insmod part_msdos
insmod fat
terminal_output console
set default=0
set timeout=$timeout
set gfxpayload=text

menuentry 'Beagle OS Installer' {
    linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $installerBootMediaArgs $installerVisibleArgs systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Beagle OS Installer (compatibility mode)' {
    linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $installerBootMediaArgs $installerSafeArgs systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Beagle OS Installer (legacy IRQ mode)' {
    linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $installerBootMediaArgs $installerLegacyArgs systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
    initrd /pve-thin-client/live/initrd.img
}

menuentry 'Beagle OS Installer (copy to RAM compatibility mode)' {
    linux /pve-thin-client/live/vmlinuz boot=live components username=thinclient hostname=beagle-installer $installerBootMediaArgs $installerSafeArgs toram systemd.unit=multi-user.target systemd.mask=pve-thin-client-installer-gui.service systemd.mask=pve-thin-client-runtime.service pve_thin_client.mode=installer pve_thin_client.installer_ui=text pve_thin_client.no_x11=1
  initrd /pve-thin-client/live/initrd.img
}

menuentry 'Boot from local disk' {
  exit
}
"@
    }

    [IO.File]::WriteAllText((Join-Path $grubDir "grub.cfg"), $content.Replace("`r`n", "`n") + "`n", [Text.UTF8Encoding]::new($false))
}

function Build-InstallerUsb {
    param([string]$SourceDrive, [string]$TargetDrive, [string]$Variant, [string]$PresetBase64Value, [string]$VolumeUuid)
    $script:BeagleInstallerStage = "usb_write"
    Write-Step ("Erstelle {0}-USB-Inhalte auf {1} ..." -f $Variant, $TargetDrive)
    Send-InstallerLog -Event "usb_write_started" -Stage $script:BeagleInstallerStage -Status "running" -Message ("target={0}" -f $TargetDrive)
    $live = if ($Variant -eq "live") { "live" } else { "pve-thin-client\live" }
    foreach ($name in @("vmlinuz", "initrd.img", "filesystem.squashfs", "SHA256SUMS")) {
        Copy-IsoFile $SourceDrive "live\$name" (Join-Path $TargetDrive "$live\$name")
    }
    Copy-IsoFile $SourceDrive "winusb\bootx64.efi" (Join-Path $TargetDrive "EFI\BOOT\BOOTX64.EFI")
    if ($Variant -eq "installer" -and (Test-Path -LiteralPath (Join-Path $SourceDrive "start-installer-menu.sh"))) {
        Copy-IsoFile $SourceDrive "start-installer-menu.sh" (Join-Path $TargetDrive "start-installer-menu.sh")
    }
    Write-PresetFiles $TargetDrive $PresetBase64Value $Variant
    if ($Variant -eq "live") { Write-LiveRuntimeState $TargetDrive $PresetBase64Value }
    Write-GrubConfig $TargetDrive $Variant $PresetBase64Value $VolumeUuid
    Write-Manifest $TargetDrive $ReleaseIsoUrl $PresetName $Variant
}

function Assert-UsbContents {
    param([string]$TargetDrive, [string]$Variant, [string]$PresetBase64Value, [hashtable]$Expected)
    $script:BeagleInstallerStage = "usb_verify"
    $live = if ($Variant -eq "live") { "live" } else { "pve-thin-client\live" }
    $hashes = Get-VerifiedHashes (Join-Path $TargetDrive $live) @("vmlinuz", "initrd.img", "filesystem.squashfs")
    foreach ($name in $Expected.Live.Keys) {
        if ($hashes[$name] -ne $Expected.Live[$name]) { throw "USB-Pruefsumme stimmt nicht fuer $name." }
    }
    $efi = Join-Path $TargetDrive "EFI\BOOT\BOOTX64.EFI"
    if ((Get-BeagleSha256 $efi) -ne $Expected.Boot["bootx64.efi"]) {
        throw "EFI-Pruefsumme stimmt nicht."
    }
    if ($PresetBase64Value) {
        foreach ($file in @("pve-thin-client\preset.env", "$live\preset.env")) {
            $bytes = [IO.File]::ReadAllBytes((Join-Path $TargetDrive $file))
            if ([Convert]::ToBase64String($bytes) -cne $PresetBase64Value) { throw "VM-Profil fehlerhaft." }
        }
    }
    $config = @("boot\grub\grub.cfg", ".beagle-windows-usb.json")
    if ($Variant -eq "live") {
        $config += @("thinclient.conf", "network.env", "credentials.env", "local-auth.env") | ForEach-Object { "pve-thin-client\state\$_" }
    }
    foreach ($file in $config) {
        if ((Get-Item -LiteralPath (Join-Path $TargetDrive $file) -Force -ErrorAction Stop).Length -le 0) {
            throw "USB-Konfigurationsdatei fehlt oder ist leer."
        }
    }
    Send-InstallerLog -Event "usb_write_completed" -Stage $script:BeagleInstallerStage -Status "ok" -Message "Dateien geprueft."
}

function Write-Manifest {
    param(
        [string]$TargetDrive,
        [string]$IsoUrl,
        [string]$ProfileName,
        [string]$Variant
    )
    $manifest = [ordered]@{
        version = "windows-builder"
        generated_at = [DateTime]::UtcNow.ToString("o")
        iso_url = $IsoUrl
        preset_name = $ProfileName
        platform = "windows"
        writer_variant = $Variant
        boot_mode = "legacy-bios-and-uefi-mbr"
    } | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText((Join-Path $TargetDrive ".beagle-windows-usb.json"), $manifest, [Text.UTF8Encoding]::new($false))
}

$script:BeagleInstallerStage = "privilege"
Assert-Administrator

if ($ListDisks) {
    $script:BeagleInstallerStage = "device_listing"
    Send-InstallerLog -Event "device_listing_started" -Stage $script:BeagleInstallerStage -Status "running" -Message "listing candidate USB disks"
    Show-DiskTable
    Send-InstallerLog -Event "device_listing_completed" -Stage $script:BeagleInstallerStage -Status "ok" -Message "candidate USB disks listed"
    exit 0
}

if ([string]::IsNullOrWhiteSpace($ReleaseIsoUrl)) {
    throw "Es wurde keine ISO-URL konfiguriert."
}

$candidates = Get-UsbDiskCandidates
if (-not $candidates) {
    throw "Keine beschreibbaren USB-Datentraeger gefunden."
}

if ($DiskNumber -lt 0) {
    $script:BeagleInstallerStage = "device_selection"
    Show-DiskTable
    $selection = Read-Host "Datentraegernummer eingeben"
    if (-not [int]::TryParse($selection, [ref]$DiskNumber)) {
        throw "Ungueltige Datentraegernummer."
    }
}

$expectedDisk = Get-UsbDiskIdentity $DiskNumber
if (-not $PSCmdlet.ShouldProcess("Datentraeger $DiskNumber", "USB-Stick loeschen und neu erstellen")) { return }
Assert-UsbProfile $WriterVariant $PresetBase64
$workingRoot = Resolve-WorkingDirectory
$isoPath = Join-Path $workingRoot "beagle-os-installer-amd64.iso"

Download-Iso -Url $ReleaseIsoUrl -TargetPath $isoPath
$mountedIso = $null
try {
    $script:BeagleInstallerStage = "iso_mount"
    $mountedIso = Get-MountedIsoLetter -ImagePath $isoPath
    $expectedMedia = Test-InstallerIso $mountedIso.DriveLetter
    $partition = Prepare-UsbDisk $DiskNumber $UsbLabel $expectedDisk
    $usbDrive = "{0}:\" -f $partition.DriveLetter
    $volumeUuid = Install-UsbBootCode $partition $expectedDisk (Join-Path $mountedIso.DriveLetter "winusb")
    Assert-UsbDiskIdentity $DiskNumber $expectedDisk
    Build-InstallerUsb $mountedIso.DriveLetter $usbDrive $WriterVariant $PresetBase64 $volumeUuid
    if (Get-Command Write-VolumeCache -ErrorAction SilentlyContinue) {
        Write-VolumeCache -DriveLetter $partition.DriveLetter -ErrorAction Stop | Out-Null
    }
    Assert-UsbDiskIdentity $DiskNumber $expectedDisk
    Assert-UsbContents $usbDrive $WriterVariant $PresetBase64 $expectedMedia
    $script:BeagleInstallerStage = "complete"
    Write-Step ("Windows {0}-USB fertig: Datentraeger {1} ({2})" -f $WriterVariant, $DiskNumber, $usbDrive)
    Send-InstallerLog -Event "script_completed" -Stage $script:BeagleInstallerStage -Status "ok" -Message ("disk={0}; drive={1}" -f $DiskNumber, $usbDrive)
    if ($WriterVariant -eq "live") {
        Write-Step "Hinweis: Das Windows-Skript erstellt ein aktives MBR/FAT32-Live-Medium fuer alte BIOS/CSM-Firmware und UEFI."
    }
} finally {
    if ($mountedIso -and $mountedIso.DiskImage) {
        Dismount-DiskImage -ImagePath $isoPath -ErrorAction SilentlyContinue | Out-Null
    }
}
