$ErrorActionPreference = 'Stop'

$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

$exe = Join-Path $Root 'bin\filebrowser.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host 'bin\filebrowser.exe is missing. Extract the complete HomeNAS folder first.' -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}

& (Join-Path $PSScriptRoot 'build-config.ps1') -Root $Root

$portText = (Get-Content -LiteralPath (Join-Path $Root 'config\port.txt') -Raw).Trim()
if ($portText -notmatch '^\d+$') { $portText = '8080' }
$port = [int]$portText

$listening = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Write-Host ('HomeNAS is already running on port ' + $port + '. Opening the browser.') -ForegroundColor Yellow
    Start-Process ('http://localhost:' + $port)
    Start-Sleep -Seconds 2
    exit 0
}

Write-Host ''
Write-Host 'HomeNAS is starting. Keep this window open; close it to stop.' -ForegroundColor Cyan
Write-Host ('This PC:      http://localhost:' + $port)
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    ForEach-Object { Write-Host ('Other devices: http://' + $_.IPAddress + ':' + $port) }
Write-Host ''

& $exe -c (Join-Path $Root 'config\config.yaml')

Write-Host ''
Write-Host 'HomeNAS stopped.' -ForegroundColor Yellow
Read-Host 'Press Enter to close this window'
