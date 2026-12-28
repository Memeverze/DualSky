param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
$installerExe = (Resolve-Path -LiteralPath $Installer).Path
$target = Join-Path $env:RUNNER_TEMP ('DualSky smoke ' + [Guid]::NewGuid().ToString('N'))
$log = Join-Path $env:RUNNER_TEMP 'dualsky-setup-test.log'
function Install-Test {
    $p = Start-Process -FilePath $installerExe -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',"/DIR=`"$target`"","/LOG=`"$log`"") -Wait -PassThru
    if ($p.ExitCode -ne 0) { Get-Content -LiteralPath $log -Tail 80; throw "Setup exited $($p.ExitCode)" }
}
try {
    Install-Test
    $config = Join-Path $target 'config.json'
    $settings = Get-Content -LiteralPath $config -Raw | ConvertFrom-Json
    if ($settings.decoder_exe -ne 'decoder/dump1090-dualsky.exe') { throw 'Fresh installer did not select modified decoder' }
    $py = Join-Path $target 'python/python.exe'
    & $py (Join-Path $target 'dualsky.py') --probe --no-browser
    if ($LASTEXITCODE -ne 0) { throw 'Installed decoder no-hardware probe failed' }
    Push-Location $target
    try {
        & $py -m unittest discover -s tests -q
        if ($LASTEXITCODE -ne 0) { throw 'Installed application tests failed' }
    } finally { Pop-Location }
    # Real SCM lifecycle using a virtual account, OFFLINE demo only.
    $serviceData = Join-Path $target 'service-demo-data'
    New-Item -ItemType Directory -Force $serviceData | Out-Null
    Push-Location $target
    try {
        & $py -c "import sys;from admin_auth import Auth;Auth(sys.argv[1]).recover('fixture-password-not-used-on-live-systems')" $serviceData
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare fixture admin' }
        & (Join-Path $target 'Install-DualSkyService.ps1') -InstallDir $target -DataDir $serviceData -OfflineDemo -Start
        $ok=$false
        for ($i=0;$i -lt 60;$i++) {
            try {
                $health=Invoke-RestMethod 'http://127.0.0.1:8100/api/health' -TimeoutSec 2
                if ($health.demo) { $ok=$true;break }
            } catch {}
            Start-Sleep -Seconds 1
        }
        if (!$ok) { throw 'Offline virtual-account Windows service did not become healthy' }
        Stop-Service DualSky -ErrorAction Stop
        (Get-Service DualSky).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(45))
        Write-Host 'PASS: real Windows SCM start, offline child health, graceful stop.'
    } finally {
        if (Get-Service DualSky -ErrorAction SilentlyContinue) { & (Join-Path $target 'Remove-DualSkyService.ps1') }
        if (Test-Path (Join-Path $serviceData 'service.log')) { Get-Content (Join-Path $serviceData 'service.log') -Tail 20 }
        Pop-Location
    }
    # Simulate existing config/data/registry in the install directory.
    $settings.decoder_exe = 'decoder/dump1090.exe'
    $settings.site.name = 'upgrade retained'
    $settings.mlat.port = 30135
    $settings | ConvertTo-Json -Depth 30 | Set-Content -Encoding utf8NoBOM -LiteralPath $config
    New-Item -ItemType Directory -Force (Join-Path $target 'data') | Out-Null
    Set-Content -Encoding ascii (Join-Path $target 'data/keep.txt') 'retained'
    Set-Content -Encoding ascii (Join-Path $target 'aircraft_registry.csv') 'retained registry'
    $driver = Join-Path $target 'decoder/rtlsdr.dll'
    # Mark the test DLL (no further live probe using the modified test file).
    $stream = [IO.File]::Open($driver, [IO.FileMode]::Append)
    try { $stream.WriteByte(123) } finally { $stream.Dispose() }
    $driverHash = (Get-FileHash -LiteralPath $driver).Hash
    Install-Test
    $upgraded = Get-Content -LiteralPath $config -Raw | ConvertFrom-Json
    if ($upgraded.site.name -ne 'upgrade retained' -or $upgraded.mlat.port -ne 30135 -or $upgraded.decoder_exe -ne 'decoder/dump1090-dualsky.exe') { throw 'Upgrade lost existing configuration' }
    if ((Get-ChildItem -LiteralPath $target -Filter 'config.before-decoder-*.json').Count -lt 1) { throw 'Upgrade did not back up config' }
    if ((Get-FileHash -LiteralPath $driver).Hash -ne $driverHash) { throw 'Upgrade replaced existing driver' }
    if ((Get-Content (Join-Path $target 'data/keep.txt')) -ne 'retained' -or (Get-Content (Join-Path $target 'aircraft_registry.csv')) -ne 'retained registry') { throw 'Upgrade lost data or registry' }
    Write-Host 'PASS: fresh silent installation, embedded Python, modified Win32 decoder probe, tests, upgrade config/history/registry and DLL retention.'
} finally {
    $uninstaller = Get-ChildItem -LiteralPath $target -Filter 'unins*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($uninstaller) {
        $p = Start-Process -FilePath $uninstaller.FullName -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Uninstaller exited $($p.ExitCode)" }
        if (!(Test-Path -LiteralPath (Join-Path $target 'config.json')) -or !(Test-Path -LiteralPath (Join-Path $target 'data/keep.txt'))) { throw 'Uninstaller removed retained config or data' }
        Write-Host 'PASS: uninstall kept user config and data.'
    }
}
