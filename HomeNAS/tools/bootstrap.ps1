param(
    [switch]$AdminSetup
)

$ErrorActionPreference = 'Stop'

$Root = Split-Path $PSScriptRoot -Parent
$Hub  = Join-Path $Root 'hub\hub.py'
$Port = 8090

function Show-Error([string]$message) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($message, 'HomeNAS', 'OK', 'Error') | Out-Null
}

function Test-Port([int]$p) {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $c.Connect('127.0.0.1', $p)
        $c.Close()
        return $true
    } catch { return $false }
}

# ---- admin-only pass: firewall rules, then leave ----
if ($AdminSetup) {
    foreach ($p in @(8080, 8090)) {
        $name = 'HomeNAS Hub (TCP ' + $p + ')'
        Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow `
            -Protocol TCP -LocalPort $p -Profile Any `
            -RemoteAddress LocalSubnet,100.64.0.0/10 | Out-Null
    }
    exit 0
}

# ---- find a real Python 3 (skip the Store alias stub) ----
function Find-Python {
    $candidates = New-Object System.Collections.ArrayList
    foreach ($cmd in @(Get-Command python.exe -All -ErrorAction SilentlyContinue)) {
        [void]$candidates.Add($cmd.Source)
    }
    foreach ($p in @(
        (Join-Path $env:LOCALAPPDATA 'Python\bin\python.exe'),
        (Join-Path $env:ProgramFiles 'Python314\python.exe'),
        (Join-Path $env:ProgramFiles 'Python313\python.exe'),
        (Join-Path $env:ProgramFiles 'Python312\python.exe'))) {
        [void]$candidates.Add($p)
    }
    foreach ($c in $candidates) {
        if (-not $c -or -not (Test-Path -LiteralPath $c)) { continue }
        try {
            $v = & $c --version 2>&1
            if ($v -match '^Python 3\.\d+') { return $c }
        } catch { }
    }
    return $null
}

$python = Find-Python
if (-not $python) {
    Show-Error ("HomeNAS needs Python 3, which was not found.`n`n" +
        "Install it from python.org (tick 'Add python.exe to PATH'), then run HomeNAS.bat again.")
    exit 1
}
$pyArgs = @($Hub)

# ---- firewall: one UAC prompt only when nothing already allows Python ----
$missing = -not (Get-NetFirewallRule -DisplayName 'HomeNAS Hub (TCP 8090)' -ErrorAction SilentlyContinue)
if ($missing) {
    $programAllowed = @(Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue |
        Where-Object { $_.Program -and $_.Program -like '*python.exe' }).Count -gt 0
    if (-not $programAllowed) {
        $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            try {
                $p = Start-Process powershell.exe -Verb RunAs -WindowStyle Hidden -Wait -PassThru `
                    -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -AdminSetup')
                if ($p.ExitCode -ne 0) { throw 'admin setup was cancelled' }
            } catch {
                Show-Error 'Windows approval is needed once to open the file ports on your home network.'
                exit 1
            }
        } else {
            & $PSCommandPath -AdminSetup
        }
    }
}

# ---- first-run provisioning (idempotent) ----
& $python $pyArgs --init | Out-Null
if ($LASTEXITCODE -ne 0) { Show-Error 'Could not prepare config. See data\hub.log.'; exit 1 }

# ---- autostart at sign-in (so Wake-on-LAN is enough) ----
try {
    $startup = [Environment]::GetFolderPath('Startup')
    $lnkPath = Join-Path $startup 'HomeNAS Hub.lnk'
    $want = Join-Path $Root 'HomeNAS.bat'
    $stale = $true
    if (Test-Path -LiteralPath $lnkPath) {
        $shell = New-Object -ComObject WScript.Shell
        $cur = $shell.CreateShortcut($lnkPath)
        $stale = ($cur.TargetPath -ne $want) -or ($cur.WorkingDirectory -ne $Root)
    }
    if ($stale) {
        $shell = New-Object -ComObject WScript.Shell
        $lnk = $shell.CreateShortcut($lnkPath)
        $lnk.TargetPath = $want
        $lnk.WorkingDirectory = $Root
        $lnk.WindowStyle = 7
        $lnk.Description = 'Start HomeNAS hub and file server'
        $chrome = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
        if (Test-Path -LiteralPath $chrome) { $lnk.IconLocation = $chrome + ',0' }
        $lnk.Save()
    }
} catch { }

# ---- start the file engine if needed ----
& $python $pyArgs --ensure-engine | Out-Null

# ---- one hub only: replace a hub started from another (older) copy ----
if (Test-Port $Port) {
    try {
        $owner = (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop |
                  Select-Object -First 1).OwningProcess
        $cmd = (Get-CimInstance Win32_Process -Filter ('ProcessId=' + $owner)).CommandLine
        $localVer = (Get-Content -LiteralPath (Join-Path $Root 'version.json') -Raw -ErrorAction Stop |
                     ConvertFrom-Json).version
        $served = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $Port + '/api/status') -TimeoutSec 3
        $foreign = $cmd -and ($cmd -notlike ('*' + $Hub + '*'))
        $old = $served.ok -and $served.version -and ($served.version -ne $localVer)
        if ($foreign -or $old) {
            Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
    } catch { }
}

# ---- start the hub if needed ----
if (-not (Test-Port $Port)) {
    Start-Process -FilePath $python -ArgumentList (@($Hub, '--no-open') -join ' ') `
        -WorkingDirectory $Root -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $Root 'data\hub.out.log') `
        -RedirectStandardError (Join-Path $Root 'data\hub.err.log')
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 250
        if (Test-Port $Port) { break }
    }
}

if (-not (Test-Port $Port)) {
    Show-Error "The HomeNAS hub did not start.`n`nSee data\hub.err.log and data\hub.log."
    exit 1
}

Start-Process ('http://localhost:' + $Port + '/')
