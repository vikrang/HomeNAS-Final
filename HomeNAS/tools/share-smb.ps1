param(
    [string]$Folder,
    [string]$ShareName = 'HomeNAS'
)

$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $argLine = '-NoProfile -NoExit -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"'
    if ($Folder)     { $argLine = $argLine + ' -Folder "' + $Folder + '"' }
    if ($ShareName)  { $argLine = $argLine + ' -ShareName "' + $ShareName + '"' }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argLine
    exit
}

$Root = Split-Path $PSScriptRoot -Parent
if ([string]::IsNullOrWhiteSpace($Folder)) {
    $Folder = Join-Path $Root 'Shares'
}

if (-not (Test-Path -LiteralPath $Folder)) {
    Write-Host ('Folder not found: ' + $Folder) -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}

$Folder = (Resolve-Path -LiteralPath $Folder).Path

& net.exe share $ShareName /delete 2>&1 | Out-Null
$output = & net.exe share ($ShareName + '=' + $Folder) '/grant:Everyone,FULL' 2>&1
$code = $LASTEXITCODE

Write-Host ''
if ($code -eq 0) {
    Write-Host ('SMB share created: \\' + $env:COMPUTERNAME + '\' + $ShareName) -ForegroundColor Green
    Write-Host ('Folder: ' + $Folder)
    Write-Host ''
    Write-Host 'On other devices use one of these:' -ForegroundColor Cyan
    Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        ForEach-Object { Write-Host ('  \\' + $_.IPAddress + '\' + $ShareName) }
    Write-Host ''
    Write-Host 'If Windows asks for a user name and password, use an account that' -ForegroundColor Yellow
    Write-Host 'exists on THIS PC (local account or Microsoft account password).' -ForegroundColor Yellow
} else {
    Write-Host 'Creating the share failed:' -ForegroundColor Red
    Write-Host ($output | Out-String)
}

Read-Host 'Press Enter to close'
