$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -NoExit -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
    exit
}

$task = 'HomeNAS File Server'
$existing = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
if ($existing) {
    Unregister-ScheduledTask -TaskName $task -Confirm:$false
    Write-Host 'Autostart removed.' -ForegroundColor Green
} else {
    Write-Host 'Autostart was not enabled.' -ForegroundColor Yellow
}
Read-Host 'Press Enter to close'
