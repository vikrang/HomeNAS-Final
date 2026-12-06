param(
    [string]$Root = (Split-Path $PSScriptRoot -Parent)
)

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
    exit
}

Set-Location $Root
$userName = 'phone'

$chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
$rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
$bytes = New-Object byte[] 11
$rng.GetBytes($bytes)
$tail = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
$password = 'Hq7' + $tail
$rng.Dispose()

$existing = Get-LocalUser -Name $userName -ErrorAction SilentlyContinue
if ($existing) {
    & net.exe user $userName $password | Out-Null
} else {
    & net.exe user $userName $password /add | Out-Null
}
if ($LASTEXITCODE -ne 0) {
    [IO.File]::WriteAllText((Join-Path $Root 'phone-account.txt'), 'Could not create the phone account.' + "`r`n")
    exit 1
}
& net.exe user $userName /active:yes | Out-Null
& net.exe user $userName /passwordchg:no | Out-Null
& net.exe user $userName /expires:never | Out-Null

$shares = Join-Path $Root 'Shares'
if (Test-Path -LiteralPath $shares) {
    $grant = $env:COMPUTERNAME + '\' + $userName + ':(OI)(CI)M'
    & icacls.exe $shares /grant $grant | Out-Null
}

$testLetter = 'P:'
$unc = '\\127.0.0.1\HomeNAS'
& net.exe use $testLetter /delete 2>$null | Out-Null
$login = (($env:COMPUTERNAME + '\' + $userName) -as [string])
$netOut = & net.exe use $testLetter $unc /user:$login $password 2>&1
$mapped = ($LASTEXITCODE -eq 0)
$access = 'not tested'
if ($mapped) {
    $access = 'read only'
    try {
        Set-Content -LiteralPath ($testLetter + '\_phone_write_test.txt') -Value 'ok' -ErrorAction Stop
        Remove-Item -LiteralPath ($testLetter + '\_phone_write_test.txt') -Force
        $access = 'read and write'
    } catch {
        $access = 'read only'
    }
    & net.exe use $testLetter /delete | Out-Null
}

$lines = @(
    'HomeNAS account for phones and tablets',
    '======================================',
    ('Computer : ' + $env:COMPUTERNAME),
    ('Host IP  : 192.168.1.18'),
    '',
    ('Username : ' + $env:COMPUTERNAME + '\' + $userName),
    ('Password : ' + $password),
    '',
    ('SMB test : ' + $(if ($mapped) { 'login OK, ' + $access } else { 'login failed' })),
    '',
    'Use this on Android / iPad instead of your Microsoft account.',
    'It is a standard local Windows account with no admin rights.',
    '',
    'Remove it any time from an admin prompt:',
    '  net user phone /delete',
    ''
)
[IO.File]::WriteAllText((Join-Path $Root 'phone-account.txt'), ($lines -join "`r`n"))
