# DualSky v1.4.4 Alpha 1 — reception laboratory

**Windows:** use the [one-click installer in Releases](https://github.com/Memeverze/DualSky/releases) for an embedded Python runtime and the modified decoder. For an in-place upgrade, stop DualSky, back up the existing folder, then select that folder in Setup. Existing configuration, DLLs and history are preserved; no USB driver or feeder changes are made.

**New in v1.4.4 Alpha 1:** authenticated WebUI, optional direct HTTPS LAN access, administrator/viewer roles, scoped Prometheus credentials, optional Windows service/watchdog, independent dashboard recovery, validated configuration snapshots and verified GitHub release staging. See [PHASE-1.md](PHASE-1.md) for migration, service installation, certificate trust, and recovery. The existing receiver/MLAT design is preserved. Unattended installation is intentionally not enabled for unsigned releases.

**Source-only GitHub checkout.** Install your own known-working Win32 TPainter
decoder binary folder (including its V4-compatible RTL-SDR DLL) as described
in [COOPERATIVE.md](COOPERATIVE.md). Older packaged releases contained these
dependencies; this repository deliberately does not commit runtime binaries,
receiver logs, databases, station settings or captures.

The 1.4.3.1 UI refresh uses local Oxanium, Chakra Petch and IBM Plex Mono
fonts with their OFL licenses; the same blue console and receiver colors
are enhanced with restrained semantic telemetry highlights. No network
font requests, no changes to decoder logic or feeder routing.

New in 1.4.3: optional official-source ADSB.im add-on, read-only Prometheus
`/metrics`, supervised non-MLAT A/B/A tuner experiments, predictive pre-wake
with elected-clock protection, 14-day directional RF history, conditional
Mode S reception estimates, native shadow peer ICAO hints and offline Beast
merge replay. Read [ROADMAP-1.4.3.md](ROADMAP-1.4.3.md) for configuration,
limits and next research steps. Do not use the combined output for MLAT.

Replay sealed capture files offline:
```powershell
python replay_lab.py --help
```

Retained from 1.4.2: recoverable rolling capture, local data directory,
shadow aircraft handoffs, bounded candidate telemetry, shared-ICAO shadow
analysis, CRC-consistent recovery hypotheses, opt-in non-elected live tuning
and gain study. See [COOPERATIVE.md](COOPERATIVE.md) and the
[decoder fork](https://github.com/Memeverze/dump1090_DualSky).
The previous installation instructions below refer to the older packaged
release; install the binary folder first.

# DualSky 1.4.1-prototype
### Standalone Windows dual-RTL-SDR ADS-B diversity receiver manager

**1.4.1-prototype:** MLAT transport keepalives and conservative backward timestamp quarantine/confirmation, with per-SDR clock health, CSV diagnostics and an offline capture audit. See **MLAT-HOTFIX.md**.

**1.4.0-prototype:** Explainable composite MLAT election in shadow mode by default. Matched-Mode-S SNR estimates, clean fraction, rate, coverage and rolling one-hour continuity; optional read-only network feedback from the existing Ultrafeeder. See **MLAT-PROTOTYPE.md** for operation and limitations. Existing USB identity, TCP ports, power policy and single-clock routing are unchanged.

**1.3.0:** Dedicated single-clock adaptive MLAT Beast output on TCP 30035. Matched Mode-S signal comparison, frame-rate viability, sustained candidate hold, switch cooldown, immediate health failover and connection resets at clock changes. Both SDRs can now switch to Eco; standby can sleep either source after staged profile changes, and the optional aggressive preset allows live-first reduction and periodic probes. Includes a private-compose generator for the existing ADSB.im backup and an MLAT-only Ultrafeeder container, with no duplicate normal ADS-B feeds.

**1.2.0:** Continuous rolling 24-hour capture of decoder-exposed Beast frames, merge choices, event and telemetry snapshots. A 14-day hourly forecast uses healthy paired full-power history. Opt-in predictive RX2 standby or reduced-DSP profile keeps RX1 full power, wakes on traffic/primary issues and periodically probes. Host-arrival timing comparison, independent MLAT feed guidance, optional aircraft registry download and separate correlated range using the other receiver or fresh feeder position data. New Capture & forecast dashboard and offline review export.

**1.1.1:** Fixes the Windows SDR verification/restart loop reported on the actual V3c + V4 node. Both hardware roles are resolved from one idle USB inventory. Startup is serialized; decoder HTTP readiness and the observed R820T / R828D + Blog V4 console evidence can confirm these particular paired roles when the selected-descriptor row is absent. Enumeration is never intentionally performed while either owned decoder is active. Windows PnP metadata monitors topology changes without opening the radios. A topology change or a manual rescan briefly stops both decoder processes and restores requested receivers; Beast output listeners remain bound.

**1.1.0:** Stable, role-based SDR identities. RX1 is paired to the physical V3c and RX2 to the V4 clone, independent of RTL-SDR index order. The decoder selection is verified before forwarding and USB disconnect triggers fresh identity resolution. Older numeric-index configurations are migrated to unpaired identities, never assumed correct.

**1.0.2:** Source-verified compatibility fix for TPainter v1.15-dev. Removes Windows-disabled JSON file flags, removes the legacy Beast alias that remaps the raw output port, and uses the embedded JSON HTTP API. Adds a real decoder network-only probe. See COMPATIBILITY.md for exact source references.

**1.0.1:** Fixes SQLite connection handles remaining open on Windows/Python 3.14. Explicitly closes connections after every history read, write, or initialization while retaining commit/rollback semantics.

Built for your two ADS-B receivers (official RTL-SDR V3c + high-end V4 clone), using your supplied TPainter dump1090-win 2015-07-31 binary and its original companion DLLs. This is independent of ReceptionLab. The decoder is not recompiled or patched.

## Quick start

1. Extract the **entire ZIP** to a writable local-disk directory (not a mapped network share, because SQLite WAL is intended for local files) such as `C:\ADSB\DualSky`.
2. Install Python **3.10 or later** on Windows if it is not installed. Use the official Python installer from https://www.python.org/downloads/windows/ and select "Add Python to PATH" (or install the Python launcher). No pip dependencies, cloud account, API keys, or external chart libraries are required.
3. Stop your existing dump1090 processes so that the SDRs and TCP 30005 are free. Keep the Zadig/WinUSB drivers and existing RTL-SDR setup that already works with your current TPainter binary.
4. Open `Start-DualSky.cmd`. It should launch two quiet dump1090 instances, open the dashboard at **http://127.0.0.1:8099/**, and begin listening for feeder connections.
5. Open Configuration. Enter the **actual antenna latitude and longitude** in decimal degrees. Click Scan SDRs and pair RX1 with the official V3c and RX2 with the V4 clone using their USB identities. Save & apply. This is a one-time pairing, not an index assignment. For identical-looking descriptions, temporarily unplug one dongle and scan to identify the other; retain the selected identity while connecting/scanning the second. If the two dongles expose exactly the same manufacturer/product/serial or no readable serial, DualSky cannot safely distinguish them; configure distinct serials separately before pairing. DualSky never modifies SDR EEPROM.
6. Configure your feeder VM's network Beast input to the Windows receiver node's LAN IP and TCP **30005**. Make sure its own dump1090/readsb uses Beast TCP input/remote receiver mode, not a local USB SDR.
7. If Windows Firewall asks, allow only the private/trusted network profile. You may need a scoped inbound TCP rule for 30005, 30015 and 30025. Restrict access to your feeder VM or trusted LAN; never expose these unencrypted feeds to the public internet.

Stop the manager with **Ctrl+C** in its console to shut down both decoders. To start without opening a browser, run `Start-DualSky.cmd --no-browser`. You can launch that command via Task Scheduler at user logon, with "Start in" set to the extracted directory; ensure only one instance is running. Windows Job Object cleanup is attempted when running on Windows; if it cannot be assigned, the event log warns you to use Ctrl+C.

## Stable RX1/RX2 pairing

- RX1 is the official V3c and its dedicated Beast port remains 30015; RX2 is the clone and its port remains 30025. Combined feed port 30005 is unchanged.
- First run: no hardware assignment is assumed, even if upgrading from a config with numeric device indexes. USB device discovery scans the same TPainter decoder and RTL-SDR DLL used for real reception. It calls the decoder's intentionally unmatched device-selector path, which lists descriptors and exits before tuner acquisition.
- In Configuration, pair each logical receiver to an exact manufacturer/product/serial fingerprint, not its current index. A configured identity can remain paired when unplugged. Current numeric indexes are resolved against an inventory collected while both decoders are idle. That inventory is reused while either decoder owns an SDR and refreshed after USB topology changes. Indexes are displayed only as diagnostics.
- DualSky starts one decoder at a time. It checks the selected descriptor when available, or corroborates the cached idle index with the known DLL tuner evidence (Realtek / RTL2838UHIDIR: R820T; RTLSDRBlog / Blog V4: R828D plus the Blog V4 marker). The decoder must also respond to its own HTTP receiver.json endpoint before forwarding Beast. Contradictory evidence is rejected. Numeric-looking serials are never passed directly to the decoder, since TPainter interprets such strings as indexes first.
- When the Windows USB device topology changes or TPainter reports device loss, DualSky revokes verification and coordinates a fresh idle scan. Both decoders may briefly stop; previously requested receivers restart automatically with fresh indexes. The merged and individual Beast TCP listeners remain active. Scan SDRs also offers a confirmed coordinated rescan when live. A missing, ambiguous, or unreadable device waits instead of being reassigned. If Windows PnP monitoring is unavailable, use Scan SDRs after reconnecting hardware.
- Hardware roles depend on unique, stable descriptor identities and correct initial pairing. They are not cryptographic proof of manufacturer authenticity. Physically indistinguishable dongles require distinct serials or other stable differentiators. USB descriptors can be unavailable with a driver problem; the manager fails closed. A physical hardware change precisely between enumeration and device opening is inherently difficult to make atomic in this old external decoder; the idle scan, available startup evidence, PnP monitor, and reconnect guard reduce that risk. The tuner fallback is corroboration, not a unique physical identifier by itself; an exactly matching descriptor row remains stronger evidence.
- Existing SQLite history from older versions reflects the previous assigned labels; old samples cannot be retroactively authenticated. Keep the history if desired, or start a new history database for a clean identity-verified baseline.


### Upgrading from 1.1.0

Stop DualSky using Ctrl+C and close any separate decoder instances. Extract 1.1.1 to a new local-disk directory, copy your previous `config.json` and optionally the `data` directory into it (while the old application is stopped), and launch the new Start-DualSky.cmd. Existing gain, range, coordinates, paired identities and feeder ports are retained. If you unpaired the devices while troubleshooting, select RX1 = Realtek / RTL2838UHIDIR and RX2 = RTLSDRBlog / Blog V4, even if both USB serials are 00000001. No serial rewrite is needed for these distinguishable descriptors.

Diagnostics now shows the startup evidence used. The reported 1.1.0 log pattern was a successful tuner open followed by a supervisor verification timeout; this was not proof that either dongle failed to open. During ordinary reception the configuration page intentionally shows the cached idle inventory. Do not run the separate List-SDRs.cmd while live: it opens the descriptor enumeration path directly.

## Output topology

```
       Official V3c                   V4 clone
            |                            |
     TPainter dump1090 A          TPainter dump1090 B
       localhost:31005              localhost:32005
       JSON: localhost:31080        JSON: localhost:32080
            |                            |
     lossless framed input        lossless framed input
            |                            |
        TCP 30015                    TCP 30025
            \                           /
             \     DualSky merger     /
              ---- TCP 30005 ----------
                        |
                     Feeder VM
```

| Port | Bind | Role |
|---|---|---|
| 30005 | All IPv4 interfaces | Combined Beast binary, or selected single-source mode |
| 30015 | All IPv4 interfaces | Unmerged RX1 Beast stream |
| 30025 | All IPv4 interfaces | Unmerged RX2 Beast stream |
| 30035 | All IPv4 interfaces | Elected single-clock MLAT Beast stream |
| 8099 | Loopback | Local dashboard and JSON API |
| 31001–31006, 31080 | Loopback | RX1 raw, SBS, Beast, TSV and HTTP decoder ports |
| 32001–32006, 32080 | Loopback | RX2 decoder ports |

The dashboard and internal ports do not need to be opened in Windows Firewall. To allow read-only LAN dashboard access, set dashboard.host to your node's private LAN IP or 0.0.0.0 in config.json and restart DualSky; remote control is intentionally disabled.

### IMPORTANT — MLAT
RTL-SDRs have independent hardware clock domains. **Do not use the merged 30005 stream for timing-sensitive MLAT.** Its frames retain the selected source receiver's genuine timestamp, but consecutive messages can originate from different unsynchronized clocks. It is intended for standard ADS-B / Mode S ingestion. A timing-sensitive client should use 30015 or 30025 exclusively, whichever receiver it is calibrated against. Do not feed two independent MLAT sources as one station. If your feeder VM needs a single Beast port for both ADS-B and MLAT, configure the merged-output mode to RX1-only or RX2-only, or configure your VM to use separate inputs if its feeder software supports that. Check the feeder's own requirements.

## Diversity algorithm

* Each source runs independently and emits decoder-accepted Beast binary frames.
* DualSky understands types 0x31, 0x32, 0x33, the timestamp and signal byte, doubled 0x1a byte escaping, partial TCP reads and resynchronization.
* Individual outputs preserve each decoded frame's contents and timestamp; no duplicate removal occurs on those ports.
* Union output matches identical Mode S / Mode A/C payload and type across **different** receivers, using a configurable arrival-time window (45 ms by default). Same-receiver repeats are kept. Matched pairs contribute one frame, chosen by the greater Beast signal amplitude, preserving its original timestamp. Unmatched frames are also forwarded.
* The merge window introduces a short intentional delay. It is not radio-clock synchronization, and matches may be missed when transport delays differ by more than the window. Identical messages repeated very closely can be ambiguous; this implementation deliberately matches at most one frame per receiver per pending event. Set the window to 0 to retain every frame.
* "Best" here means the strongest decoder-accepted copy when payloads match, plus all unique accepted data from either receiver. RSSI values are relative to each receiver's gain and hardware; the clone and official SDR may not be calibrated equally. This is selection diversity, **not** coherent RF combining or soft-bit fusion.
* Bounded input and per-client send queues prevent a slow receiver or feeder from blocking the other streams. Slow feeder clients are disconnected rather than silently held indefinitely; queue overflow is counted and displayed.
* Single-source modes are available without restarting the merged output listener.

### Your original tuning

RF behavior retained for both initially:

```
--gain 49.6 --fix --ppm 0 --oversample --phase-enhance
--stats-range --max-range 300 --measure-noise --dcfilter
--net-beast --net-buffer 2
```

Changes made deliberately:
* Removed `--interactive`, using `--quiet` and a dashboard instead; both retain `--net`.
* Changed `--net-ro-size 500 --net-ro-interval 5` to `--net-ro-size 0 --net-ro-interval 0` to reduce batching and enable short cross-receiver matching.
* Disabled decoder network heartbeat, assigned unique internal ports, bound them to localhost, uses embedded HTTP JSON endpoints directly; passed reference latitude/longitude once configured.
* Replaced the legacy `--net-beast` selector with explicit `--net-bo-port` settings. Otherwise this specific build repurposes `--net-ro-port` and leaves raw output at its default, conflicting between simultaneous decoders.
* The V4 clone starts with the same tuning as the official V3c for a fair A/B comparison. Adjust gain and PPM per device once you have a baseline. Gain of -10 selects dump1090's automatic gain setting.
* Use `Start-DualSky.cmd --print-commands` with both devices paired to inspect commands using their current resolved USB indexes, or `List-SDRs.cmd` to inspect their descriptor identities (no tuner reception). Always stop DualSky and any other RTL-SDR programs first; descriptor enumeration may open USB handles.

The submitted binary is 32-bit Windows. A modern 64-bit Windows installation normally supports 32-bit Win32 programs; the dependencies you supplied are included. Actual RTL-SDR driver compatibility, USB identity availability, RF performance and the old executable's runtime behavior must be verified on your node.

## Dashboard

- Per receiver: process status, PID, uptime, restart count, connection count, raw Beast rate, signal/noise, approximate SNR, clean/CRC-corrected decoder counters, rejected messages, unknown ICAO, sample drops, peaks, last frame and telemetry age.
- Combined: live frame rate, deduplicated frame count, selection contribution, queue overflow, feeder IPs, individual output throughput, unique aircraft gained over best single receiver.
- Aircraft: both / exclusive receivers, searchable ICAO/callsign, altitude, speed, decoded range, per-SDR RSSI and difference, last seen, CSV export. Aircraft with no fresh position remain in the table but do not inflate range statistics.
- Range: current maximum, median, 95th percentile, session maximum and associated ICAO, 16-sector directional coverage (current or session-max), altitude filtering, relative aircraft plot and sector-by-sector receiver comparison. Fresh position required, at least two decoded messages, decoder max-range gate, no positions marked MLAT.
- History: sampled to SQLite every 30 seconds, default 30-day retention, selectable history windows and CSV export. Live overview rate plots update every 2 seconds.
- Configuration: station coordinates, labels, physical SDR pairing and live USB indexes, gain, PPM, decoder max range, tuning toggles, union/single-source mode and duplicate window; decoder changes restart only affected processes.
- Diagnostics: per-decoder logs, restart backoff, process control buttons, source reconnects, event timeline.
- Local read-only API: `/api/state`, `/api/health`, `/api/history?hours=24`, `/api/history.csv?hours=24`, `/api/aircraft.csv`, `/api/log?rx=0`. Control requires a local browser and a per-process token.

Range is great-circle antenna-to-position distance, not slant range or line-of-sight. Receiver-side decoding and range gates still apply. The maximum is an observation, not a verified physical reception limit; erroneous positions may remain despite filtering. P50/P95 are percentiles of currently visible, fresh positioned aircraft, not percentiles of accumulated flight tracks. The station's exact coordinates are intentionally unset by default. Session coverage resets on launch (or use reset). SQLite history persists. If you move the station, old history remains under its original setting; start a new history database for comparisons from a new location.

## Data & configuration

- `config.json` — all settings; edit advanced network/retention settings here with the manager stopped. The panel writes settings atomically.
- `data/rx0/`, `data/rx1/` — decoder console logs and previous rotated log.
- `data/history.sqlite3` — time series. Back up while DualSky is stopped.
- `demo-data/` — isolated demo database; no live RF content.
- `decoder/` — exactly your supplied executables and DLLs needed for decode, plus included notices/licenses.

The live data and log folders are generated automatically. No data is sent to a third-party service by DualSky. The program is plain Python standard-library code with a local static HTML/CSS/JS interface.

## Capture & forecast (1.2.0)

The live manager automatically records both verified decoder Beast streams before merging and the selected combined outputs. All records retain exact unescaped frame body, hardware timestamp bytes, signal byte, message payload, source RX, host UTC nanoseconds, host monotonic nanoseconds, and connection epoch (ingress). Output records are flagged as merged, or merged with a matched duplicate. All frames in one TCP read share a host-arrival timestamp; hardware sample clocks are not synchronized. Matching identical payloads within the configured deduplication window is an approximation of duplicate transmissions, not proof of physical time-of-arrival or MLAT.

The rolling capture is stored as five-minute compressed binary `data/capture/*.dsc.gz` segments with matching gzip JSONL telemetry/system-event files. Telemetry samples include both receiver aircraft tables, original stats, full configuration, capture health, timing summary, and comparison. This is **complete decoder-exposed frame capture under normal operation**, not raw IQ, rejected/unexposed RF pulses, or proof of gap-free data during process shutdown, unpaired hardware, standby, or input/recorder overload. Closed segments are retained for 24 hours plus at most one five-minute boundary segment. Unclean shutdown can leave incomplete .partial files; these are visible in recording health and excluded from normal review exports.

The writer is bounded and asynchronous; it must never block forwarding. Default capture size cap is unlimited, with a 1 GiB free-space reserve. If space is insufficient, the oldest segments can be evicted early, and the dashboard reports the eviction/drop counters. A large dump1090 stream can require multiple GiB per day (at 2,000 ingress and 1,500 merged frames/s, about 13 GiB/day before compression for 44-byte long-frame records). Actual compression and traffic vary. Use a local SSD with enough capacity and review storage metrics. Reserve and size cap are configurable. If the writer reports an error, investigate the disk and restart DualSky; capture is not a guarantee of data while the disk is unavailable. All retained data stays local.

### Export for review

Stop DualSky with Ctrl+C to seal the current segment. Run **Export-Diagnostics.cmd** (full 24-hour capture plus most recent 14 days of SQLite history, config and decoder logs). Exporting requires additional disk space, so you can select another disk with `--output "D:\DualSky-review.zip"`. To create a smaller bundle with one hour of captures, use `Export-Diagnostics.cmd --hours 1`; use `--hours 0` for the summary/history/log bundle only. If DualSky is live, active .partial files are explicitly omitted and reported. The export may include precise station coordinates, aircraft data, local paths and configuration; review before sharing. For offline analysis of raw capture, run `python capture_to_csv.py data/capture messages.csv` (CSV may be much larger than compressed capture).

### Prediction and automatic profiles

The hourly model examines the previous 14 days grouped by local hour. It reports historical median/P90 frame rate, P90 aircraft count, P90 RX2-exclusive aircraft count, median union aircraft, and median P95 local range. A qualifying day has at least 15 minutes of healthy full-power paired observations in that hour. Reduced-profile and unavailable samples are excluded. The model is recalculated every five minutes. Time-varying traffic is not predictable with certainty and forecast data may be biased toward hours with adequate observations. It is a historical baseline, not an aircraft schedule.

Power mode remains **disabled by default** to avoid unintended reception loss. Enter Capture & forecast and choose an operating profile. The "Load aggressive preset" button sets 180 frames/s per receiver, five combined aircraft, two quiet minutes, 15 reduced-profile minutes, two full-power probe minutes, and permits at most one exclusive contact on the sleeping source; edit these thresholds before saving. Older config thresholds are retained until changed.

- **Eco:** both requested receivers switch sequentially to reduced DSP, unless protected by an individual feed client or explicit lock. Oversampling, phase enhancement, and noise measurement are disabled; gain, PPM, CRC correction, max range and DC filter remain as set.
- **Standby:** use the elected/healthy preferred receiver in Eco mode (or full when protected), stop the other after the survivor is verified ready. Both roles retain their identity labels, so RX1 or RX2 may sleep.
- **Aggressive:** use live quiet evidence even with insufficient history, enter dual Eco after a configurable quiet interval, then put the non-elected receiver into standby after another quiet interval. If a forecast is available and predicts high traffic it still overrides reduction. Protected individual clients prevent reductions on that receiver, and a manual control action holds full profile temporarily.
- Full power is restored on traffic growth, health problems, a protection requirement, and periodic probes. Restart stages prioritize waking a sleeping SDR. Changing the only healthy running receiver is deferred until a healthy alternative exists. No automated target ever requests both SDRs in standby.
- Traffic from a sleeping receiver is necessarily absent from capture: the policy trades completeness and MLAT continuity for lower CPU/SDR activity. No actual electrical-power measurement or USB hardware power-off is performed. Eco settings may affect decoding quality. A profile restart may trigger an MLAT clock re-election and require new network synchronization.

### MLAT and positionless contacts

See **MLAT.md** for setup of the Linux feeder VM using a single-clock individual stream, optional registry and position source. Combined Beast 30005 remains unchanged and must not be used as an MLAT input. TCP **30035** is the adaptive single-clock MLAT output. RX1 30015 and RX2 30025 remain unmerged diagnostic outputs. See MLAT.md to generate and run a separate Linux MLAT-only sidecar using your original ADSB.im backup. The Windows manager itself does not register or run external MLAT clients.

The `Download-Registry.cmd` script optionally downloads the upstream tar1090-db registration/type database. No registry or remote data access is required to run DualSky. A registry alone cannot provide location. Correlation uses fresh measured position on the other SDR or the optional feeder's aircraft.json, always shown as a separate estimate and never included in measured range, coverage, or Beast outputs.

## Offline demo and testing

Launch `Start-Demo.cmd` to see the interface at **http://127.0.0.1:8100/** with synthetic aircraft and metrics. The demo does not start decoders, bind Beast ports, transmit simulated aircraft, modify production configuration or use production history. It is visibly marked and control operations are disabled.

Before starting live, stop DualSky and launch `Probe-Decoder.cmd`. It starts both actual dump1090 binaries with `--net-only`, checks all internal TCP listeners and three HTTP endpoints per receiver, prints the result, and terminates both. No SDRs, merged feed, live history, or dashboard are started during the probe.

Launch `Run-Tests.cmd` or run `python -m unittest discover -s tests -v` from the extracted folder. The tests exercise framing/escaping/resync, repeated and matched payloads, strongest-copy selection, TCP fan-out, an end-to-end two-source socket pipeline, position math, port configuration, SQLite retention, identity discovery, wrong-device blocking, and a supervisor reconnect simulation that changes the V3c index from 0 to 1. No SDRs required.

**Validation scope:** 55 Python unit/integration tests, JavaScript syntax and offline local API smoke test were run in the build environment. The physical RTL-SDRs and Windows binary could not be run there. A browser executable was unavailable for final screenshot rendering, so dashboard visual appearance still needs a first-run check.

## Troubleshooting

- **Decoder retrying:** check Diagnostics > Decoder console log. Verify no old dump1090 is using the SDR, both SDRs have the correct USB driver, and each physical USB identity is correctly paired. Try a different USB port to avoid power/bandwidth issues. Both dongles should be present before launch.
- **Address in use:** stop old decoders/manager, or adjust the ports in config.json. The public combined Beast port should be 30005 only if free.
- **No range:** set actual station coordinates; check for fresh lat/lon positions.
- **No aircraft but connected:** check antenna/feed and Try lower/higher gain; use decoder signal/noise and actual aircraft count, not just maximum range.
- **No telemetry but Beast frames flow:** inspect receiver logs and check localhost:31080/data/aircraft.json or localhost:32080/data/aircraft.json. The TPainter Windows build does not write JSON files; no on-disk JSON fallback is used. Also check each receiver.json and stats.json at the same port.
- **Feeder won't connect:** use the Windows node LAN IP, not the VM's localhost or the decoder's internal ports. Check firewall and VM networking. On Windows, Test-NetConnection <Windows-node-IP> -Port 30005 from another Windows LAN client verifies TCP reachability, but not valid message decoding.
- **MLAT warnings:** connect its input to TCP 30015 or 30025, rather than merged 30005.
- **Performance:** increase poll_seconds / sample_seconds if the node is CPU constrained. The oversampler and DC filter are CPU-intensive; both decoders share USB and host resources. Use independent comparison to decide whether the second antenna adds useful coverage.

### 1.4.3 development branch

See [the development roadmap](ROADMAP-1.4.3.md) for the new RF laboratory, icon refresh, optional ADSB.im companion, read-only metrics and experimental rejected-bit telemetry. This branch is not a new Windows release. The installed 1.4.2 native decoder and installer remain the tested production baseline.
