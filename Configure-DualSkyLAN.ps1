# PowerShell 7.4+ on Windows: generate a local self-signed TLS certificate,
# configure the explicit selected private hostname/IP, optionally add one
# private-profile inbound rule. No certificate is silently trusted.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory=$true)][string]$Address,
    [string]$DataDir,
    [string]$Config,
    [switch]$Firewall
)
$ErrorActionPreference='Stop'
if ($PSVersionTable.PSVersion -lt [version]'7.4') { throw 'PowerShell 7.4+ is required for PEM export; alternatively use your existing certificate with --enable-lan.' }
$ip=$null
if (![Net.IPAddress]::TryParse($Address,[ref]$ip) -or $ip.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork) { throw 'Enter the actual private IPv4 of the receiver node.' }
if (!(Get-NetIPAddress -AddressFamily IPv4 -IPAddress $Address -ErrorAction SilentlyContinue)) { throw 'Address is not assigned to this Windows node.' }
$b=$ip.GetAddressBytes()
if (!($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168) -or ($b[0] -eq 100 -and $b[1] -ge 64 -and $b[1] -le 127))) { throw 'Use a private LAN/VPN address.' }
$root=$PSScriptRoot
$py=Join-Path $root 'python\python.exe'
if (!(Test-Path -LiteralPath $py)) { throw 'Embedded Python not found.' }
# Resolve exactly the same paths as ordinary startup, including an existing
# matching service. Explicit overrides remain possible.
$pathArgs=@('--print-runtime-paths')
if ($Config) { $pathArgs+=@('--config',$Config) }
if ($DataDir) { $pathArgs+=@('--data-dir',$DataDir) }
$paths=& $py (Join-Path $root 'dualsky.py') @pathArgs
if ($LASTEXITCODE -ne 0) { throw 'Cannot determine the active DualSky configuration.' }
$resolved=$paths | ConvertFrom-Json
$Config=$resolved.config
$data=$resolved.data_dir
Write-Host "Configuring LAN HTTPS for $Config"

$certDir=Join-Path $data ('tls-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
if ($Firewall) {
    $id=[Security.Principal.WindowsIdentity]::GetCurrent()
    if (!([Security.Principal.WindowsPrincipal]::new($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Firewall change requires elevated PowerShell.' }
}
if (!$PSCmdlet.ShouldProcess($Address,'Generate local TLS certificate and configure authenticated HTTPS')) { return }
New-Item -ItemType Directory -Path $certDir | Out-Null
# Restrict the fresh key directory to its creator, administrators and SYSTEM.
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $certDir /inheritance:r /grant:r "*${sid}:(OI)(CI)(F)" '*S-1-5-18:(OI)(CI)(F)' '*S-1-5-32-544:(OI)(CI)(F)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not secure certificate directory.' }
if (Get-Service DualSky -ErrorAction SilentlyContinue) {
    & icacls.exe $certDir /grant 'NT SERVICE\DualSky:(OI)(CI)(RX)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not grant service read access to TLS key.' }
}
$rsa=[Security.Cryptography.RSA]::Create(3072)
try {
    $req=[Security.Cryptography.X509Certificates.CertificateRequest]::new("CN=$Address",$rsa,[Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $san=[Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
    $san.AddIpAddress($ip);$san.AddIpAddress([Net.IPAddress]::Loopback);$san.AddDnsName('localhost')
    $req.CertificateExtensions.Add($san.Build())
    $req.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($false,$false,0,$true))
    $oidCollection=[Security.Cryptography.OidCollection]::new();[void]$oidCollection.Add([Security.Cryptography.Oid]::new('1.3.6.1.5.5.7.3.1'))
    $req.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($oidCollection,$false))
    $cert=$req.CreateSelfSigned([DateTimeOffset]::UtcNow.AddMinutes(-5),[DateTimeOffset]::UtcNow.AddDays(365))
    $certFile=Join-Path $certDir 'certificate.pem';$keyFile=Join-Path $certDir 'private-key.pem'
    [IO.File]::WriteAllText($certFile,$cert.ExportCertificatePem())
    [IO.File]::WriteAllText($keyFile,$rsa.ExportPkcs8PrivateKeyPem())
    [IO.File]::WriteAllBytes((Join-Path $certDir 'certificate.cer'),$cert.Export([Security.Cryptography.X509Certificates.X509ContentType]::Cert))
    & $py (Join-Path $root 'dualsky.py') --config $Config --data-dir $data --enable-lan $certFile $keyFile
    if ($LASTEXITCODE -ne 0) { throw 'LAN configuration failed; stop DualSky and confirm admin setup.' }
    Write-Host ('Certificate SHA-256: '+$cert.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256))
    Write-Host "Verify the certificate on each remote client before trusting it. Certificate file: $certFile"
} finally {
    if ($cert) {$cert.Dispose()}
    $rsa.Dispose()
}
if ($Firewall) {
    $port=(Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json).dashboard.port
    $name="DualSky-HTTPS-$port"
    if (Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue) { throw "Firewall rule $name already exists; review it instead of replacing it." }
    New-NetFirewallRule -Name $name -DisplayName 'DualSky HTTPS (private local subnet)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $port -LocalAddress $Address -RemoteAddress LocalSubnet -Profile Private | Out-Null
}
Write-Host "Start DualSky and open https://${Address}:$((Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json).dashboard.port)/"
