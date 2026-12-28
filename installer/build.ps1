param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$work = Join-Path $env:RUNNER_TEMP ("dualsky-package-" + [Guid]::NewGuid().ToString('N'))
$stage = Join-Path $work 'stage'
$driverDir = Join-Path $work 'rtlsdr'
$release = New-Item -ItemType Directory -Force -Path $OutputDirectory
$output = $release.FullName
New-Item -ItemType Directory -Force -Path $stage, (Join-Path $stage 'decoder'), (Join-Path $stage 'python'), (Join-Path $stage 'licenses'), (Join-Path $stage 'installer') | Out-Null
# The native binary is the exact successful artifact from the private decoder
# repository's CI. This repository has no token for cross-repository checkout.
$nativeZip = Join-Path $PSScriptRoot 'vendor/DualSky1090-Win32-prototype.zip'
$sourceZip = Join-Path $PSScriptRoot 'vendor/DualSky1090-source.zip'
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $nativeZip).Hash.ToLowerInvariant() -ne '119ffeb96dd09ac74a1a7288abc43e87d855ac40737ff0275b96a4e5675386ec') { throw 'Native artifact checksum mismatch' }
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $sourceZip).Hash.ToLowerInvariant() -ne 'e261ece0d545ebf5b49ca949d44eef7a5ff837d894bb7d08baad471bbd390e72') { throw 'Decoder source snapshot checksum mismatch' }
Expand-Archive -LiteralPath $nativeZip -DestinationPath (Join-Path $work 'native')
Expand-Archive -LiteralPath $sourceZip -DestinationPath (Join-Path $work 'source')
$decoder = Join-Path $work 'source/DualSky1090-source'
$nativeExe = Join-Path $work 'native/dump1090.exe'
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $nativeExe).Hash.ToLowerInvariant() -ne 'ddc876437115886b1cabdae6f87345d4414c83647e3aae72e41b3513a5371c10') { throw 'Native EXE checksum mismatch' }


function Invoke-Checked([scriptblock]$Job) {
    & $Job
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $LASTEXITCODE" }
}
function Get-PeMachine([string]$Path) {
    $b = [IO.File]::ReadAllBytes($Path)
    if ($b.Length -lt 64 -or $b[0] -ne 0x4d -or $b[1] -ne 0x5a) { throw "Not a PE: $Path" }
    $offset = [BitConverter]::ToInt32($b, 0x3c)
    if ($offset -lt 0 -or $offset + 6 -gt $b.Length -or [BitConverter]::ToUInt32($b, $offset) -ne 0x4550) { throw "Bad PE header: $Path" }
    return [BitConverter]::ToUInt16($b, $offset + 4)
}
function Copy-X86([string]$From, [string]$To) {
    if ((Get-PeMachine $From) -ne 0x14c) { throw "Expected 32-bit decoder dependency: $From" }
    Copy-Item -LiteralPath $From -Destination $To
}

# Explicitly allowlist source types. Do not package live data, Git metadata,
# config backups, credentials, logs, captures or build work directories.
Get-ChildItem -LiteralPath $root -File | Where-Object { $_.Extension -in @('.py','.md','.cmd','.ps1') } | Copy-Item -Destination $stage
Copy-Item -LiteralPath (Join-Path $root 'web') -Destination $stage -Recurse
New-Item -ItemType Directory -Path (Join-Path $stage 'tests') | Out-Null
Get-ChildItem (Join-Path $root 'tests') -File -Filter '*.py' | Copy-Item -Destination (Join-Path $stage 'tests')
Copy-Item (Join-Path $PSScriptRoot '__init__.py'),(Join-Path $PSScriptRoot 'upgrade_config.py') -Destination (Join-Path $stage 'installer')
Copy-Item (Join-Path $root 'aircraft_registry.csv') -Destination $stage
Copy-Item (Join-Path $PSScriptRoot 'INSTALL.txt') -Destination $stage
Copy-Item (Join-Path $PSScriptRoot 'licenses/*') -Destination (Join-Path $stage 'licenses')
# Fresh config from tracked example only; ensure no personal values slip in.
$config = Get-Content -Raw (Join-Path $root 'config.json') | ConvertFrom-Json
if ($null -ne $config.site.latitude -or $null -ne $config.site.longitude -or @($config.receivers | Where-Object { $null -ne $_.device_identity }).Count -gt 0) { throw 'Release refuses a non-template station/receiver configuration' }
if ($config.mlat.feedback_url -or $config.enrichment.url) { throw 'Release refuses configured external endpoints' }
$config.decoder_exe = 'decoder/dump1090-dualsky.exe'
$config | ConvertTo-Json -Depth 30 | Set-Content -Encoding utf8NoBOM (Join-Path $stage 'config.json')
Copy-X86 $nativeExe (Join-Path $stage 'decoder/dump1090-dualsky.exe')
Copy-X86 (Join-Path $decoder 'winposixclock/winposixclock.dll') (Join-Path $stage 'decoder/winposixclock.dll')
Copy-Item (Join-Path $decoder 'COPYING') (Join-Path $stage 'licenses/COPYING.dump1090')
Copy-Item (Join-Path $decoder 'LICENSE') (Join-Path $stage 'licenses/LICENSE.dump1090')

# Reproducible, pinned upstream V4 user-space driver release for fresh installs.
# The installer never replaces an already-present known-working driver DLL.
$driverZip = Join-Path $work 'RTL-SDR-Blog-v1.3.6-Windows.zip'
Invoke-WebRequest -Uri 'https://github.com/rtlsdrblog/rtl-sdr-blog/releases/download/v1.3.6/Release.zip' -OutFile $driverZip
Expand-Archive -LiteralPath $driverZip -DestinationPath $driverDir
$candidates = @(Get-ChildItem -LiteralPath $driverDir -Filter 'rtlsdr.dll' -Recurse -File | Where-Object { (Get-PeMachine $_.FullName) -eq 0x14c })
if ($candidates.Count -ne 1) { throw "Expected one official x86 rtlsdr.dll, found $($candidates.Count)" }
$x86 = $candidates[0].Directory.FullName
foreach ($name in @('rtlsdr.dll', 'pthreadVC2.dll', 'msvcr100.dll')) {
    Copy-X86 (Join-Path $x86 $name) (Join-Path $stage "decoder/$name")
}
foreach ($file in Get-ChildItem -LiteralPath $x86 -Filter '*.dll' -File) {
    if ($file.Name -notin @('rtlsdr.dll','pthreadVC2.dll','msvcr100.dll','winposixclock.dll')) {
        Copy-X86 $file.FullName (Join-Path $stage "decoder/$($file.Name)")
    }
}
@'
# Packaged decoder

DualSky1090 is the experimental 32-bit decoder built from the pinned
dump1090_DualSky source. Fresh installations use the RTL-SDR Blog V1.3.6
x86 distribution. Existing DLLs are preserved. A previous stock
dump1090.exe, if available in this folder, remains available as fallback.
See licenses and corresponding sources in the release.
'@ | Set-Content -Encoding utf8NoBOM (Join-Path $stage 'decoder/README.md')

# CPython embeddable runtime -- use the same patched version as CI.
$pyver = (& python -c "import platform; print(platform.python_version())").Trim()
if ($LASTEXITCODE -ne 0 -or $pyver -notmatch '^3\.14\.\d+$') { throw "Unexpected Python version $pyver" }
$pyzip = Join-Path $work 'python-embed.zip'
Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$pyver/python-$pyver-embed-amd64.zip" -OutFile $pyzip
Expand-Archive -LiteralPath $pyzip -DestinationPath (Join-Path $stage 'python')
$pth = @(Get-ChildItem -LiteralPath (Join-Path $stage 'python') -Filter '*._pth' -File)
if ($pth.Count -ne 1) { throw 'Missing embeddable Python path file' }
# Resolve import paths relative to python.exe. No machine Python or pip needed.
Add-Content -Encoding ascii -LiteralPath $pth[0].FullName -Value "`r`n.."
Invoke-Checked { & (Join-Path $stage 'python/python.exe') -c "import sqlite3, ctypes, dualsky; print(dualsky.VERSION)" }
Invoke-Checked { & (Join-Path $stage 'python/python.exe') (Join-Path $stage 'dualsky.py') --probe --no-browser }

# Provide exact corresponding source archives alongside the binary release.
Copy-Item -LiteralPath $sourceZip -Destination (Join-Path $output 'DualSky1090-source.zip')
Invoke-WebRequest -Uri 'https://github.com/rtlsdrblog/rtl-sdr-blog/archive/refs/tags/v1.3.6.zip' -OutFile (Join-Path $output 'RTL-SDR-Blog-v1.3.6-source.zip')
Copy-Item (Join-Path $PSScriptRoot 'RELEASE-NOTES.md') -Destination $output

$compiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'Inno Setup 6 not found on runner' }
$payload=Join-Path $work 'payload'
Invoke-Checked { & python (Join-Path $root 'update_transaction.py') build-payload $stage $payload '1.4.4-alpha.2' }
Copy-Item -LiteralPath (Join-Path $payload 'package-manifest.json') -Destination (Join-Path $stage 'package-manifest.json')
Invoke-Checked { & $compiler "/DStageDir=$stage" "/DOutputPath=$output" (Join-Path $PSScriptRoot 'setup.iss') }
$installer = Join-Path $output 'DualSky-1.4.4-Alpha.2-Setup-x64.exe'
if (!(Test-Path -LiteralPath $installer -PathType Leaf)) { throw 'Missing installer' }
Invoke-Checked { & $compiler "/DPayloadDir=$payload" "/DOutputPath=$output" (Join-Path $PSScriptRoot 'payload.iss') }
if (!(Test-Path -LiteralPath (Join-Path $output 'DualSky-1.4.4-Alpha.2-Update-x64.exe') -PathType Leaf)) { throw 'Missing extract-only update payload' }
$assetNames = @('DualSky-1.4.4-Alpha.2-Setup-x64.exe', 'DualSky-1.4.4-Alpha.2-Update-x64.exe', 'DualSky1090-source.zip', 'RTL-SDR-Blog-v1.3.6-source.zip')
$assetNames | ForEach-Object { $hash = Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $output $_); "$($hash.Hash.ToLowerInvariant())  $_" } | Set-Content -Encoding ascii (Join-Path $output 'SHA256SUMS.txt')
Write-Host "Installer size: $((Get-Item $installer).Length) bytes"
