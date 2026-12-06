param([string]$Name)

$Root = Split-Path $PSScriptRoot -Parent
$ini  = Join-Path $Root 'devices.ini'

if (-not (Test-Path -LiteralPath $ini)) {
    Write-Host 'devices.ini was not found next to the HomeNAS folder.' -ForegroundColor Red
    exit 1
}

$all = New-Object System.Collections.ArrayList
foreach ($raw in (Get-Content -LiteralPath $ini)) {
    $line = $raw.Trim()
    if ($line.Length -eq 0 -or $line.StartsWith('#')) { continue }
    $parts = $line -split '=', 2
    if ($parts.Count -lt 2) { continue }
    $n = $parts[0].Trim()
    $m = $parts[1].Trim()
    if ($n.Length -gt 0 -and $m.Length -gt 0) {
        [void]$all.Add([pscustomobject]@{ Name = $n; Mac = $m })
    }
}

if ($all.Count -eq 0) {
    Write-Host 'No devices listed in devices.ini yet.' -ForegroundColor Yellow
    Write-Host 'On the target PC run Show-Network-Info.bat, then add a line like:'
    Write-Host '    OFFICE-PC=AA-BB-CC-DD-EE-FF'
    exit 1
}

$targets = $all
if ($Name) {
    $targets = @($all | Where-Object { $_.Name -ieq $Name })
    if ($targets.Count -eq 0) {
        Write-Host ('Unknown device: ' + $Name) -ForegroundColor Yellow
        Write-Host ('Known devices: ' + (($all | ForEach-Object { $_.Name }) -join ', '))
        exit 1
    }
}

function Send-MagicPacket([string]$mac) {
    $clean = $mac -replace '[^0-9A-Fa-f]', ''
    if ($clean.Length -ne 12) {
        throw ('Invalid MAC address: ' + $mac)
    }
    $bytes = New-Object System.Collections.Generic.List[byte]
    for ($i = 0; $i -lt 6; $i++) { $bytes.Add(255) }
    for ($r = 0; $r -lt 16; $r++) {
        for ($i = 0; $i -lt 6; $i++) {
            $bytes.Add([Convert]::ToByte($clean.Substring($i * 2, 2), 16))
        }
    }

    $broadcasts = New-Object System.Collections.ArrayList
    [void]$broadcasts.Add('255.255.255.255')
    Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        ForEach-Object {
            $octets = $_.IPAddress -split '\.'
            [void]$broadcasts.Add(($octets[0..2] -join '.') + '.255')
        }
    $broadcasts = $broadcasts | Select-Object -Unique

    $udp = New-Object System.Net.Sockets.UdpClient
    $udp.EnableBroadcast = $true
    $data = $bytes.ToArray()
    try {
        foreach ($b in $broadcasts) {
            foreach ($p in @(7, 9)) {
                try { [void]$udp.Send($data, $data.Length, $b, $p) } catch { }
            }
        }
    } finally {
        $udp.Close()
    }
}

foreach ($t in $targets) {
    Write-Host ('Waking ' + $t.Name + ' (' + $t.Mac + ')...') -ForegroundColor Cyan
    try {
        Send-MagicPacket $t.Mac
        Write-Host '  Magic packet sent. Give the PC 30-60 seconds to boot.' -ForegroundColor Green
    } catch {
        Write-Host ('  Failed: ' + $_.Exception.Message) -ForegroundColor Red
    }
}

Write-Host ''
Write-Host 'Wake only works on the same wired network, with Wake-on-LAN enabled' -ForegroundColor DarkGray
Write-Host 'in BIOS and in the network adapter settings (see START-HERE.html).' -ForegroundColor DarkGray
