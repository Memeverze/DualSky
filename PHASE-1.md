# DualSky v1.4.4 Alpha 1 — appliance foundation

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
   in the local WebUI with a strong administrator password of at least 12
   characters. Do not share the setup code or password.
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

    pwsh -File .\Configure-DualSkyLAN.ps1 -Address 10.0.0.45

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
          - targets: ['10.0.0.45:8099']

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
and uses the same historical data. Later changes made in service mode use
the service config, not the console config. To use console mode with the
service config, first stop the service, then:

    .\Start-DualSky.cmd --config data\service-config.json --data-dir data

For LAN setup/recovery on that service use the same explicit config and
data paths; stop the service first. The service supervisor restarts a dead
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

## Public GitHub release checks

The updater reads only the official Memeverze/DualSky GitHub releases API.
It supports stable and explicitly selected prerelease channels, a periodic
six-hour check, manual check and optional verified download. Downloads use
the exact Windows installer asset and its SHA-256 digest as published by
GitHub, and are staged locally. It does not execute or install downloads.
The current prototype releases are unsigned: independently trusted code
signing, automated install/service handover, package rollback and tested
post-upgrade health gating remain mandatory before unattended update
execution. No unsigned installer is auto-run.

## Validation scope

Automated tests cover HTTP authorization, session expiry, CSRF, least
privilege, scoped monitoring, direct HTTPS, watchdog child liveness and
stop, release filtering, verification, and the existing RF/MLAT regressions.
Installer and browser checks are separate CI jobs. Actual USB hotplug,
session-zero access on this physical Windows node, and feeder continuity
must still be tested on hardware before promotion.
