$ErrorActionPreference = 'Stop'

$Root = Split-Path $PSScriptRoot -Parent
$startup = [Environment]::GetFolderPath('Startup')
$lnkPath = Join-Path $startup 'HomeNAS Hub.lnk'

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = Join-Path $Root 'HomeNAS.bat'
$lnk.WorkingDirectory = $Root
$lnk.WindowStyle = 7
$lnk.Description = 'Start the HomeNAS dashboard and file server'
$chrome = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
if (Test-Path -LiteralPath $chrome) { $lnk.IconLocation = $chrome + ',0' }
$lnk.Save()

Get-ScheduledTask -TaskName 'HomeNAS File Server' -ErrorAction SilentlyContinue |
    Unregister-ScheduledTask -Confirm:$false -ErrorAction SilentlyContinue

Write-Host ''
Write-Host ('Autostart enabled. The HomeNAS dashboard starts at logon (' + $env:USERNAME + ').') -ForegroundColor Green
Write-Host 'Use Remove-Autostart.bat to turn this off.'
Read-Host 'Press Enter to close'
