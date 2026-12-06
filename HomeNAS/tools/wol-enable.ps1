$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -NoExit -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
    exit
}

Write-Host ''
Write-Host 'Enabling this PC for Wake-on-LAN...' -ForegroundColor Cyan

Write-Host 'Turning off Fast Startup (hibernation file)...' -ForegroundColor DarkGray
powercfg.exe /h off

$adapters = Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' }
if (-not $adapters) {
    Write-Host 'No active network adapter found.' -ForegroundColor Yellow
}

foreach ($a in $adapters) {
    $name = $a.Name
    Write-Host ('Adapter: ' + $name + ' (' + $a.MacAddress + ')') -ForegroundColor Cyan

    try {
        Set-NetAdapterPowerManagement -Name $name -WakeOnMagicPacket Enabled -ErrorAction Stop
        Write-Host '  WakeOnMagicPacket : Enabled' -ForegroundColor Green
    } catch {
        Write-Host ('  Could not change power management: ' + $_.Exception.Message) -ForegroundColor Yellow
    }

    $props = Get-NetAdapterAdvancedProperty -Name $name -ErrorAction SilentlyContinue |
        Where-Object { $_.DisplayName -match 'Wake on Magic' }
    foreach ($p in $props) {
        try {
            Set-NetAdapterAdvancedProperty -Name $name -DisplayName $p.DisplayName -DisplayValue 'Enabled' -ErrorAction Stop
            Write-Host ('  ' + $p.DisplayName + ' : Enabled') -ForegroundColor Green
        } catch {
            Write-Host ('  ' + $p.DisplayName + ' : could not change, set it in Device Manager') -ForegroundColor Yellow
        }
    }

    if ($a.InterfaceDescription -match 'Wi-Fi|Wireless|WLAN|802\.11') {
        Write-Host '  Note: Wi-Fi wake is unreliable; a wired Ethernet cable is best.' -ForegroundColor Yellow
    }
}

Write-Host ''
Write-Host 'Windows side is done. Two things only you can do:' -ForegroundColor Cyan
Write-Host '  1. Reboot into BIOS/UEFI and enable "Wake on LAN" / "Power On by PCI-E"'
Write-Host '     and disable "ErP" / "Deep Sleep" if present.'
Write-Host '  2. Keep the PC on a wired Ethernet connection to the router.'
Write-Host ''
Write-Host 'Test with Wake-PC.bat after the PC has fully shut down.'
Write-Host ''

Read-Host 'Press Enter to close'
