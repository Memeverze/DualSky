# DualSky v1.4.4 Alpha 3 — appliance foundation and update recovery

This is an opt-in Windows prerelease, not a replacement for the working receiver
until you choose to upgrade. The two decoder roles, Beast ports, elected MLAT
clock, research isolation and RF policy are unchanged.

## Upgrade and first launch

1. Stop the old console with Ctrl+C. Back up the entire installation and its
   local data directory, including any external DUALSKY_DATA_DIR. Install on
   a local fixed drive, not a UNC path or mapped NAS share.
2. Run the prerelease Setup executable, select the existing installation and
   retain your decoder selection unless you deliberately want to change it.
3. Start DualSky locally. Open http://127.0.0.1:8099/ (or your configured
   dashboard port). The first console prints a one-time setup code; enter it
   in the local WebUI with a unique administrator password. The next prototype
   accepts 4–256 characters for both administrator and viewer; a longer,
   unique password is strongly recommended, especially on LAN/VPN. Do not
   share the setup code or password.
4. Verify RX1 remains V3c, RX2 remains V4, merged Beast TCP 30005 and elected
   single-clock MLAT TCP 30035 continue to reach the feeder VM.

Read/write dashboards and API requests now require authentication. Optional
viewer credentials grant read-only reception/history views, not settings,
diagnostics exports or controls. Session cookies are HttpOnly and SameSite
Strict (Secure on HTTPS), expire after 12 hours or one hour idle, and are
invalidated on logout/password changes. Sessions are not restored on restart.
State-changing HTTP requests also require a session CSRF token and exact
same-origin check. Passwords use individually salted PBKDF2-HMAC-SHA256.
Passwords and monitoring tokens are not included in diagnostics exports.

## LAN administration (direct HTTPS)

A configured wildcard listener **fails closed to loopback** until an admin
exists and a valid certificate/private key can be loaded. Raw remote HTTP
credentials are not supported. Do not port-forward the dashboard or Beast
ports to the Internet. The underlying unencrypted Beast ports still need
their own trusted-network firewall restrictions.

After creating the administrator, stop the console. With PowerShell 7.4+,
from the installed directory, run the following using your actual private IP:

    pwsh -File .\Configure-DualSkyLAN.ps1 -Address 'RECEIVER_PRIVATE_IP'

Optionally add -Firewall in an elevated PowerShell to add a narrowly scoped
Private-profile rule for the selected IPv4 address, dashboard port, and
local subnet. It will refuse to overwrite an existing rule. Configure VPN
firewall rules yourself if necessary. It generates a local one-year TLS
certificate, prints its SHA-256 fingerprint and writes the public .cer file
alongside the PEM. Verify the fingerprint out-of-band and trust only that
public certificate on each authorized client, or use your own trusted
certificate. Never copy or share private-key.pem. A certificate warning is
not a reason to disable verification. Restart and open the correct
https://LAN-IP:8099/ address.

For your own cert/key, stop DualSky and run:

    .\Start-DualSky.cmd --enable-lan C:\certs\certificate.pem C:\certs\private-key.pem

Use --allowed-host for additional explicitly trusted TLS hostnames whose
certificates are valid for those names. Only direct IPv4 private clients
and allowed Host headers are supported in this alpha; reverse proxies are
not trusted. Use --disable-lan offline to return to loopback HTTP.

## Prometheus

Generate a monitoring token in Admin / Updates. Store it privately in your
Prometheus bearer-token file; only the token's hash is saved by DualSky.
The token grants /metrics, not administrative APIs. Rotate it if exposed.
For remote access use scheme: https and configure the trusted CA/certificate
appropriately. Existing anonymous scrapes will require updating:

    scrape_configs:
      - job_name: dualsky
        scheme: https
        authorization:
          type: Bearer
          credentials_file: /path/to/private/dualsky-token
        tls_config:
          ca_file: /path/to/trusted/dualsky-certificate.pem
        static_configs:
          - targets: ['<RECEIVER_PRIVATE_IP>:8099']

## Optional Windows service

Provision only after the normal local console works. Service registration
is explicit and requires an administrator, PowerShell 7, an existing
administrator credential and a local fixed drive. For a service use an
installation directory accessible to the service account, with appropriate
administrator-controlled program permissions. Do not give ordinary users
write access to the service executable or scripts. The virtual account is
NT SERVICE\DualSky, not LocalSystem. Setup itself neither registers nor
starts the service.

From elevated PowerShell 7, after stopping the existing console:

    pwsh -File .\Install-DualSkyService.ps1 -Start
    Get-Service DualSky
    Stop-Service DualSky
    Start-Service DualSky

Pass -DataDir with the existing absolute data directory if not using the
default. The script creates data/service-config.json once from config.json
and uses the same historical data. Alpha 3 resolves the active service
config/data paths by default when the matching service is registered, so
the normal console and Configure-DualSkyLAN.ps1 no longer silently use
another configuration. Explicit configuration/data arguments override
this selection. Check the resolved paths without starting anything:

    .\Start-DualSky.cmd --print-runtime-paths

When switching from service to console, first stop the service. The
explicit command below remains valid:

    .\Start-DualSky.cmd --config data\service-config.json --data-dir data

For LAN setup/recovery, stop the service first. The helper now resolves
the matching service paths by default. A normal launch and the service must
use the same configuration and certificate. The service installer grants
the virtual account explicit read access to configured TLS files, including
protected local certificate directories created before the service existed.
For an existing Alpha 1 service that falls back to loopback, apply the
working TLS config to its service-config.json using --enable-lan and grant
NT SERVICE\DualSky read access to the specific configured cert/key files
(and traversal of their protected TLS directory), or rerun
Configure-DualSkyLAN.ps1 while the service is stopped. The latter generates
a new certificate that clients must independently verify/trust. Diagnostics
shows requested versus actual bind, HTTPS status and the active config path. The service supervisor restarts a dead
or stalled management child with a bounded restart budget and backoff.
Its internal heartbeat is not aircraft or frame traffic. The dashboard
listener retries independently of the RF manager. A data-directory OS lock
prevents accidental parallel instances. Service logs rotate locally.

Before an upgrade, stop the service and wait for the children to exit.
After updating, start it explicitly. Remove its registration without
deleting data with:

    pwsh -File .\Remove-DualSkyService.ps1

## Offline configuration/account recovery

Stop every DualSky instance. Use the correct --config and --data-dir if
you don't run with the default paths:

    .\Start-DualSky.cmd --recover-admin
    .\Start-DualSky.cmd --restore-config 20261228T000000.000000Z.json

The second command requires an actual snapshot filename from
data/config-snapshots; the example filename is not a real snapshot.
Configuration saves retain the latest 30 pre-change snapshots. Restoring
validates the selected JSON and snapshots the current configuration first.
Admin recovery revokes viewer and monitoring credentials. This is
configuration rollback, not yet a complete binary/data-schema rollback.

## Public GitHub release checks and offline update transactions

The updater reads only the official Memeverze/DualSky GitHub releases API.
It supports stable and explicitly selected prerelease channels, a periodic
six-hour check, manual check and optional verified download. It selects an
exact versioned Windows x64 asset, preferring the dedicated Update-x64.exe
payload when it has a published SHA-256 digest. A small canonical metadata
file beside the staged executable is written in data/update-staging. A
digest is transfer integrity, not publisher authentication.

**Normal manual upgrade:** download and use the Setup-x64.exe, not the
Update-x64.exe. Stop the manager first and take a separate backup.
Alpha 3 includes a transactional helper, but public prototype artifacts
are currently unsigned. Neither the dashboard nor the helper will execute
an unsigned or incorrectly signed update payload. The signed transaction
path is tested with an isolated CI-local certificate only; it does not
establish a production publisher key and does not change your trust store.

### Using an independently signed release (when available)

1. Stage the verified release in Admin / Updates. Select the exact
   Update-x64.exe.json metadata file in the configured data directory.
   Obtain the release publisher's signing certificate SHA-256 fingerprint
   independently of the download and normal Windows-trusted Authenticode
   validation. Never use a fingerprint supplied by untrusted release text.
2. Stop the console and disable any scheduled automatic startup. If you
   use the Windows service, record its startup type, stop it and temporarily
   disable startup from an elevated PowerShell. This prevents a reboot during
   maintenance from launching a half-updated application.

       Get-Service DualSky | Select-Object Name,Status,StartType
       Stop-Service DualSky
       Set-Service DualSky -StartupType Disabled

3. Ensure enough free space for the whole installation and entire data
   directory plus working space on a local fixed drive. Choose an external
   backup directory that is **not** inside the installation or data
   directory. Backups contain private receiver data, credentials, and TLS
   material; they are ACL-restricted to the invoking user, Administrators and
   SYSTEM. Keep them on a trusted encrypted disk if appropriate and never
   upload them for diagnostics.
4. From PowerShell 7, with the console/service stopped, explicitly authorize
   a transaction. Substitute your real paths and independently verified
   certificate SHA-256 fingerprint (64 hex digits); the example pin string
   below is a placeholder, not a real pin.

       pwsh -File .\Apply-DualSkyUpdate.ps1 -InstallDir 'C:\ADSB\DualSky' -DataDir 'C:\ADSB\DualSky\data' -Config 'C:\ADSB\DualSky\config.json' -BackupRoot 'D:\DualSkyUpdateBackups' -Manifest 'C:\ADSB\DualSky\data\update-staging\DualSky-<version>-Update-x64.exe.json' -SignerSha256 '<64-hex-independent-publisher-certificate-pin>' -ConfirmMaintenance

   For service mode use the actual data/service-config.json rather than
   config.json. The selected config must be inside the installation/data
   directory. Never execute the update payload directly against the live
   installation. The helper copies a separate recovery runtime and verifies
   size, digest, Windows Authenticode trust and signer certificate pin before
   extracting into its private scratch folder.

5. The helper checks the package's per-file hashes and version, refuses
   downgrades, ensures the data directory is unlocked, verifies a full
   original-install and original-data backup, and only replaces managed
   program files. Existing decoder DLLs, custom decoders, config, registry,
   history, capture and credentials remain untouched. The dedicated payload
   does not change Windows registry entries, shortcuts, services or the USB
   driver. The normal Setup installer still owns the Add/Remove Programs
   metadata and uninstall log; after a managed update it may report the
   previous Setup version or leave newly added managed files on uninstall.
6. The helper runs the new decoder in network-only mode, verifies preserved
   files, and commits the journal only on success. It does not start live
   reception. If the probe or file replacement fails, it automatically
   restores the original managed files from the verified backup. No aircraft
   activity can occur during this test. The normal manager refuses to start
   if an interrupted transaction marker remains.

### Recovery after interruption or failed acceptance

Keep the transaction folder printed by the helper. The independent tools
subfolder contains the pre-update Python and helper, so recovery does not
need the changed application to start. Stop/disable service and any
scheduled startup first; use the exact original installation/data paths.

    pwsh -File 'D:\DualSkyUpdateBackups\txn-EXAMPLE\tools\Apply-DualSkyUpdate.ps1' -Mode Rollback -InstallDir 'C:\ADSB\DualSky' -DataDir 'C:\ADSB\DualSky\data' -Transaction 'D:\DualSkyUpdateBackups\txn-EXAMPLE' -ConfirmMaintenance

Rollback verifies originals and refuses to overwrite unexpectedly modified
program files. After a committed update, it refuses a later rollback if the
data directory has changed; a complete private pre-update data backup
remains available for separate operator-directed recovery. **It never
overwrites new live aircraft history or credentials automatically.**
Do not delete the transaction marker or backup to make a failed update
start. If rollback reports interference or corruption, retain both trees
and inspect before restoring manually. After a successful transaction or
rollback, restore the service startup type you recorded (Automatic if
that was your original setting) and start manually:

    Set-Service DualSky -StartupType Automatic
    Start-Service DualSky

For console use start the application as before. Confirm both SDR identities,
Beast 30005 and elected-clock MLAT 30035, and actual feeder ingest.

The current alpha has no remote install button, unattended signer approval,
automatic service handover or production signing key. These are deliberate
gates; adding independent production code signing and testing live
post-restart acceptance are prerequisites to unattended update execution.

## Validation scope

Automated tests cover HTTP authorization, session expiry, CSRF, least
privilege, scoped monitoring, direct HTTPS, watchdog child liveness and
stop, release filtering, verification, and the existing RF/MLAT regressions.
Installer and browser checks are separate CI jobs. Actual USB hotplug,
session-zero access on this physical Windows node, and feeder continuity
must still be tested on hardware before promotion.
