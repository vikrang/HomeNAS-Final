$ErrorActionPreference = 'Stop'

$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

function Show-Error([string]$message) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($message, 'HomeNAS', 'OK', 'Error') | Out-Null
}

$portText = Get-Content -LiteralPath (Join-Path $Root 'config\port.txt') -Raw -ErrorAction SilentlyContinue
if ($null -eq $portText) { $portText = '8080' }
$portText = $portText.Trim()
if ($portText -notmatch '^\d+$') { $portText = '8080' }
$port = [int]$portText

$config = Join-Path $Root 'config\config.yaml'
if (-not (Test-Path -LiteralPath $config)) {
    Start-Process cmd.exe -ArgumentList '/c', ('"' + (Join-Path $Root 'Setup-First-Run.bat') + '"')
    exit 0
}

function Test-Port([int]$p) {
    try {
        $client = New-Object Net.Sockets.TcpClient
        $client.Connect('127.0.0.1', $p)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

if (-not (Test-Port $port)) {
    & (Join-Path $PSScriptRoot 'build-config.ps1') -Root $Root

    $exe = Join-Path $Root 'bin\filebrowser.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        Show-Error 'bin\filebrowser.exe is missing. Extract the complete HomeNAS folder first.'
        exit 1
    }

    $logDir = Join-Path $Root 'data'
    if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }

    Start-Process -FilePath $exe `
        -ArgumentList '-c', ('"' + $config + '"') `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'server.out.log') `
        -RedirectStandardError (Join-Path $logDir 'server.err.log')

    $ready = $false
    for ($i = 0; $i -lt 80; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Port $port) { $ready = $true; break }
    }
    if (-not $ready) {
        Show-Error ('The server did not start on port ' + $port + ".`n`nSee data\server.err.log for details.")
        exit 1
    }
}

$url = 'http://localhost:' + $port + '/'
Start-Process $url
