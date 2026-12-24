param(
    [Parameter(Mandatory=$true)][string]$SourceDirectory,
    [string]$ModifiedExe,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$src = (Resolve-Path -LiteralPath $SourceDirectory).Path
$dst = Join-Path $PSScriptRoot 'decoder'
New-Item -ItemType Directory -Path $dst -Force | Out-Null
$names = @('dump1090.exe','rtlsdr.dll','libusb-1.0.dll','pthreadVC2.dll','winposixclock.dll')
function Copy-Checked($source,$destination) {
    if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw "Required file missing: $source" }
    if ((Test-Path -LiteralPath $destination) -and !$Force) {
        if ((Get-FileHash -LiteralPath $source).Hash -eq (Get-FileHash -LiteralPath $destination).Hash) { return }
        throw "Different destination exists: $destination. Stop DualSky and use -Force only after backing up."
    }
    Copy-Item -LiteralPath $source -Destination $destination -Force:$Force
}
# Validate all required input before any copying.
foreach($name in $names) { if (!(Test-Path -LiteralPath (Join-Path $src $name) -PathType Leaf)) { throw "Required file missing: $name" } }
foreach($name in $names) { Copy-Checked (Join-Path $src $name) (Join-Path $dst $name) }
Get-ChildItem -LiteralPath $src -File | Where-Object { $_.Name -match '^(msvcr\d+\.dll|COPYING\..+|NOTICE\..+)$' } |
    ForEach-Object { Copy-Checked $_.FullName (Join-Path $dst $_.Name) }
if ($ModifiedExe) {
    $new = (Resolve-Path -LiteralPath $ModifiedExe).Path
    Copy-Checked $new (Join-Path $dst 'dump1090-dualsky.exe')
    Write-Host 'Modified decoder staged. Set "decoder_exe": "decoder/dump1090-dualsky.exe" in config.json after stopping DualSky.'
}
Write-Host 'Stock decoder is available as decoder/dump1090.exe. Keep existing V4-compatible DLLs.'
