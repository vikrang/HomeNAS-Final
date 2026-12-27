# Restart the HomeNAS hub and verify the new routes (/sw.js, icons, manifest).
# Safe to run repeatedly. Logs every step to data\restart.log and to the
# qoder workspace so the status can be checked from outside.

$ErrorActionPreference = 'Continue'
$Root = Split-Path $PSScriptRoot -Parent
$Hub  = Join-Path $Root 'hub\hub.py'
$Log  = Join-Path $Root 'data\restart.log'
$WsLog = 'C:\Users\r_vik\Documents\Qoder\2026-12-05\11b57115\hub_restart.log'

function L([string]$m) {
    $line = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + '  ' + $m
    Write-Host $line
    Add-Content -LiteralPath $Log  -Value $line -Encoding ascii -ErrorAction SilentlyContinue
    Add-Content -LiteralPath $WsLog -Value $line -Encoding ascii -ErrorAction SilentlyContinue
}

# ---- must be admin to stop a SYSTEM-owned task/process ----
function Test-IsAdmin {
    $wi = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($wi)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}
if (-not (Test-IsAdmin)) {
    L 'not elevated: relaunching with administrator approval'
    try {
        $p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Normal `
            -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
        L ('elevated run finished, exit code ' + $p.ExitCode)
    } catch {
        L ('elevation cancelled: ' + $_.Exception.Message)
    }
    exit
}

L '---- restart requested ----'
New-Item -ItemType Directory -Force -Path (Split-Path $Log) | Out-Null

# 1. Stop the scheduled task (ignore errors if it is not registered)
try {
    Stop-ScheduledTask -TaskName 'HomeNAS Hub' -ErrorAction Stop
    L 'scheduled task stopped'
} catch {
    L ('stop task: ' + $_.Exception.Message)
}
Start-Sleep -Milliseconds 800

# 2. Kill anything still listening on 8090
$pids = @()
try {
    $pids = Get-NetTCPConnection -LocalPort 8090 -State Listen -ErrorAction Stop |
            Select-Object -ExpandProperty OwningProcess -Unique
} catch { }
foreach ($procId in $pids) {
    try {
        Stop-Process -Id $procId -Force -ErrorAction Stop
        L ('killed hub pid ' + $procId)
    } catch {
        L ('kill pid ' + $procId + ': ' + $_.Exception.Message)
    }
}
Start-Sleep -Milliseconds 800

# 2b. Stop leftover boot scripts (camera sync etc.) the old hub started, so the
#     new hub does not run a second copy next to them.
try {
    $autoDir = Join-Path $Root 'scripts\autostart_py'
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction Stop |
        Where-Object { $_.CommandLine -and $_.CommandLine -like ('*' + $autoDir + '*') } |
        ForEach-Object {
            try {
                Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop
                L ('stopped leftover boot script pid ' + $_.ProcessId)
            } catch {
                L ('stop boot script pid ' + $_.ProcessId + ': ' + $_.Exception.Message)
            }
        }
} catch {
    L ('boot script cleanup: ' + $_.Exception.Message)
}

# 3. Start the scheduled task again
$started = $false
try {
    Start-ScheduledTask -TaskName 'HomeNAS Hub' -ErrorAction Stop
    L 'scheduled task started'
    $started = $true
} catch {
    L ('start task: ' + $_.Exception.Message)
}

# 4. Fallback: launch the hub directly if the task could not be started
if (-not $started) {
    $python = $null
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.15-64\pythonw.exe'),
        (Join-Path $env:LOCALAPPDATA 'Python\bin\pythonw.exe'),
        (Join-Path $env:ProgramFiles 'Python314\pythonw.exe'),
        (Join-Path $env:ProgramFiles 'Python313\pythonw.exe'),
        (Join-Path $env:ProgramFiles 'Python312\pythonw.exe'))
    foreach ($c in $candidates) {
        if ($c -and (Test-Path -LiteralPath $c)) { $python = $c; break }
    }
    if (-not $python) {
        $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -notlike '*WindowsApps*') {
            $python = Join-Path (Split-Path $cmd.Source) 'pythonw.exe'
            if (-not (Test-Path -LiteralPath $python)) { $python = $cmd.Source }
        }
    }
    if ($python) {
        Start-Process -FilePath $python -ArgumentList @($Hub, '--no-open') `
            -WorkingDirectory $Root -WindowStyle Hidden
        L ('started hub directly with ' + $python)
    } else {
        L 'no python interpreter found for fallback start'
    }
}

# 5. Verify
$status = $null
for ($i = 0; $i -lt 30; $i++) {
    try {
        $status = Invoke-RestMethod -Uri 'http://127.0.0.1:8090/api/status' -TimeoutSec 2
        if ($status.ok) { break }
    } catch { }
    Start-Sleep -Milliseconds 500
}
if ($status -and $status.ok) {
    L ('status ok: version=' + $status.version + ' host=' + $status.host)
} else {
    L 'status: hub did not answer on 8090'
}

foreach ($path in @('/sw.js', '/manifest.webmanifest', '/icon-192.png', '/icon-512.png')) {
    try {
        $r = Invoke-WebRequest -Uri ('http://127.0.0.1:8090' + $path) -UseBasicParsing -TimeoutSec 3
        L ($path + ' -> ' + [int]$r.StatusCode + ' ' + $r.Headers['Content-Type'])
    } catch {
        L ($path + ' -> ' + $_.Exception.Message)
    }
}

try {
    Get-NetTCPConnection -LocalPort 8090 -State Listen -ErrorAction Stop |
        ForEach-Object { L ('listening pid ' + $_.OwningProcess) }
} catch { }

# Make sure a browser tab is not stuck on the old service worker.
L 'done - if sw.js is 200 the new PWA/share features are live'
