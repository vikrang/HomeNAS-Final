param(
    [string]$Path
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

$srcFile = Join-Path $Root 'config\sources.txt'
if (-not (Test-Path -LiteralPath $srcFile)) {
    Write-Host 'config\sources.txt not found. Run Setup-First-Run.bat first.' -ForegroundColor Red
    exit 1
}

$raw = Get-Content -LiteralPath $srcFile

function Normalize-Path([string]$p) {
    $p = $p.Trim().Trim('"').Replace('/', '\')
    if ($p -match '^[A-Za-z]:$') { return $p.ToUpper() }
    if (-not [IO.Path]::IsPathRooted($p)) { $p = Join-Path $Root $p }
    return [IO.Path]::GetFullPath($p).TrimEnd('\')
}

$names = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
$roots = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
foreach ($line in $raw) {
    $t = $line.Trim()
    if (-not $t -or $t.StartsWith('#')) { continue }
    if ($t.Contains('|')) {
        $parts = $t.Split('|', 2)
        if ($parts[0].Trim()) { [void]$names.Add($parts[0].Trim()) }
        [void]$roots.Add((Normalize-Path $parts[1]))
    } else {
        [void]$roots.Add((Normalize-Path $t))
    }
}

function Test-Covered([string]$candidate) {
    return $roots.Contains((Normalize-Path $candidate))
}

function New-UniqueName([string]$base) {
    if (-not $names.Contains($base)) { [void]$names.Add($base); return $base }
    $i = 2
    while ($names.Contains($base + ' ' + $i)) { $i++ }
    $final = $base + ' ' + $i
    [void]$names.Add($final)
    return $final
}

function Add-SourceLine([string]$name, [string]$target) {
    Add-Content -LiteralPath $srcFile -Value ''
    Add-Content -LiteralPath $srcFile -Value ($name + ' | ' + $target)
    Write-Host ('Added: ' + $name + ' | ' + $target) -ForegroundColor Green
}

function Restart-Server {
    $portText = Get-Content -LiteralPath (Join-Path $Root 'config\port.txt') -Raw -ErrorAction SilentlyContinue
    if ($null -eq $portText) { $portText = '8080' }
    $portText = $portText.Trim()
    if ($portText -notmatch '^\d+$') { $portText = '8080' }
    $listening = Get-NetTCPConnection -LocalPort ([int]$portText) -State Listen -ErrorAction SilentlyContinue
    if ($listening) {
        Write-Host 'Restarting the file server...' -ForegroundColor Cyan
        & taskkill.exe /IM filebrowser.exe /F | Out-Null
        Start-Sleep -Seconds 2
    }
    Start-Process (Join-Path $Root 'Open-FileManager.bat')
}

function Add-Path([string]$inputPath) {
    $full = [IO.Path]::GetFullPath($inputPath.Trim().Trim('"'))
    if (-not (Test-Path -LiteralPath $full)) {
        Write-Host ('Path not found: ' + $full) -ForegroundColor Red
        exit 1
    }
    $full = $full.TrimEnd('\')
    if ($full -match '^[A-Za-z]:$') {
        if (Test-Covered $full) { Write-Host ($full + '\ is already a source.') -ForegroundColor Yellow; return }
        $disk = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='" + $full.ToUpper() + "'") -ErrorAction SilentlyContinue
        $base = if ($disk -and $disk.VolumeName) { $disk.VolumeName } else { 'Disk ' + $full.Substring(0, 1).ToUpper() }
        $name = New-UniqueName $base
        Add-SourceLine $name ($full + '\')
    } else {
        if (Test-Covered $full) { Write-Host ($full + ' is already a source.') -ForegroundColor Yellow; return }
        $leaf = Split-Path $full -Leaf
        if (-not $leaf) { $leaf = 'Folder' }
        $name = New-UniqueName $leaf
        Add-SourceLine $name $full
    }
    Restart-Server
}

if ($Path) {
    Add-Path $Path
    exit 0
}

$disks = Get-CimInstance Win32_LogicalDisk | Where-Object { $_.DriveType -in @(2, 3, 4) } | Sort-Object DeviceID
$rows = @()
$index = 0
foreach ($d in $disks) {
    $letter = $d.DeviceID.ToString().ToUpper()
    $covered = Test-Covered $letter
    $available = Test-Path -LiteralPath ($letter + '\')
    $typeName = switch ($d.DriveType) {
        2 { 'Removable' }
        3 { 'Fixed' }
        4 { 'Network' }
        default { 'Other' }
    }
    $sizeText = if ($d.Size) {
        '{0} GB free of {1} GB' -f [math]::Round($d.FreeSpace / 1GB, 1), [math]::Round($d.Size / 1GB, 1)
    } else {
        'remote'
    }
    $status = if (-not $available) { 'not reachable' } elseif ($covered) { 'already added' } else { 'ready' }
    $index++
    $rows += [pscustomobject]@{
        Num     = $index
        Letter  = $letter
        Label   = if ($d.VolumeName) { $d.VolumeName } else { '' }
        Type    = $typeName
        Size    = $sizeText
        Status  = $status
        Ready   = ($available -and -not $covered)
    }
}

Write-Host ''
Write-Host 'Attached drives' -ForegroundColor Cyan
Write-Host ('  {0,-4} {1,-8} {2,-20} {3,-10} {4,-24} {5}' -f '#', 'Drive', 'Label', 'Type', 'Space', 'Status')
foreach ($r in $rows) {
    Write-Host ('  {0,-4} {1,-8} {2,-20} {3,-10} {4,-24} {5}' -f $r.Num, $r.Letter, $r.Label, $r.Type, $r.Size, $r.Status)
}
if (-not ($rows | Where-Object { $_.Ready })) {
    Write-Host ''
    Write-Host 'Every attached drive is already a source.' -ForegroundColor Yellow
}

Write-Host ''
$answer = (Read-Host 'Drive number to add (several with commas), P for a folder path, or Enter to cancel').Trim()
if (-not $answer) {
    Write-Host 'Nothing changed.'
    exit 0
}

if ($answer -ieq 'P') {
    $folder = (Read-Host 'Folder path, for example D:\Media').Trim()
    if (-not $folder) { Write-Host 'Nothing changed.'; exit 0 }
    Add-Path $folder
    exit 0
}

$picked = @()
foreach ($part in $answer.Split(',')) {
    $n = 0
    if (-not [int]::TryParse($part.Trim(), [ref]$n)) { continue }
    $row = $rows | Where-Object { $_.Num -eq $n }
    if (-not $row) { continue }
    if (-not $row.Ready) {
        Write-Host ($row.Letter + ' skipped (' + $row.Status + ')') -ForegroundColor Yellow
        continue
    }
    $picked += $row
}
if (-not $picked) { Write-Host 'Nothing to add.'; exit 0 }

foreach ($row in $picked) {
    $disk = $disks | Where-Object { $_.DeviceID.ToUpper() -eq $row.Letter }
    $base = if ($disk.VolumeName) { $disk.VolumeName } else { 'Disk ' + $row.Letter.Substring(0, 1) }
    $name = New-UniqueName $base
    Add-SourceLine $name ($row.Letter + '\')
}
Restart-Server
