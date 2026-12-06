$Root = Split-Path $PSScriptRoot -Parent
$port = '8080'
$portFile = Join-Path $Root 'config\port.txt'
if (Test-Path -LiteralPath $portFile) {
    $t = (Get-Content -LiteralPath $portFile -Raw).Trim()
    if ($t -match '^\d+$') { $port = $t }
}

Write-Host ''
Write-Host '=========== NETWORK INFO ===========' -ForegroundColor Cyan
Write-Host ('Computer name : ' + $env:COMPUTERNAME)
Write-Host ('Web UI        : http://localhost:' + $port)
Write-Host ''

Write-Host 'IPv4 addresses and MAC addresses:' -ForegroundColor Cyan
$rows = New-Object System.Collections.ArrayList
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    ForEach-Object {
        $ip = $_
        $adapter = Get-NetAdapter -InterfaceIndex $ip.InterfaceIndex -ErrorAction SilentlyContinue
        [void]$rows.Add([pscustomobject]@{
            Adapter = $ip.InterfaceAlias
            IPv4    = $ip.IPAddress
            MAC     = if ($adapter) { $adapter.MacAddress } else { '' }
            Speed   = if ($adapter) { $adapter.LinkSpeed } else { '' }
        })
    }
$rows | Format-Table -AutoSize | Out-String | Write-Host

Write-Host 'URLs for other devices:' -ForegroundColor Cyan
$rows | ForEach-Object { Write-Host ('  http://' + $_.IPv4 + ':' + $port) }
Write-Host ''

$up = Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' }
if ($up) {
    Write-Host 'Wake-on-LAN capability (requires wired Ethernet to be reliable):' -ForegroundColor Cyan
    foreach ($a in $up) {
        Write-Host ('  ' + $a.Name + ' (' + $a.MacAddress + ', ' + $a.LinkSpeed + ')')
        try {
            $pm = Get-NetAdapterPowerManagement -Name $a.Name -ErrorAction Stop
            Write-Host ('    WakeOnMagicPacket : ' + $pm.WakeOnMagicPacket)
        } catch {
            Write-Host '    WakeOnMagicPacket : unknown (run as administrator)'
        }
    }
    Write-Host ''
}

$hiberboot = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled -ErrorAction SilentlyContinue).HiberbootEnabled
if ($null -ne $hiberboot) {
    if ($hiberboot -eq 1) {
        Write-Host 'Fast Startup is ON (bad for Wake-on-LAN). Run Enable-WOL.bat once.' -ForegroundColor Yellow
    } else {
        Write-Host 'Fast Startup is OFF (good for Wake-on-LAN).' -ForegroundColor Green
    }
}

$devFile = Join-Path $Root 'devices.ini'
if (Test-Path -LiteralPath $devFile) {
    Write-Host ''
    Write-Host 'devices.ini (share these lines between your PCs):' -ForegroundColor Cyan
    Get-Content -LiteralPath $devFile | ForEach-Object { Write-Host ('  ' + $_) }
}
