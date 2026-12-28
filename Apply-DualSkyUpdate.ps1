# Explicit, local offline maintenance only. Never runs unsigned releases.
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Apply','Rollback')][string]$Mode='Apply',
    [string]$InstallDir=$PSScriptRoot,
    [string]$DataDir,
    [string]$Config,
    [string]$BackupRoot=(Join-Path $env:LOCALAPPDATA 'DualSkyUpdateBackups'),
    [string]$Manifest,
    [string]$SignerSha256,
    [string]$Transaction,
    [switch]$ConfirmMaintenance
)
$ErrorActionPreference='Stop'
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'Use PowerShell 7 (pwsh).' }
if (!$ConfirmMaintenance) { throw 'Stop the console/service, review the maintenance plan and explicitly pass -ConfirmMaintenance.' }
if (!$DataDir) { $DataDir=Join-Path $InstallDir 'data' }
if (!$Config) { $Config=Join-Path $InstallDir 'config.json' }
$root=[IO.Path]::GetFullPath($InstallDir)
$data=[IO.Path]::GetFullPath($DataDir)
$configFile=[IO.Path]::GetFullPath($Config)
function Confirm-LocalPath([string]$path) {
    if ($path.StartsWith('\\')) { throw 'UNC storage is not supported for update transactions.' }
    $qualifier=Split-Path -Qualifier $path
    $disk=Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$qualifier'"
    if ($disk.DriveType -ne 3) { throw "Local fixed drive required: $path" }
    # Never use junctions, symlinks or other reparse points.
    $parent=$path
    while ($parent) {
        if (Test-Path -LiteralPath $parent) {
            if ((Get-Item -LiteralPath $parent -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point refused: $parent" }
        }
        $next=Split-Path -Parent $parent
        if ($next -eq $parent) { break }
        $parent=$next
    }
}
function Test-Under([string]$child,[string]$parent) {
    $c=$child.TrimEnd('\')+'\';$p=$parent.TrimEnd('\')+'\'
    return $c.StartsWith($p,[StringComparison]::OrdinalIgnoreCase)
}
foreach($p in @($root,$data,$configFile)) { Confirm-LocalPath $p }
$svc=Get-CimInstance Win32_Service -Filter "Name='DualSky'"
if ($svc -and ($svc.State -ne 'Stopped' -or $svc.StartMode -ne 'Disabled')) { throw 'Stop the service and temporarily disable startup first for power-loss safety. No service changes are made automatically.' }
if ($Mode -eq 'Apply') {
    if (!$Manifest -or $SignerSha256 -notmatch '^[a-fA-F0-9]{64}$') { throw 'Choose a staged Update-x64.exe.json manifest and independently trusted SHA-256 signer fingerprint.' }
    $doc=[IO.Path]::GetFullPath($Manifest);Confirm-LocalPath $doc
    $backup=[IO.Path]::GetFullPath($BackupRoot);Confirm-LocalPath $backup
    $transactionPath=Join-Path $backup ('txn-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[Guid]::NewGuid().ToString('N'))
} else {
    if (!$Transaction) { throw 'Select the exact transaction folder to roll back.' }
    $transactionPath=[IO.Path]::GetFullPath($Transaction);Confirm-LocalPath $transactionPath
}
if ((Test-Under $transactionPath $root) -or (Test-Under $transactionPath $data) -or (Test-Under $root $transactionPath) -or (Test-Under $data $transactionPath)) { throw 'The transaction must be outside the installation and data folders.' }
if (!$PSCmdlet.ShouldProcess("$root (data: $data)", "$Mode signed offline transaction; backup: $transactionPath")) { return }
$tools=Join-Path $transactionPath 'tools'
if ($Mode -eq 'Apply') {
    New-Item -ItemType Directory -Path $transactionPath -Force | Out-Null
    # Backups contain private config, TLS keys and traffic. The service account
    # is deliberately not granted access to this external directory.
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $transactionPath /inheritance:r /grant:r "*${sid}:(OI)(CI)(F)" '*S-1-5-18:(OI)(CI)(F)' '*S-1-5-32-544:(OI)(CI)(F)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Failed to restrict the transaction folder ACL; no update attempted.' }
    New-Item -ItemType Directory -Path $tools | Out-Null
    Confirm-LocalPath (Join-Path $root 'python')
    # Copy an independent runtime (the installed one can then be replaced).
    # Reject nested reparse points before copying.
    if (Get-ChildItem -LiteralPath (Join-Path $root 'python') -Recurse -Force | Where-Object {$_.Attributes -band [IO.FileAttributes]::ReparsePoint}) { throw 'Runtime contains a reparse point.' }
    Copy-Item -LiteralPath (Join-Path $root 'python') -Destination $tools -Recurse
    foreach($name in @('update_transaction.py','release_update.py','admin_auth.py','appliance.py','Apply-DualSkyUpdate.ps1')) {
        $path=Join-Path $root $name;Confirm-LocalPath $path;Copy-Item -LiteralPath $path -Destination $tools
    }
} else {
    Confirm-LocalPath $tools
}
$python=Join-Path $tools 'python/python.exe';$helper=Join-Path $tools 'update_transaction.py'
if (!(Test-Path -LiteralPath $python -PathType Leaf) -or !(Test-Path -LiteralPath $helper -PathType Leaf)) { throw 'Independent transaction recovery tools missing.' }
Write-Host "Private transaction folder: $transactionPath"
$argsForHelper=@($Mode.ToLowerInvariant(),'--root',$root,'--data',$data,'--transaction',$transactionPath,'--confirm')
if ($Mode -eq 'Apply') { $argsForHelper+=@('--config',$configFile,'--manifest',$doc,'--signer',$SignerSha256.ToLowerInvariant()) }
$oldShell=$env:DUALSKY_PWSH
try {
    $env:DUALSKY_PWSH=Join-Path $PSHOME 'pwsh.exe'
    & $python -B $helper @argsForHelper
    $helperExit=$LASTEXITCODE
} finally { $env:DUALSKY_PWSH=$oldShell }
if ($helperExit -ne 0) { throw "Transaction failed/refused. Inspect $transactionPath and preserve the private backup." }
Write-Host 'Receiver remains stopped. Start manually after reviewing the result.'
