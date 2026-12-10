param(
  [string]$Mode = "list",
  [string]$Name = "",
  [string]$Dest = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Reply($obj) {
  $obj | ConvertTo-Json -Depth 5 -Compress
}

try {
  $shell = New-Object -ComObject Shell.Application
  $pc = $shell.Namespace(17)

  $devices = @($pc.Items() | Where-Object {
    -not $_.IsFileSystem -and
    $_.Type -notmatch 'Media Server|DLNA|Network|Scanner' -and
    ($_.Type -match 'Phone|Portable|Android|iPhone|Apple|Mobile|Galaxy|Pixel|MTP|Xiaomi|OnePlus|Redmi|Vivo|Oppo|Realme|Motorola|Samsung' -or
     $_.Name -match 'Phone|Android|iPhone|Galaxy|Pixel|Xiaomi|OnePlus|Redmi|Vivo|Oppo|Realme|Motorola|Samsung')
  })

  if ($Mode -eq "list") {
    Reply @{ ok = $true; devices = @($devices | ForEach-Object { @{ name = $_.Name; type = $_.Type } }) }
    exit 0
  }

  if ($Mode -ne "import") { Reply @{ ok = $false; error = "unknown mode" }; exit 1 }
  if (-not $Dest) { Reply @{ ok = $false; error = "no destination folder" }; exit 1 }

  $dev = $devices | Where-Object { $_.Name -eq $Name } | Select-Object -First 1
  if (-not $dev) { $dev = $devices | Select-Object -First 1 }
  if (-not $dev) {
    Reply @{ ok = $false; error = "No phone detected. Unlock the phone, choose ‘File transfer / MTP’ on its USB prompt, then try again." }
    exit 2
  }

  $folder = $dev.GetFolder
  if (-not $folder) { Reply @{ ok = $false; error = "Could not open $($dev.Name). Unlock the phone and allow file access." }; exit 3 }

  if (-not (Test-Path -LiteralPath $Dest)) { New-Item -ItemType Directory -Path $Dest -Force | Out-Null }
  $destNs = $shell.Namespace($Dest)
  if (-not $destNs) { Reply @{ ok = $false; error = "Destination not available: $Dest" }; exit 4 }

  $wanted = @("DCIM", "Pictures", "Download", "Movies", "Music", "Documents")
  $started = @()
  foreach ($w in $wanted) {
    $sub = $folder.Items() | Where-Object { $_.IsFolder -and $_.Name -eq $w } | Select-Object -First 1
    if ($sub) {
      $destNs.CopyHere($sub, 0x14)
      $started += $w
    }
  }

  if (-not $started.Count) {
    $names = @($folder.Items() | Where-Object { $_.IsFolder } | Select-Object -First 8 | ForEach-Object { $_.Name })
    Reply @{ ok = $false; error = ("Phone connected, but no DCIM/Pictures/Download folders were readable. Visible: " + ($names -join ", ")) }
    exit 5
  }

  $deadline = (Get-Date).AddMinutes(20)
  Start-Sleep -Seconds 2
  while ($shell.Windows().Count -gt 0 -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 1 }

  Reply @{ ok = $true; device = $dev.Name; folders = $started; dest = $Dest }
  exit 0
}
catch {
  Reply @{ ok = $false; error = $_.Exception.Message }
  exit 9
}
