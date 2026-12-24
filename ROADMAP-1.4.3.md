# DualSky 1.4.3 development — reception laboratory

Development branch, not an installable release. Keep the working 1.4.2 installer until the new native Windows build and live SDR/MLAT checks pass. RX1 remains the physical official V3c; RX2 the paired V4 clone, regardless of USB index. No feeder configuration changes are made by this branch.

## First development increment

- New user-supplied radar icons (16/24/32/64/128/256/512), browser/favicon and Windows installer/shortcut branding. Sharper dark instrument-console styling.
- RF laboratory: current reception advantage by bearing, range and altitude, shared versus exclusive aircraft and median paired RSSI delta; session Mode S downlink-format counts from accepted Beast frames.
- Historic reports from healthy simultaneous full-power observations (1h, 24h, 7d and 14d). Traffic-band-matched regression checks compare the latest 30 minutes with historical observations from at least three dates. No claim that an alert proves a damaged SDR or antenna.
- Manual guarded adjacent-step A/B/A gain experiment proposal based on tuner-supported gains. Existing authenticated session tuning and non-elected receiver guards remain in charge; no new automatic tuning.
- Clock observation and upcoming busy-hour advisory, no modified clock/election or power control logic. Profile level is not a watt measurement.
- Optional ADSB.im / readsb telemetry: local receiver version, live counts, positioned aircraft, MLAT-position subset and time freshness; overlap with DualSky's direct observation. No public network access, credentials or VM modifications.
- Read-only JSON RF/feeder endpoints and Prometheus exposition at /api/metrics (also usable by Home Assistant through compatible integrations).
- Opt-in 2.4 MS/s native confidence telemetry from sampled rejected candidates, with hard-sign consistency validation, bounded soft-bit shadow voting and capture. No generated message is fed to any output. The previous decoder remains compatible when used without confidence telemetry. Requires the companion native development branch; setting defaults off.
- Synthetic replay tests cover actual 2.4 MS/s slicer phase and confidence sign, not real RF performance.

## ADSB.im companion

1. Keep ADSB.im on the existing Linux VM. The upstream [adsb-feeder-image](https://github.com/adsbim/adsb-feeder-image) is a Linux/Docker feeder image; running it inside this Windows manager would duplicate feeder/supervision responsibilities. See [ADSB.im docs](https://adsb.im/) and [Ultrafeeder](https://github.com/sdr-enthusiasts/docker-adsb-ultrafeeder).
2. Keep your working raw ADS-B input (Windows node 10.0.0.45:30005 combined) and elected single-clock MLAT input (10.0.0.45:30035). **Never use combined multi-clock Beast for MLAT.** Leave your current aggregator identities and the existing MLAT feedback bridge alone.
3. Open the feeder VM's tar1090 page in a LAN browser. Try its base URL followed by /data/aircraft.json. For example http://10.0.0.43/tar1090/data/aircraft.json. Some installs expose tar1090 at the root or another port; enter that base instead.
4. In DualSky > ADSB.im companion, enter that base URL, enable and save; the first poll is asynchronous. /data/receiver.json and /data/stats.json are optional supplemental endpoints. A partially reachable receiver displays partial status; stale samples never count as current overlap.
5. The companion cannot infer whether each aggregator is accepting the feed, whether each MLAT network has peers, or whether its location solution is valid. Consult provider dashboards and the existing MLAT feedback tab. No outbound commands, credentials or tokens are copied. LAN-only HTTP literal private IPv4, no redirects, no arbitrary paths/query parameters, bounded responses, off by default.
6. /api/metrics reports receiver rates, frames, aircraft, signal, noise and ranges; no aircraft IDs or credentials. Keep dashboard/API exposure restricted to your LAN. No Home Assistant configuration is changed.

## Research queue and acceptance gates

| Workstream | First increment / current status | Next step and gate |
|---|---|---|
| Aircraft handoffs and offloading | Existing shadow ownership; reception advantage by group | Prove no loss of unique frames before enabling scheduling; a wideband receiver cannot selectively stop receiving an aircraft's RF. Avoid claiming increased range from a software handoff. |
| Shared ICAO cache | Existing clean-DF17-derived expiring cache; counts AP opportunities in shadow | Implement a bounded authenticated native shadow hint API, assess wrong-address acceptance against replay truth. Active shared-cache validation is not enabled. |
| Partial messages and soft-bit fusion | Opt-in signed confidence export and bounded offline-consistency vote | Capture paired IQ with calibrated signal/noise weights and clock-aware candidate matching, measure false positives against ground truth. Reject ambiguous hypotheses. |
| Adaptive gain, A/B trials, rollback | Observational gain study and manual A/B/A proposal | Add explicit supervised state machine with repeated matched controls, manual abort and acknowledged rollback; never change elected clock or auto-commit gain. |
| Coverage heatmaps / altitude & bearing / receiver advantage | Existing coverage grid; new grouped live advantage and format statistics | Persist per-sector counts, percentile range, per-aircraft matches and replay comparisons; account for altitude and traffic availability. |
| Missed-message estimates | Existing overlaps and timing; exclusive counts are lower bounds | Estimate conditional missed messages against known matched transmission sets only, never infer total aircraft transmissions from silence. |
| Reports, anomaly detection, 14-day recommendations | New summaries and traffic-matched frame-share/noise alerts | Persist alert history and export scheduled daily/weekly reports; tune thresholds using real full-power captures. |
| MLAT clock stability, watchdogs, fault detection | Existing single-clock router, quarantine and auto-reconnect; new clock counters | Profile drift and reset frequency across long uninterrupted clock epochs, corroborate with MLAT bridge, assert no mixed-clock output. |
| Predictive standby, wake-up, Eco and dynamic receiver election | Existing protected staged power policy; busy-hour advisory | Measure startup latency and forecast surprise; refine wake-before-busy and lead-time guard, preserve full-power MLAT clock; no simultaneous sleep. |
| Power, CPU, temperature and thermal throttling | No new watt/thermal measurement; profiles explicitly separated from watts | Instrument host readings and an external USB/plug power meter, optional thermal sensor; validate board capability and avoid fabricated SDR temperatures. |
| Runtime PPM and oversampling | Existing runtime gain/phase/range; no PPM or sample-rate change | Need separate clock epoch, restart/re-election and rollback tests. Native sample clock changes cannot be silently made while feeding MLAT. |
| IQ capture / replay / adaptive demod thresholds | Synthetic 2 and 2.4 MS/s IQ replay tests in decoder repo | Add bounded explicit raw IQ recorder with disk budget, metadata and offline threshold comparison. Not full live IQ capture yet. |
| Antenna experiments | Gain-planner pattern and comparable history samples | Label physical antenna positions, swap antennas while keeping identity and gain fixed, compare repeated matched windows. |
| Multi-node receiver topology and GPS timing | No cross-node RF or clock aggregation | Add authenticated read-only node discovery and per-node metrics first. GPS clock discipline requires compatible hardware/time reference. |
| Scheduler and Home Assistant | Read-only metrics endpoint | Add schedule review and HA REST/Prometheus integration instructions without allowing remote tuner changes; opt-in control only after permission and safety checks. |
| Release & packaging | Icon is wired into installer source | Version/pin new native artifact, Windows installer clean-install/upgrade tests, both physical receivers, 24h capture and MLAT stable source. Do not overwrite released 1.4.2. |

All candidate experiments are observations/hypotheses: they do not produce feed frames, aircraft positions or MLAT time-of-arrival measurements. Genuine RF performance improvement is not established until controlled experiments on actual hardware.
