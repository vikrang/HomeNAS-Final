# HomeNAS scanner helper - scans one page with the default Windows (WIA) scanner
# and saves it as a JPEG. Called by the hub:
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\scan.ps1 -Out <file.jpg>
param(
    [Parameter(Mandatory = $true)][string]$Out,
    [int]$Dpi = 200
)

$ErrorActionPreference = 'Stop'

function Write-Note([string]$msg) { Write-Output $msg }

try {
    Add-Type -AssemblyName System.Drawing
} catch {
    Write-Output ('Could not load System.Drawing: ' + $_.Exception.Message)
    exit 1
}

$jpegId = '{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}'
$directErr = ''

function Set-Prop($item, [int]$id, $value) {
    try {
        $p = $item.Properties | Where-Object { $_.PropertyID -eq $id } | Select-Object -First 1
        if ($p -and -not $p.IsReadOnly) { $p.Value = $value }
    } catch { }
}

function Get-ScannedImage {
    # 1) Direct WIA transfer from the first scanner - no dialog, uses defaults.
    try {
        $dm = New-Object -ComObject WIA.DeviceManager
        $scanner = $null
        foreach ($info in @($dm.DeviceInfos)) {
            try {
                if ([int]$info.Type -eq 1) { $scanner = $info; break }
            } catch { }
        }
        if ($scanner) {
            $dev = $scanner.Connect()
            $item = $null
            foreach ($it in @($dev.Items)) {
                try {
                    if ([int]$it.CommandID -eq 1) { $item = $it; break }
                } catch { }
            }
            if (-not $item) { $item = @($dev.Items)[0] }
            if ($item) {
                # best effort: colour, chosen DPI, full page from the top-left
                Set-Prop $item 6146 1
                Set-Prop $item 6147 $Dpi
                Set-Prop $item 6148 $Dpi
                Set-Prop $item 6149 0
                Set-Prop $item 6150 0
                return $item.Transfer($jpegId)
            }
        }
    } catch {
        $script:directErr = $_.Exception.Message
    }
    # 2) Fallback: WIA's default-device acquire (no device picker).
    try {
        $dlg = New-Object -ComObject WIA.CommonDialog
        return $dlg.ShowAcquireImage(1, 1, 131072, 1, $true, $true, $false, 0)
    } catch {
        $msg = $_.Exception.Message
        if ($script:directErr) { $msg = $msg + ' (' + $script:directErr + ')' }
        throw ('No scanner answered: ' + $msg)
    }
}

$outPath = [IO.Path]::GetFullPath($Out)
$outDir = [IO.Path]::GetDirectoryName($outPath)
if ($outDir -and -not (Test-Path -LiteralPath $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}
$tmp = [IO.Path]::ChangeExtension($outPath, '.raw.tmp')
if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
if (Test-Path -LiteralPath $outPath) { Remove-Item -LiteralPath $outPath -Force -ErrorAction SilentlyContinue }

try {
    $img = Get-ScannedImage
    if (-not $img) { throw 'No scanner found. Install the scanner driver (WIA) on this PC, then try again.' }
    $img.SaveFile($tmp)
} catch {
    Write-Output $_.Exception.Message
    exit 1
}

try {
    if (-not (Test-Path -LiteralPath $tmp) -or (Get-Item -LiteralPath $tmp).Length -lt 100) {
        throw 'The scanner returned an empty page.'
    }
    # Re-encode as JPEG (works whatever format the driver produced).
    $src = [System.Drawing.Image]::FromFile($tmp)
    try {
        $codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() |
            Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1
        if ($codec) {
            $ep = New-Object System.Drawing.Imaging.EncoderParameters(1)
            $ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter(
                [System.Drawing.Imaging.Encoder]::Quality, [long]88)
            $src.Save($outPath, $codec, $ep)
        } else {
            $src.Save($outPath, [System.Drawing.Imaging.ImageFormat]::Jpeg)
        }
    } finally {
        $src.Dispose()
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
    $size = (Get-Item -LiteralPath $outPath).Length
    if ($size -lt 1024) { throw 'The scan came out empty.' }
    Write-Output ('Saved ' + $outPath + ' (' + [math]::Round($size / 1KB) + ' KB)')
    exit 0
} catch {
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $outPath -Force -ErrorAction SilentlyContinue
    Write-Output $_.Exception.Message
    exit 1
}
