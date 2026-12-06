$ErrorActionPreference = 'Stop'

$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host ''
    Write-Host 'Windows will now ask for administrator approval (needed for the firewall rule).' -ForegroundColor Yellow
    Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -NoExit -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
    exit
}

$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

Write-Host ''
Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' HomeNAS first-run setup' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

foreach ($d in @('config', 'data', 'Shares', 'bin')) {
    $p = Join-Path $Root $d
    if (-not (Test-Path -LiteralPath $p)) {
        New-Item -ItemType Directory -Path $p | Out-Null
    }
}

# ---- default source list: Shared folder + fixed disks and USB drives, except C: ----
$srcFile = Join-Path $Root 'config\sources.txt'
if (-not (Test-Path -LiteralPath $srcFile)) {
    $lines = New-Object System.Collections.ArrayList
    [void]$lines.Add('# One source per line:  Display Name | Path')
    [void]$lines.Add('# The path can be a whole drive (D:\) or any folder.')
    [void]$lines.Add('# Edit in Notepad, save, then restart with Start-Server.bat.')
    [void]$lines.Add('')
    [void]$lines.Add('Shared Drop | Shares')
    $disks = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=2 or DriveType=3' | Where-Object { $_.DeviceID -ne 'C:' }
    foreach ($d in $disks) {
        $letter = $d.DeviceID.ToString()
        $label = $d.VolumeName
        if ([string]::IsNullOrWhiteSpace($label)) {
            $label = 'Disk ' + $letter.Substring(0, 1)
        }
        [void]$lines.Add($label + ' | ' + $letter + '\')
    }
    [void]$lines.Add('')
    [void]$lines.Add('# C: is skipped by default so Windows system files stay off the share.')
    [void]$lines.Add('# To serve it anyway, add this line (without the #):')
    [void]$lines.Add('# System (C:) | C:\')
    [void]$lines.Add('')
    [void]$lines.Add('# Optional: to also see the OTHER desktop in this same web page,')
    [void]$lines.Add('# map its SMB share in File Explorer first (for example as Z:), then add:')
    [void]$lines.Add('# Other PC | Z:\')
    [IO.File]::WriteAllLines($srcFile, $lines)
    Write-Host 'Created config\sources.txt (Shared folder + fixed/USB disks, C: excluded).' -ForegroundColor DarkGray
}

# ---- Wake-on-LAN device list: add this PC automatically ----
$devFile = Join-Path $Root 'devices.ini'
if (-not (Test-Path -LiteralPath $devFile)) {
    [IO.File]::WriteAllText($devFile, "# Wake-on-LAN targets, one per line:  name=MAC`r`n# Run Show-Network-Info.bat on the other PC to get its MAC.`r`n")
}
$devText = Get-Content -LiteralPath $devFile -Raw
if ($devText -notmatch [regex]::Escape($env:COMPUTERNAME + '=')) {
    $nic = Get-NetAdapter -Physical -ErrorAction SilentlyContinue |
        Where-Object { $_.Status -eq 'Up' } |
        Sort-Object -Property ifIndex |
        Select-Object -First 1
    if ($nic -and $nic.MacAddress) {
        Add-Content -LiteralPath $devFile -Value ($env:COMPUTERNAME + '=' + $nic.MacAddress)
        Write-Host ('Added this PC to devices.ini: ' + $env:COMPUTERNAME + '=' + $nic.MacAddress) -ForegroundColor DarkGray
    }
}

# ---- build config + admin login ----
& (Join-Path $PSScriptRoot 'build-config.ps1') -Root $Root
$port = (Get-Content -LiteralPath (Join-Path $Root 'config\port.txt') -Raw).Trim()
if ($port -notmatch '^\d+$') { $port = '8080' }
$password = (Get-Content -LiteralPath (Join-Path $Root 'config\admin-password.txt') -Raw).Trim()

# ---- firewall: allow the web UI from the local network and the Tailscale range ----
$existing = Get-NetFirewallRule -DisplayName 'HomeNAS File Server*' -ErrorAction SilentlyContinue
if ($existing) { $existing | Remove-NetFirewallRule }
New-NetFirewallRule -DisplayName ('HomeNAS File Server (TCP ' + $port + ')') `
    -Direction Inbound -Action Allow -Protocol TCP -LocalPort ([int]$port) `
    -Profile Any -RemoteAddress LocalSubnet,100.64.0.0/10 | Out-Null
Write-Host ('Firewall rule added for TCP ' + $port + ' (local network + Tailscale only).') -ForegroundColor DarkGray

# ---- readable access summary ----
$urls = New-Object System.Collections.ArrayList
[void]$urls.Add('http://localhost:' + $port)
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    Sort-Object -Property InterfaceAlias |
    ForEach-Object { [void]$urls.Add('http://' + $_.IPAddress + ':' + $port) }

$info = New-Object System.Collections.ArrayList
[void]$info.Add('HomeNAS access info')
[void]$info.Add('==================')
[void]$info.Add('Computer : ' + $env:COMPUTERNAME)
[void]$info.Add('Login    : admin')
[void]$info.Add('Password : ' + $password)
[void]$info.Add('')
[void]$info.Add('Open on this PC:')
[void]$info.Add('  ' + $urls[0])
[void]$info.Add('')
[void]$info.Add('Open from phones / tablets / laptops on the same network:')
foreach ($u in ($urls | Select-Object -Skip 1)) { [void]$info.Add('  ' + $u) }
[void]$info.Add('')
[void]$info.Add('The password lives in config\admin-password.txt and is re-applied')
[void]$info.Add('at every start. To change it, edit that file and restart.')
[IO.File]::WriteAllText((Join-Path $Root 'access-info.txt'), ($info -join "`r`n"))

# ---- desktop icon: starts the server if needed, then opens the app window ----
$desktop = [Environment]::GetFolderPath('Desktop')
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut((Join-Path $desktop 'HomeNAS File Manager.lnk'))
$lnk.TargetPath = Join-Path $Root 'Open-FileManager.bat'
$lnk.Arguments = ''
$lnk.WorkingDirectory = $Root
$lnk.Description = 'Start HomeNAS and open the file manager'
$chromeIcon = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
if (Test-Path -LiteralPath $chromeIcon) { $lnk.IconLocation = $chromeIcon + ',0' }
$lnk.Save()
Write-Host 'Desktop icon "HomeNAS File Manager" created.' -ForegroundColor DarkGray

Write-Host ''
Write-Host (' Open:     ' + $urls[0]) -ForegroundColor Green
Write-Host  ' Login:    admin' -ForegroundColor Green
Write-Host (' Password: ' + $password) -ForegroundColor Green
Write-Host ' (also saved in access-info.txt)' -ForegroundColor DarkGray
Write-Host ''
Write-Host 'Starting the server in a new window...' -ForegroundColor Cyan

# Launch unelevated so mapped network drives stay visible to the server.
Start-Process explorer.exe -ArgumentList ('"' + (Join-Path $Root 'Start-Server.bat') + '"')
Start-Sleep -Seconds 5
Start-Process ('http://localhost:' + $port)

Write-Host ''
Write-Host 'Next: open START-HERE.html for device setup, remote access and Wake-on-LAN.' -ForegroundColor Cyan
Read-Host 'Setup finished. Press Enter to close this window'
