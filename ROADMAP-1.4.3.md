# DualSky 1.4.3 prototype — reception laboratory

Standalone Windows DualSky remains the product; keep the existing 1.4.2 installer/backups if you want a rollback. The optional ADSB.im add-on uses the official upstream project, not a fork or another DualSky edition. RX1 is the paired official V3c; RX2 is the paired V4 clone regardless of USB index. No feeder VM changes are required to upgrade DualSky.

## Implemented

- User-supplied radar icons, including Windows setup/shortcut and browser icons; sharper dark instrument-console styling.
- RF laboratory: receiver advantage by bearing, range and altitude, shared/exclusive aircraft, matched RSSI differences, accepted Mode S format counts. Historical full/full summaries (1h, 24h, 7d and 14d) and 14-day groups with receiver-specific direct range P95 (median of snapshot P95, not global P95). Counts are aircraft-observations, not unique aircraft. Regression alerts compare comparable traffic bands and at least three baseline dates; an alert is not a hardware diagnosis.
- Five-minute conditional detection estimates by Mode S format, counting deduplicated union events seen by either receiver. Evidence cannot measure transmissions missed by both antennas. Merge window affects pair matching; reconfiguration, overflow, receiver epochs and tuning invalidate the window. Offline replay evaluates merge windows on sealed capture segments without emitting live data.
- Supervised A/B/A gain experiment: explicit start, target one adjacent supported tuner step, control SDR remains at constant gain with elected MLAT clock. 2–15 minutes per arm; matched traffic bands, reject excessive baseline drift, cancel and request acknowledged restoration. Never save experiment gain. Block conflicting control actions and automatic power transitions; guarded restart if uncertain and safe. No auto-apply. Actual range improvement requires field validation.
- Predictive pre-wake before historically busy hours, user-adjustable lead time, elected-clock full-power protection by default (disable deliberately to allow both SDRs to reduce power). Existing aggressive modes are retained. At least one receiver remains available; unknown forecasts are not treated as confirmed quiet. Profile states do not measure watts.
- Optional official ADSB.im release check, tagged bootstrap kit and local feeder telemetry. Explicit source download; no automatic execution, credential copy, container deployment or VM changes. See below.
- Read-only Prometheus exposition at /metrics (legacy /api/metrics still works). Low-cardinality receiver, merge, capture, RF, MLAT, clock and feeder metrics; no aircraft IDs or connected IPs.
- Native optional 2.4 MS/s confidence telemetry, bounded shadow soft-bit hypotheses, and peer-sourced clean ICAO hints with expiring native shadow cache. Native AP opportunity counters do not alter acceptance, CRC repair or Beast output. Candidate capture is bounded and opt-in. Previous decoder is compatible without the new telemetry.
- Original clocks/timestamps on ports 30015/30025 and elected 30035; combined 30005 is ADS-B diversity only. Clock selection never interleaves two independent SDR clocks, even during failover.

## Optional ADSB.im add-on

1. Keep your existing Linux/Docker VM and aggregator settings. For a new VM, use the official [adsb-feeder-image](https://github.com/adsbim/adsb-feeder-image), following the [ADSB.im documentation](https://adsb.im/). Do not install over a working feeder. This is not a separate DualSky version.
2. Keep combined ADS-B from the Windows node (e.g. 10.0.0.45:30005) and elected MLAT from 10.0.0.45:30035. **Never use the combined multi-clock output for MLAT.** Preserve the current network identities and MLAT feedback bridge.
3. Open the feeder's tar1090 web page, confirm its base URL: e.g. http://10.0.0.43/tar1090/data/aircraft.json. Enter the base (ending in /tar1090, not /data/aircraft.json) in DualSky's ADSB.im add-on, enable and save. Some installations expose tar1090 at the root or another port. Local telemetry is read-only, literal private IPv4, no redirects, bounded HTTP responses. Missing optional receiver/stats JSON is shown as partial status.
4. If you need a new feeder: click **Check official source**, inspect the stable upstream tag and release notes; click **Download official installer kit** to download the unmodified tagged upstream install script plus instructions. The script bytes are verified against the GitHub blob hash and the ZIP includes a SHA-256 transfer checksum. Run only on a new dedicated supported Debian-based host/VM after reviewing the instructions and official requirements. For the existing VM you can ignore this kit entirely. No Windows-side bootstrap execution or unattended Linux deployment.
5. The add-on shows tar1090 receiver version, aircraft data freshness, positioned and MLAT aircraft, and overlap with DualSky. This is not provider-specific proof of feed acceptance or valid positions. Use the provider dashboards and MLAT feedback for that.

## Prometheus

The endpoint is read-only on the existing dashboard listener (default 127.0.0.1:8099). A locally running scraper can use that default; for a remote scraper, set the dashboard bind to the intended private LAN address through configuration, and restrict the port in the host firewall to the scraper/trusted LAN. The dashboard is not designed for Internet exposure. Example, for a remotely scraping Prometheus:

```yaml
scrape_configs:
  - job_name: dualsky
    metrics_path: /metrics
    scrape_interval: 15s
    static_configs:
      - targets: ['10.0.0.45:8099']
```

Counter resets are expected across process restarts; rolling dump1090 counters are gauges, so use actual cumulative counters for rate()/increase(). Unknown/stale observations are omitted where appropriate; no fabricated watt/thermal measurements. See also /api/rf-lab and the RF Lab UI.

## Remaining research and acceptance gates

| Workstream | Next step |
|---|---|
| True aircraft DSP offload | Existing ownership/handoffs are shadow analytics. RF is wideband: it cannot stop receiving individual aircraft. Test software workload routing without dropping unique frames. |
| Active shared ICAO cache / partial recovery | Compare false positives against labelled paired IQ ground truth before any active use. Shadow AP and soft-bit hypotheses are never forwarded. |
| IQ capture and replay | Add bounded real raw IQ capture with disk budget and provenance; currently offline Beast capture replay and sampled native candidate/soft-bit diagnostics, not full IQ. |
| Automatic gain optimizer | Repeated supervised trials, different traffic bands, antenna configurations and checked rollback; only later consider auto-apply. |
| Antenna experiments | Label position and antenna, swap with gain/clock configuration fixed, evaluate repeated matched windows. |
| MLAT | Long uninterrupted physical clock stability checks, corroboration with network feedback, rollback/failover tests on two actual SDRs. |
| Runtime PPM or sample rate | Changing oscillator/sample timing requires explicit epoch and re-election; no seamless mid-session clock changes. |
| Predictive power | Learn measured wake delays, false quiet forecasts, traffic surprise, external watts and temperature. Do not assume lower DSP load means less USB electrical power. |
| Multi-node and GPS | Read-only node federation first; true disciplined timing requires compatible hardware and a shared reference. |
| Reports | Verify regression thresholds with 14 days of real data; extend persistent alert history and periodic export. |
| Release | Windows installer smoke tests, 24-hour capture, physical USB pairing and MLAT stability. Keep stable versions separate. |

All candidate experiments are observations/hypotheses: no synthesized feed frames, invented aircraft positions, or inferred RF times-of-arrival are produced. Genuine reception improvement remains a physical experiment.
