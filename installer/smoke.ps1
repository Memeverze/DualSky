param(
    [Parameter(Mandatory=$true)][string]$Installer,
    [Parameter(Mandatory=$true)][string]$UpdateBundle
)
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
        # Simulate a certificate created before the virtual service exists.
        $certDir=Join-Path $serviceData 'tls-ci-protected'
        New-Item -ItemType Directory -Path $certDir | Out-Null
        $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        & icacls.exe $certDir /inheritance:r /grant:r "*${sid}:(OI)(CI)(F)" '*S-1-5-18:(OI)(CI)(F)' '*S-1-5-32-544:(OI)(CI)(F)' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Fixture TLS ACL failed' }
        $rsa=[Security.Cryptography.RSA]::Create(2048)
        try {
            $req=[Security.Cryptography.X509Certificates.CertificateRequest]::new('CN=DualSky offline CI fixture',$rsa,[Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)
            $cert=$req.CreateSelfSigned([DateTimeOffset]::UtcNow.AddMinutes(-5),[DateTimeOffset]::UtcNow.AddDays(1))
            $certPath=Join-Path $certDir 'cert.pem';$keyPath=Join-Path $certDir 'key.pem'
            [IO.File]::WriteAllText($certPath,$cert.ExportCertificatePem())
            [IO.File]::WriteAllText($keyPath,$rsa.ExportPkcs8PrivateKeyPem())
            $cert.Dispose()
        } finally { $rsa.Dispose() }
        $serviceCfg=Get-Content -LiteralPath $config -Raw | ConvertFrom-Json
        $serviceCfg.dashboard.host='0.0.0.0'
        $serviceCfg.dashboard.tls_cert=$certPath
        $serviceCfg.dashboard.tls_key=$keyPath
        $serviceCfg | ConvertTo-Json -Depth 30 | Set-Content -Encoding utf8NoBOM -LiteralPath (Join-Path $serviceData 'service-config.json')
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
        if (!(Select-String -LiteralPath (Join-Path $serviceData 'service.log') -SimpleMatch 'Offline service TLS preflight: 0.0.0.0 (certificate loaded and bind checked)')) { throw 'Service could not load pre-existing protected TLS key or bind wildcard' }
        Write-Host 'PASS: virtual account loads pre-existing protected TLS certificate and binds wildcard offline.'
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
    # End-to-end signed update test, using a short-lived, CI-local signing
    # certificate. The actual release payload remains unsigned and is never
    # modified for this fixture. No credentials/keys are exported or published.
    $bundle=(Resolve-Path -LiteralPath $UpdateBundle).Path
    $stageDir=Join-Path $target 'data/update-staging'
    $backupRoot=Join-Path $env:RUNNER_TEMP ('DualSky update tests ' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $stageDir | Out-Null
    $name='DualSky-1.4.4-Alpha.4-Update-x64.exe'
    $staged=Join-Path $stageDir $name
    Copy-Item -LiteralPath $bundle -Destination $staged
    $meta=Join-Path $stageDir "$name.json"
    function Write-StageMetadata {
        @{
            tag='v1.4.4-alpha.4';name=$name;size=(Get-Item -LiteralPath $staged).Length
            sha256=(Get-FileHash -LiteralPath $staged -Algorithm SHA256).Hash.ToLowerInvariant()
            url="https://github.com/Memeverze/DualSky/releases/download/v1.4.4-alpha.4/$name"
        } | ConvertTo-Json | Set-Content -LiteralPath $meta -Encoding utf8NoBOM
    }
    # Only change the version declaration of the fixture so the signed copy is a
    # strictly newer release; no real user installation or downgrade bypass.
    $manager=Join-Path $target 'dualsky.py'
    $oldCode=(Get-Content -LiteralPath $manager -Raw).Replace('VERSION = "1.4.4-alpha.4"','VERSION = "1.4.4-alpha.1"')
    Set-Content -LiteralPath $manager -Value $oldCode -Encoding utf8NoBOM
    $oldHash=(Get-FileHash -LiteralPath $manager).Hash
    Write-StageMetadata
    $rejected=$false
    try { & (Join-Path $target 'Apply-DualSkyUpdate.ps1') -InstallDir $target -DataDir (Join-Path $target 'data') -Config $config -BackupRoot $backupRoot -Manifest $meta -SignerSha256 ('0'*64) -ConfirmMaintenance }
    catch { $rejected=$true;Write-Host 'PASS: unsigned payload refused at the trust gate.' }
    if (!$rejected -or (Get-FileHash -LiteralPath $manager).Hash -ne $oldHash) { throw 'Unsigned payload was not refused safely' }
    $cert=$null;$publicCert=Join-Path $env:RUNNER_TEMP ('dualsky-fixture-'+[Guid]::NewGuid().ToString('N')+'.cer')
    try {
        $cert=New-SelfSignedCertificate -Type CodeSigningCert -Subject ('CN=DualSky CI test only '+[Guid]::NewGuid().ToString('N')) -CertStoreLocation Cert:\CurrentUser\My -KeyAlgorithm RSA -KeyLength 2048 -HashAlgorithm SHA256 -NotAfter (Get-Date).AddDays(1)
        Export-Certificate -Cert $cert -FilePath $publicCert | Out-Null
        Import-Certificate -FilePath $publicCert -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
        Import-Certificate -FilePath $publicCert -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null
        $signed=Set-AuthenticodeSignature -FilePath $staged -Certificate $cert -HashAlgorithm SHA256
        if ($signed.Status -ne 'Valid') { throw "CI-local test signature invalid: $($signed.Status)" }
        $pin=$cert.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256)
        Write-StageMetadata
        $rejected=$false
        try { & (Join-Path $target 'Apply-DualSkyUpdate.ps1') -InstallDir $target -DataDir (Join-Path $target 'data') -Config $config -BackupRoot $backupRoot -Manifest $meta -SignerSha256 ('0'*64) -ConfirmMaintenance }
        catch { $rejected=$true;Write-Host 'PASS: valid signature with wrong publisher pin refused.' }
        if (!$rejected -or (Get-FileHash -LiteralPath $manager).Hash -ne $oldHash) { throw 'Wrong signer pin accepted' }
        $beforeConfig=(Get-FileHash -LiteralPath $config).Hash
        & (Join-Path $target 'Apply-DualSkyUpdate.ps1') -InstallDir $target -DataDir (Join-Path $target 'data') -Config $config -BackupRoot $backupRoot -Manifest $meta -SignerSha256 $pin -ConfirmMaintenance
        $committed=@(Get-ChildItem -LiteralPath $backupRoot -Directory | Where-Object { (Test-Path (Join-Path $_.FullName 'transaction.json')) -and (Get-Content (Join-Path $_.FullName 'transaction.json') -Raw | ConvertFrom-Json).state -eq 'committed' })
        if ($committed.Count -ne 1) { throw 'Missing committed update transaction' }
        if (!(Select-String -LiteralPath $manager -SimpleMatch 'VERSION = "1.4.4-alpha.4"') -or (Get-FileHash -LiteralPath $config).Hash -ne $beforeConfig -or (Get-FileHash -LiteralPath $driver).Hash -ne $driverHash -or (Get-Content (Join-Path $target 'data/keep.txt')) -ne 'retained') { throw 'Signed transaction failed to preserve program/config/data/driver' }
        Write-Host 'PASS: dedicated extract-only signed payload, verified backup and no-hardware post-update probe.'
        $tx=$committed[0].FullName
        & (Join-Path $tx 'tools/Apply-DualSkyUpdate.ps1') -Mode Rollback -InstallDir $target -DataDir (Join-Path $target 'data') -Transaction $tx -ConfirmMaintenance
        if ((Get-FileHash -LiteralPath $manager).Hash -ne $oldHash -or (Get-FileHash -LiteralPath $config).Hash -ne $beforeConfig -or (Get-FileHash -LiteralPath $driver).Hash -ne $driverHash -or (Get-Content (Join-Path $target 'data/keep.txt')) -ne 'retained') { throw 'Offline rollback did not preserve original program/data' }
        Write-Host 'PASS: signed update and byte-exact program rollback on Windows.'
    } finally {
        if ($cert) {
            foreach ($store in @('Root','TrustedPublisher')) { Remove-Item -LiteralPath "Cert:\LocalMachine\$store\$($cert.Thumbprint)" -Force -ErrorAction SilentlyContinue }; Remove-Item -LiteralPath "Cert:\CurrentUser\My\$($cert.Thumbprint)" -Force -ErrorAction SilentlyContinue
        }
        Remove-Item -LiteralPath $publicCert -Force -ErrorAction SilentlyContinue
    }

} finally {
    $uninstaller = Get-ChildItem -LiteralPath $target -Filter 'unins*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($uninstaller) {
        $p = Start-Process -FilePath $uninstaller.FullName -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Uninstaller exited $($p.ExitCode)" }
        if (!(Test-Path -LiteralPath (Join-Path $target 'config.json')) -or !(Test-Path -LiteralPath (Join-Path $target 'data/keep.txt'))) { throw 'Uninstaller removed retained config or data' }
        Write-Host 'PASS: uninstall kept user config and data.'
    }
}
