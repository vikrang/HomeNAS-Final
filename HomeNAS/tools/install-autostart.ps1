$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -NoExit -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
    exit
}

$Root   = Split-Path $PSScriptRoot -Parent
$script = Join-Path $PSScriptRoot 'start.ps1'
$task   = 'HomeNAS File Server'

$action  = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $script + '"')
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Settings $settings -Description 'Starts the HomeNAS web file server when you log in' -Force | Out-Null

Write-Host ''
Write-Host ('Autostart enabled. The server starts automatically at logon (' + $env:USERNAME + ').') -ForegroundColor Green
Write-Host 'It runs hidden; use Start-Server.bat or Stop-Server.bat to manage it manually.'
Read-Host 'Press Enter to close'
