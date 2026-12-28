# Run locally as Administrator after stopping the console instance.
# Explicitly creates an optional virtual-account service; no installation is
# started by ordinary DualSky Setup. Existing configuration and data retained.
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$InstallDir = $PSScriptRoot,
    [string]$DataDir,
    [switch]$Start,
    [switch]$OfflineDemo
)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'Run the service provisioning script with PowerShell 7 (pwsh). The service itself has no PowerShell dependency.' }
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$principal=[Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run locally from an elevated PowerShell.' }
$root=(Resolve-Path -LiteralPath $InstallDir).Path
if (-not $DataDir) { $DataDir=if ($env:DUALSKY_DATA_DIR) {$env:DUALSKY_DATA_DIR} else {Join-Path $root 'data'} }
$data=[IO.Path]::GetFullPath($DataDir)
if ($root.StartsWith('\\') -or $data.StartsWith('\\')) { throw 'Service files and SQLite data must be on a local disk.' }
foreach($p in @($root,$data)) {
    $qualifier=Split-Path -Qualifier $p
    $drive=Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$qualifier'"
    if ($drive.DriveType -ne 3) { throw "Not a local fixed drive: $p" }
}
$python=Join-Path $root 'python\python.exe'
$hostScript=Join-Path $root 'service_host.py'
$sourceConfig=Join-Path $root 'config.json'
$config=Join-Path $data 'service-config.json'
if (!(Test-Path -LiteralPath $python) -or !(Test-Path -LiteralPath $hostScript) -or !(Test-Path -LiteralPath $sourceConfig)) { throw 'Use the complete DualSky Windows installation.' }
if (Get-Service -Name DualSky -ErrorAction SilentlyContinue) { throw 'DualSky service already exists. Stop/inspect rather than replacing it.' }
$running=Get-CimInstance Win32_Process | Where-Object {$_.Name -match '^(python|pythonw|py)\.exe$' -and $_.CommandLine -match 'dualsky\.py'}
if ($running) { throw 'Stop the existing console with Ctrl+C before provisioning.' }
if (!(Test-Path -LiteralPath (Join-Path $data 'admin-auth.json'))) { throw 'Create your local administrator first. Use Start-DualSky.cmd --recover-admin with the same --data-dir.' }
if (!$PSCmdlet.ShouldProcess("DualSky on $root", 'Create restricted Windows service and grant its account access')) { return }
New-Item -ItemType Directory -Force -Path $data | Out-Null
if (!(Test-Path -LiteralPath $config)) { Copy-Item -LiteralPath $sourceConfig -Destination $config }
Write-Host "Service uses $config; existing $sourceConfig is preserved."
$bin='"'+$python+'" -u "'+$hostScript+'" --config "'+$config+'" --data-dir "'+$data+'"'
$startMode='auto'
if ($OfflineDemo) { $bin+=' --demo';$startMode='demand' }
# ArgumentList passes the quoted ImagePath intact, including spaces.
$psi=[Diagnostics.ProcessStartInfo]::new()
$psi.FileName=Join-Path $env:SystemRoot 'System32\sc.exe'
$psi.UseShellExecute=$false
foreach ($arg in @('create','DualSky','binPath=',$bin,'start=',$startMode,'obj=','NT SERVICE\DualSky','DisplayName=','DualSky ADS-B Receiver')) { $psi.ArgumentList.Add($arg) }
$proc=[Diagnostics.Process]::Start($psi);$proc.WaitForExit()
if ($proc.ExitCode -ne 0) { throw 'Could not create virtual-account service.' }
try {
    # No service access to unrelated files; never grant more than read/execute
    # to the program directory, and modify only its own data directory.
    & icacls.exe $root /grant 'NT SERVICE\DualSky:(OI)(CI)(RX)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Cannot grant service program read access.' }
    & icacls.exe $data /grant 'NT SERVICE\DualSky:(OI)(CI)(M)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Cannot grant service data access.' }
    # Generated TLS directories deliberately have inheritance disabled. When
    # LAN setup preceded service creation, grant this virtual account access
    # only to the configured certificate/key and their local TLS directory.
    $dashboard=(Get-Content -LiteralPath $config -Raw | ConvertFrom-Json).dashboard
    if ($dashboard.tls_cert -and $dashboard.tls_key) {
        foreach ($file in @($dashboard.tls_cert,$dashboard.tls_key)) {
            $full=[IO.Path]::GetFullPath([string]$file,$root)
            if (!(Test-Path -LiteralPath $full -PathType Leaf)) { throw "Configured TLS file missing: $full" }
            $parent=Split-Path -Parent $full
            # A generated protected directory may need explicit traversal.
            if ($parent.StartsWith($data.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $parent) -like 'tls-*') {
                & icacls.exe $parent /grant 'NT SERVICE\DualSky:(RX)' | Out-Null
                if ($LASTEXITCODE -ne 0) { throw 'Cannot grant service certificate-directory traversal.' }
            }
            & icacls.exe $full /grant 'NT SERVICE\DualSky:(R)' | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'Cannot grant read access to the configured TLS file.' }
        }
        Write-Host 'Configured TLS certificate/key granted read access to the DualSky service account.'
    }

    & sc.exe description DualSky 'DualSky receiver watchdog; preserves local captures and configuration.' | Out-Null
    & sc.exe failure DualSky reset= 86400 actions= restart/30000/restart/60000/none/0 | Out-Null
    if ($Start) { Start-Service DualSky }
} catch {
    & sc.exe delete DualSky | Out-Null
    throw
}
Write-Host 'Service created. Start-Service DualSky; Stop-Service DualSky for maintenance. Check data/service.log.'
