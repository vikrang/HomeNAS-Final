$ErrorActionPreference = 'Stop'

$startup = [Environment]::GetFolderPath('Startup')
$lnkPath = Join-Path $startup 'HomeNAS Hub.lnk'
$removed = $false
if (Test-Path -LiteralPath $lnkPath) {
    Remove-Item -LiteralPath $lnkPath -Force
    $removed = $true
}

if (Get-ScheduledTask -TaskName 'HomeNAS File Server' -ErrorAction SilentlyContinue) {
    try {
        Unregister-ScheduledTask -TaskName 'HomeNAS File Server' -Confirm:$false -ErrorAction Stop
        $removed = $true
    } catch {
        Write-Host 'Could not remove the old scheduled task. Run Remove-Autostart.bat as administrator.' -ForegroundColor Yellow
    }
}

if ($removed) {
    Write-Host 'Autostart removed.' -ForegroundColor Green
} else {
    Write-Host 'Autostart was not enabled.' -ForegroundColor Yellow
}
Read-Host 'Press Enter to close'
