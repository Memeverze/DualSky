# DualSky 1.4.0-prototype — composite MLAT election

**1.4.1 update:** MLAT transport heartbeat and clock-quarantine diagnostics now
take precedence over the original clock-guard description below. See MLAT-HOTFIX.md.

## Safe upgrade

Stop the old DualSky first. Extract the new Windows package in a new folder,
copy your existing config.json and data directory, then run Start-DualSky.cmd.
All four Beast ports, dynamic SDR binding, prior capture and history, and power
management are unchanged. Missing new configuration keys are filled in
automatically. Existing MLAT mode (auto/pin/off) and tuning are retained.

This is an experimental build. Shadow is the default: **the original election
still drives port 30035**, while the composite score is displayed and recorded.
Select Capture & forecast → Adaptive MLAT source → Election strategy →
Composite and save to use the new score for elective handoffs. Legacy lets you
explicitly revert to matched-amplitude selection; manual pins remain available.
Never combine hardware clocks in one continuous MLAT input.

Leave power management off for comparison. The composite score only qualifies
when both paired receivers have fresh full-power noise and clean-decode
telemetry; Eco disables noise measurement and cannot qualify an elective
composite switch. Actual receiver failure/sustained silence still fails over.
No decoder binary is replaced by a different build.

## Local score

Every paired observation uses the existing one-to-one 45 ms identical
Mode-S-payload host-arrival matcher. For each pair with fresh decoder noise
measurements from both full-power clock epochs:

    estimated SNR delta (RX2 - RX1) =
      Beast amplitude delta (RX2 - RX1) - noise-floor delta (RX2 - RX1)

Noise is the approximate rolling decoder measurement, not noise at the exact
RF arrival. Receiver hardware and signal level scales are not independently
calibrated. This is an estimate, not a laboratory SNR measurement. Raw amplitude
comparisons stay visible and the normal combined ADS-B merge remains unchanged.

Local signed components (positive favors RX2, negative RX1):

| Component | Maximum absolute points |
|---|---:|
| Matched SNR delta and SNR win fraction | 35 |
| Eligible Mode-S arrival-rate advantage | 25 |
| Clean vs CRC-repaired fraction | 20 |
| Exclusive aircraft coverage and P95 range when sufficient positions exist | 10 |
| Clock/decoder stability, sample drops, observed full-power health and reconnect/restart events over the past hour | 10 |

The score is a relative heuristic, not a probability or confidence interval.
Components are median/rolling estimates with bounded scale and neutral missing
terms; missing mandatory noise or clean data, too few matched SNR pairs,
insufficient paired telemetry, or a changed/reduced receiver clock epoch
prevents an elective switch. Temporal samples overlap decoder minute windows,
so they are not independent statistical trials. Coverage P95 is only used when
both receivers have at least five positioned aircraft; no position is fabricated.
Local measurements reset after receiver/profile changes, and network history
resets upon relevant tuning/site/URL changes. Stale server data cannot influence
the live score.

The displayed RX scores sum to 100 (50 +/- half the signed delta). The default
margin is 8 points, minimum 60 matched SNR pairs, a 120-second evidence window,
at least 25 seconds of paired telemetry, candidate's rate at least 85% of
incumbent, 300 seconds sustained advantage and 600-second elective cooldown.
These thresholds are configurable. The selector retains the current clock if
evidence is insufficient; loss/silence failover and manual pins still work.
Shadow shows a *current eligible preference*, not a prediction that a handoff
has already passed hold/cooldown.

## Optional network feedback — existing ADSB.im VM

No feeder reconfiguration is required. Keep your existing Ultrafeeder custom
MLAT entries pointing to 10.0.0.45:30035, normal ADS-B feed to 30005, and PiAware
as already configured. Do NOT restart the old separate MLAT sidecar.

Copy the included mlat_feedback_bridge.py to your ADSBFeeder VM. For example,
from PowerShell in the extracted DualSky directory:

    scp .\mlat_feedback_bridge.py memeverze@10.0.0.43:~/mlat_feedback_bridge.py

On the Linux VM:

    sudo python3 ~/mlat_feedback_bridge.py --bind 10.0.0.43 --allow 10.0.0.45

It exposes only sanitized metrics at http://10.0.0.43:1092/mlat.json, accessible
only from the specified Windows node IPv4. The script reads Docker logs and
inspect metadata locally. It filters for explicit, unambiguous
input_connect=10.0.0.45:30035 destinations in the running ultrafeeder container.
No credentials, station coordinates, ICAO data or raw log lines are exposed.
It does not start/stop containers or perform commands on the SDR node. It uses
the container's MLAT_STATS_INTERVAL (defaults to 900s if unset), and can be
stopped with Ctrl+C. Keep this process running for the test; no service is
installed. If your addresses differ, adjust --bind, --allow and --source.
Allow TCP 1092 only from the trusted SDR node if your VM firewall blocks it.

Set Capture & forecast → optional network feedback JSON URL to
http://10.0.0.43:1092/mlat.json and save MLAT election settings.
The dashboard shows actual fresh per-network reports (peer count, outliers,
bad sync timeout, positions per minute, age). These logs are not instantaneous;
the default reporting period can be 15 minutes. The bridge auto-detects a
configured interval. Ensure both machines' clocks are accurate. If Docker
logs have a different format, no report is used rather than guessing.

## How actual feedback affects election

Only attribute a report after the same elected clock has been active through
the complete stats interval plus 90 seconds of clock/transport allowance.
No synthetic feedback or simultaneous mixed-clock MLAT streams. Reports are
matched for the same provider for both receivers, within the default three-hour
comparison age, with nonzero peers and roughly comparable message rates
(smaller/larger rate >= 0.67). Need at least two usable common providers.
Feedback is modest: up to 10 signed score points, with local components
scaled to 90 points while comparable feedback is available. Peers, outlier
percentage, bad-sync timeouts and returned positions normalized by message
rate all contribute. Provider/traffic/airspace variation means it is evidence,
not proof of RF quality. FlightAware's separate PiAware status is not read
by the prototype bridge. Zero peers or missing metrics never imply a bad SDR.

To obtain comparable samples, optionally pin RX1 for ~35 minutes, then RX2
for ~35 minutes (longer if stats interval or coverage requires), both at full
power. Manual pins intentionally interrupt MLAT synchronization. The bridge
does not automatically schedule trials or force exploratory handoffs. Return
to Auto + Shadow to evaluate, then enable Composite only when satisfied.
A typical active clock may have local-only scoring until the other receiver
has actually been elected for a sufficient interval. If the bridge is offline
or stale, local-only scoring continues; network evidence is process-local
and resets on DualSky restart. All scores and sanitized reports in regular
telemetry snapshots are recorded in existing history/capture and exports.

## Safety and limitations

No changes to Beast routing, sample timestamps, diversity deduplication,
router clock boundary disconnects, existing power controller, or USB pairing.
Switching receivers requires network resynchronization as before. This
prototype has unit/integration and offline API tests, not a real Windows USB
or live remote MLAT network validation. The score weights are initial design
choices, not a trained or calibrated model. The optional bridge is intentionally
read-only and does not need access to your ADSB.im backup or credentials.
