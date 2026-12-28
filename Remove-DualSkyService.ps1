[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference='Stop'
$svc=Get-Service DualSky -ErrorAction SilentlyContinue
if (!$svc) { Write-Host 'No DualSky service registered.'; return }
if (!$PSCmdlet.ShouldProcess('DualSky', 'Stop and remove only the service registration (retain files/data)')) { return }
if ($svc.Status -ne 'Stopped') { Stop-Service DualSky -ErrorAction Stop; $svc.WaitForStatus('Stopped',[TimeSpan]::FromSeconds(45)) }
& sc.exe delete DualSky
if ($LASTEXITCODE -ne 0) { throw 'Unable to delete service.' }
Write-Host 'Service registration removed. Configuration, data and program files retained. Existing service ACL entries remain for review.'
