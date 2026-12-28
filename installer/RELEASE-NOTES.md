# DualSky 1.4.4 Alpha 5 — Spatial Intelligence & Reliability

Download and run **DualSky-1.4.4-Alpha.5-Setup-x64.exe**. This per-user
installer includes the app, embedded 64-bit CPython, new Win32 DualSky1090
decoder and V4-capable RTL-SDR user-space runtime. No Python setup or manual
configuration-file editing is needed for a fresh installation.

**Upgrade:** stop DualSky, back up the existing folder and data, and select
that existing directory in Setup. The installer preserves config.json,
aircraft registry, existing decoder DLLs and the data folder. Switching the
stock decoder path to the prototype is optional and creates a config backup.
A new install location starts fresh; it never deletes the old installation.
An external DUALSKY_DATA_DIR remains in effect when set.

The Windows USB driver must already be installed (WinUSB via Zadig). This
installer does not change USB, services, firewall, MLAT or feeder settings.
After a fresh install, pair the physical SDRs and enter station coordinates.
Port 30005 is combined ADS-B; 30035 is elected single-clock MLAT.

Unsigned prerelease. Windows may display a publisher/SmartScreen warning.
A SHA-256 checksum is attached. Native software is tested without SDR hardware;
live RF and clock behavior still need validation.

## New in Alpha 5

- Optional passwordless guest viewer, disabled until explicitly enabled by the
  administrator; both guest and password login viewers receive the same coarse,
  allowlisted Overview and History data. No aircraft IDs, coordinates, receiver
  identifiers, geographic maps, topology, logs, configuration or metrics.
- Private-network CIDR restrictions and administrator session revocation; the
  existing direct HTTPS requirement for remote administration remains.
- Spatial Intelligence: independent RX1/RX2 observation heatmaps, overlap, direct
  evidence and correlated position provenance, altitude/range/source/full-power
  filters, and an isolated feeder reference layer. Hourly aggregates from
  30-second samples, 14-day default retention; no absolute detection-rate claim.
- Offline import of local structured readsb history JSON/GZip as a separate
  reference layer, plus access to the configured feeder's tar1090 heatmap.
- Aggregate Flight Recorder with restart, clock, link, capture and backpressure
  incidents; two-minute pre/post windows, manual trigger and JSON export.
- Independent peer-payload corroboration of network AP/weak-bit hypotheses;
  unmatched hypotheses are inconclusive. Still shadow only; no new repaired
  or network-derived frames enter Beast or MLAT. No decoder binary change.
- Low-cardinality Prometheus spatial, incident and shadow evidence metrics.

See SPATIAL-INTELLIGENCE.md for configuration and interpretation. Spatial and
incident recording start automatically when eligible. Existing short-term raw
capture and operational history are unchanged. Native tar1090 binary heatmap
import, absolute detection efficiency and automatic geographic gain tuning are
not implemented.

## New in Alpha 4 — network position correlation

- Opt-in adsb.fi, adsb.lol and Airplanes.live lookups in Capture & forecast.
- Local/peer/feeder positions are preferred; fixed HTTPS origins receive only
  recently observed, decoder-accepted ICAO addresses lacking a fresh position.
- Per-provider persistent request budgets, pacing, cooldowns, and current
  RX1/RX2 correlated range statistics, separate from RF measurements.
- Optional network-backed AP and one-bit soft-bit candidate plausibility research (shadow only).
- Aggregate network correlation columns in history CSV. No provider data is
  synthesised into Beast/MLAT, used for clock election, or used to inflate RF range.
- Admin-only network diagnostics; network-derived aircraft fields and station
  coordinates are withheld from authenticated viewers.
- Four-character minimum password, retaining existing authentication. Strong
  unique administrator passwords are recommended.

See NETWORK-ENRICHMENT.md for setup, quotas and provider terms. All network
lookups are disabled by default. No paid subscriptions are created.

## New in Alpha 3 — service LAN correction
- A matching service registration now selects the canonical service configuration and data directory for normal launch and LAN setup, unless explicitly overridden.
- Provisioning grants the virtual account narrowly scoped TLS certificate/key read access even when the protected certificate directory was made before the service existed.
- Admin Diagnostics displays requested and effective dashboard bind, transport, configuration and fallback reason.
- Offline Windows SCM smoke verifies protected TLS loading and wildcard socket bind in the actual service account without opening the SDRs.

## New transactional updates (Alpha 2 groundwork)
- Separately packaged managed update payload, selected and staged using the canonical GitHub release asset SHA-256.
- Local explicitly authorized helper verifies Windows Authenticode and an independently trusted signer certificate SHA-256 fingerprint. No unsigned payload is executed. The public prototypes remain unsigned.
- Verified private backup of the original program and data, interrupted transaction marker, per-file integrity, preflight disk checks, network-only decoder probe and automatic managed-file rollback on failure.
- Independent recovery runtime and local rollback command; never replaces new live data, existing decoder DLLs or user configuration. No registry/service/shortcut modifications during managed update.
- Actual publisher signing, unattended service handover and physical SDR/feeder acceptance remain gated. Use Setup-x64.exe for a normal manual upgrade; Update-x64.exe is an extract-only payload for the signed offline helper.

## Retained from Alpha 1 (Phase 1)
- First-run local administrator setup; authenticated WebUI and API, optional restricted viewer, password recovery, per-session CSRF protection, bounded authentication attempts, explicit session expiry.
- Direct HTTPS LAN dashboard with certificate validation/configuration helper; remote HTTP and untrusted origins fail closed. The existing Beast listeners are unchanged.
- Scoped revocable Prometheus bearer token. Existing unauthenticated scrapers need updating.
- Optional restricted Windows service and process watchdog, graceful shutdown, bounded recovery, single data-directory owner, dashboard listener retry independent of RF.
- Up to 30 pre-change configuration snapshots and offline validated recovery.
- Official GitHub release checking with stable/prerelease selection and optional SHA-256-verified installer staging. **No unsigned unattended install.**
- See PHASE-1.md for migration, service provisioning, TLS/certificate trust, and limitations. Service use on real USB hardware and live feeding still need validation.

## UI refresh in 1.4.3.1
- Oxanium headings (500–700), Chakra Petch navigation and interface (400–600), IBM Plex Mono numeric telemetry (400–500).
- Original locally bundled fonts with SIL OFL licenses and source blob checks; no Google Fonts requests at runtime.
- Sharper dark-blue console, restrained grid texture, improved typography, table and input hierarchy, receiver accent colors.
- Cyan RX1, amber RX2, lavender merged/research; green health or positive evidence, amber warning, red actual data/fault loss. Rejected-candidate sampling and negative RF dBFS values are not treated as faults.
- No decoder binaries, RF algorithms, protocols, data schemas, station settings or feeder configuration changed in this UI patch.

## Retained from 1.4.3
- Angular UI and custom radar icons; per-direction/range/altitude RF laboratory.
- 14-day matched traffic baseline, coverage history and regression observations.
- Supervised non-elected adjacent-step gain trials with baseline restore.
- Five-minute conditional Mode S detection, offline framed capture merge replay.
- Optional ADSB.im add-on: read-only feeder status, official stable release check and tagged install kit; no changes to an existing feeder.
- Prometheus `/metrics`, elected-clock power protection and forecast prewake.
- Native optional soft-bit and shared ICAO shadow telemetry, never injection or acceptance changes.
- Previous 1.4.2 remains available; experimental features must be tested on the real hardware.

Source/build information:
- DualSky source: this release's source archive.
- Decoder pinned source: https://github.com/Memeverze/dump1090_DualSky/tree/954d0b61c094ed7caa670ae8323c142739181be2
- Decoder corresponding build source snapshot attached; GPL terms included. Native executable is the exact successful decoder CI artifact, run 51605447815, with its SHA-256 pinned in the installer build.
- RTL-SDR Blog V1.3.6 driver: https://github.com/rtlsdrblog/rtl-sdr-blog/releases/tag/v1.3.6
- RTL-SDR source archive attached; upstream Windows dependencies and notices
  included in the package.
- CPython: https://www.python.org/ (embedded runtime, license included).
