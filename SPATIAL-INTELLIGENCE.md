# DualSky 1.4.4 Alpha 5 — Spatial Intelligence & Reliability

## Upgrade and validate

Stop DualSky (including the Windows service if used), back up configuration
and data, then run the Windows Setup installer against the existing install.
Unchanged: decoder binaries, SDR pairing, output 30005 and single-clock MLAT
30035. Network data and candidate hypotheses remain outside both feeds.

### Administration

Under Configuration > Administration, an administrator can enable passwordless
guest viewing, using the current admin password to confirm. The sign-in screen
then offers **View dashboard** without a password. The old password-based
viewer remains supported. Both have only Overview and History, with a strict
server-side list of aggregate fields: rounded frame/aircraft counts, range
and signal summaries, no aircraft identity, receiver serials, coordinates,
directional plots, topology, output addresses, logs, credentials, configuration
or Prometheus endpoint. Use a separately scoped token for Prometheus.

The viewer is coarse, not anonymous in a statistical sense: traffic patterns
and approximate range are still visible. Guest access starts disabled; enable
only on networks where that exposure is intended. Keep a strong unique admin
password even though the supported minimum is four characters.

The admin can restrict trusted private IPv4 CIDRs (loopback remains allowed),
inspect session roles and ages, and revoke other or specific sessions with
password confirmation. The remote dashboard still requires direct HTTPS.
This is not a public reverse-proxy authentication configuration.

## Spatial Intelligence

Configure the station location and pair the physical SDRs. Every 30 seconds,
eligible local decoder aircraft snapshots are sampled if their identity is
verified, telemetry age <= 10 s and the ICAO has at least two decoded messages
and was seen within the position-age limit. A bin counts one observation per
locally heard ICAO per sample, not individual messages, unique flights or
all RF transmissions.

- Heatmaps use 16 compass sectors and 10 nautical-mile rings up to 500 nm.
  RX1/RX2 use a shared scale. Select a cell for counts and signal statistics.
- The newest fresh direct position anchors both receivers when available.
  A direct counter also requires that receiver's own recent position in the
  same cell. Otherwise a fresh correlated feeder or network position may
  anchor only an already locally observed aircraft.
- Choose source, altitude band, time period and **both full-power receivers**
  or other profiles. Altitude filters for local samples use locally decoded
  altitude (unknown when unavailable). Full power is not proof of equal gain,
  antennas or tuning, and one receiver may have had more opportunities.
- Signal averages use decoder-reported per-aircraft RSSI; signal minus noise
  is relative to decoder rolling noise, not calibrated packet SNR.
- Feeder positions are a reference layer, not independent ground truth:
  your own data can contribute to tar1090 and network maps. Do not divide by
  feeder counts to claim absolute detection efficiency or missed messages.
- The top totals describe the selected time/profile window, while cells
  honor altitude and source filters. Reports align the oldest partial hour
  to a UTC hour boundary. Availability and sample count indicate gaps.
- External positions, partial-decoder candidates and imported reference
  snapshots never become locally decoded positions or alter Beast/MLAT.

The SQLite file spatial.sqlite3 stores aggregated hourly cells and sample
counts only; no raw coordinates, callsigns or ICAO addresses. A private
station/receiver configuration fingerprint separates changes to pairing or
site coordinates. Default retention: 14 days (adjustable 1–30); oldest
partial UTC hour may be retained. Default logical main database allocation
limit 256 MiB (32–1024 adjustable), plus temporary WAL overhead. SQLite
reuses freed pages; shortening retention or reducing cap does not immediately
shrink an existing file. Full/failed writes are counted and do not block
receiver streams; queue is bounded. Keep adequate free disk space.

### Import locally available structured tar1090/readsb history

The live feeder layer uses the already configured position feedback URL.
The admin-only heatmap link opens the configured feeder's tar1090 interface.
For offline historical imports, export the local feeder's available readsb
`history_N.json` or `history_N.json.gz` snapshots with numeric Unix `now`
and an `aircraft` array containing positions and `seen_pos`. Availability
and naming depend on the readsb deployment; no remote export is assumed.

Stop the DualSky manager/service first and point to its actual config and
data directory. From the installation directory in PowerShell:

```powershell
.\python\python.exe .\spatial_import.py --config "C:\path\to\config.json" --data-dir "C:\path\to\data" "C:\path\to\history-export"
```

The import accepts up to 5000 snapshots per invocation, up to 8 MiB
uncompressed each. Imported slots within retention are idempotent. It only
creates the separate reference-history layer; there is no retrospective RF
attribution. Native binary tar1090 heatmaps/traces are not parsed. Restart
DualSky and choose Imported reference history in Spatial Intelligence.

## Flight Recorder

A 5-second aggregate telemetry sampling ring keeps up to two minutes before
a significant incident and records up to two minutes afterwards. Triggers
include decoder restart/failure, MLAT source/clock changes, capture failures,
merge overflow and feeder output backpressure. A manual snapshot is available
from the Flight Recorder tab. Normal initial startup may have incomplete
prehistory; shutdown finalizes interrupted incidents. Cooldowns and a bounded
queue prevent write storms. The recorder retains up to 32 incident JSON files,
8 MiB total, or 14 days, whichever limit is reached first.

Download an incident JSON from the admin tab to share for troubleshooting;
it contains only aggregate operational telemetry and times, not aircraft,
coordinates, receiver IDs, IPs, passwords, network URLs or raw messages.
Review any diagnostic file before sharing. Disable new incident collection in
the tab if undesired; existing incidents still age out.

## Candidate research and Prometheus

The optional Alpha 4 network-backed AP/one-bit shadow research now compares
private proposed payload bytes to an *uncorrected, accepted* peer AP sample
inside a bounded 120 ms host-arrival window. This can corroborate a payload,
including before the proposal arrived; it does not prove a common RF
transmission or measure RF arrival time. Repeats within the window are
deduplicated. Expired unmatched proposals are inconclusive, not false positives;
overflow and receiver discontinuity are separate outcomes. Hypothesis
bytes are transient and are never placed into the native validation cache,
combined Beast or elected MLAT stream. No acceptance-policy change.

Prometheus exposes aggregate sample/incident/evidence counters with stable
receiver labels and no geographic labels. The existing admin/token
authentication still applies. Geographic optimization, automatic trials,
calibrated independent denominators, and native tar1090 binary heatmap
ingestion remain future work.
