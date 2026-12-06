param(
    [string]$Server,
    [string]$Share,
    [string]$Drive = 'Z',
    [string]$SourceName = 'Linux Disk',
    [string]$User,
    [string]$Password
)

$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

function Fail([string]$message) {
    Write-Host ''
    Write-Host $message -ForegroundColor Red
    exit 1
}

# Accept "\\ip\share", "ip\share" or plain "ip" in -Server
if ($Server) {
    $Server = $Server.Trim()
    if ($Server.StartsWith('\\')) { $Server = $Server.Substring(2) }
    if ($Server.Contains('\')) {
        $parts = $Server.Split('\', 2)
        $Server = $parts[0]
        if (-not $Share) { $Share = $parts[1] }
    }
}
if (-not $Server) { $Server = (Read-Host 'Linux machine IP or name (run "hostname -I" on Linux)').Trim() }
if (-not $Share)  { $Share  = (Read-Host 'Share name (the [name] from smb.conf, for example linuxdisk)').Trim() }
if (-not $Server -or -not $Share) { Fail 'Server and share name are required.' }

$drv = $Drive.Trim().TrimEnd(':') + ':'
if ($drv -notmatch '^[A-Za-z]:$') { Fail ('Drive letter is not valid: ' + $Drive) }

$unc = '\\' + $Server + '\' + $Share
Write-Host ''
Write-Host ('Mapping ' + $drv + ' to ' + $unc) -ForegroundColor Cyan

$netArgs = @('use', $drv, $unc, '/persistent:yes')
if ($User) {
    if (-not $Password) { $Password = Read-Host ('Password for ' + $User) }
    $netArgs += $User
    $netArgs += $Password
}

& net.exe @netArgs
if ($LASTEXITCODE -ne 0) {
    Fail ('Windows could not connect to ' + $unc + ".`nCheck that the Linux machine is on, Samba is running, and the share and user exist.`nTry the address once in Explorer: " + $unc)
}

if (-not (Test-Path -LiteralPath ($drv + '\'))) {
    Fail ('Windows reported success, but ' + $drv + ' is not reachable yet. Open Explorer and try ' + $unc + ' once.')
}

Write-Host ('Connected. ' + $unc + ' is now ' + $drv) -ForegroundColor Green

$srcFile = Join-Path $Root 'config\sources.txt'
if (-not (Test-Path -LiteralPath $srcFile)) { Fail 'config\sources.txt not found. Run Setup-First-Run.bat first.' }

$line = $SourceName + ' | ' + $drv + '\'
$existing = Get-Content -LiteralPath $srcFile
if ($existing -notcontains $line) {
    Add-Content -LiteralPath $srcFile -Value ''
    Add-Content -LiteralPath $srcFile -Value $line
    Write-Host ('Added source: ' + $line) -ForegroundColor DarkGray
} else {
    Write-Host ('Source already present: ' + $line) -ForegroundColor DarkGray
}

$portText = Get-Content -LiteralPath (Join-Path $Root 'config\port.txt') -Raw -ErrorAction SilentlyContinue
if ($null -eq $portText) { $portText = '8080' }
$portText = $portText.Trim()
if ($portText -notmatch '^\d+$') { $portText = '8080' }

$listening = Get-NetTCPConnection -LocalPort ([int]$portText) -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Write-Host 'Restarting the file server to show the new source...' -ForegroundColor Cyan
    & taskkill.exe /IM filebrowser.exe /F | Out-Null
    Start-Sleep -Seconds 2
}
Start-Process (Join-Path $Root 'Open-FileManager.bat')

Write-Host ''
Write-Host ('Done. "' + $SourceName + '" now appears in the sidebar.') -ForegroundColor Green
Write-Host 'The Linux machine must be on whenever you open that source. The drive reconnects at each logon.' -ForegroundColor DarkGray
