# DualSky 1.4.1 — MLAT silence and timestamp hotfix

## Upgrade

Stop the running Windows DualSky. Extract the new archive to a fresh folder,
copy the original config.json and data directory to it, then run Start-DualSky.cmd.
Alternatively back up the working directory and replace only the application files,
never its config.json or data. The existing TPainter decoder binaries and all
four output ports are unchanged. Install nothing new on the Linux VM; the already
working MLAT feedback bridge and URL on port 19092 remain valid.

Keep both SDRs at full power and the election strategy in Shadow while validating.
The transport may disconnect once when DualSky restarts. Do not restart Ultrafeeder.

## Why the change

The supplied history exposed 533 timestamp-triggered router disruptions, versus
five source changes, with no SDR decoder restarts. The old guard assumed a
single backward move >1 second was a clock reset. TPainter's decoder can retain
a first message for later release. Upstream mlat-client allows delayed
timestamps and documents a 90-second sanity threshold. The supplied logs also
showed 100 of 100 entries were 150-second no-data/keepalive timeouts.

References:
- https://github.com/tpainter/dump1090_win/blob/master/net_io.c
- https://github.com/tpainter/dump1090_win/blob/master/track.c
- https://github.com/mutability/mlat-client/blob/master/modes_reader.c
- https://github.com/mutability/mlat-client/blob/master/mlat/client/receiver.py

## Changed behavior

- The selected MLAT stream alone sends dump1090's documented Beast control
  heartbeat (type 1, all-zero timestamp/signal/payload) after 30 seconds with
  no outgoing bytes. This is not an aircraft frame. It does not enter capture,
  RF message counts, merge statistics, or sample clocks. Output off/unavailable
  means no elected clock and no keepalives. No synthetic timing samples.
- Independent per-receiver clock monitors quarantine suspicious backward frames
  (>1 second) on the MLAT path only. The normal ADS-B diversity feed and raw
  individual outputs retain the original material. A single retained packet
  does not disconnect clients. Suspicious packets are withheld, never retimed.
- A coherently progressing displaced sequence (four advancing observations,
  at least one second of host span, at least half a second of tick progression,
  with bounded timing consistency) is treated as a possible genuine reset.
  Disconnect before forwarding any subsequent clock epoch. The test is a
  conservative heuristic, not proof of oscillator integrity. An unresolved
  discontinuity can delay forwarding; keepalive bytes carry no clock.
- Modular 48-bit wraparound is preserved. True selected receiver or decoder
  connection epoch changes still disconnect all MLAT clients. The original
  matching window and clock timestamps are unchanged.
- Dashboard tracks source/epoch changes, confirmed elected clock resets,
  per-RX quarantined frames, backward offset and clock reset counts separately.
  Confirmed per-RX reset events contribute to stability history. CSV appends
  MLAT source, counters, composite score, and feedback availability.
- The bridge is not modified in this update. A reachable bridge can still
  report zero networks until Ultrafeeder actually emits complete current
  statistics. That is distinct from the network-evidence learning interval.

## Offline audit without uploading raw captures

From the DualSky folder on Windows:
    py -3 audit_clock.py --hours 24

If Python is installed without the launcher, use:
    python audit_clock.py --hours 24

This reads sealed captures, leaves the service and source files alone, and
writes clock-audit.json. It shows the older guard's hypothetical detections
and the new independent per-receiver monitor's quarantines/resets. It does
not include ICAO or raw message payloads. Analysis of the old 24-hour rolling
capture is possible only while those files remain available. The audit is
not the actual election history, so its counts need not exactly match that
day's live elected output.

## Validation

Leave both receivers running at full power; check that MLAT clients remain
connected during >150 seconds of RF silence, heartbeat count rises, and the
confirmed reset rate falls. Real network synchronization still requires
aircraft/common peers; heartbeats are no evidence of synchronization. After
a period of active traffic, check MLAT network reports and sample attribution.
The new per-receiver clock monitor must still be validated on real SDR traffic;
automated tests include isolated stale and large backward frames, persistent
clock jumps, wraparound, handoffs, keepalive bytes and frame counts. Actual
clock drift compensation in diversity matching is intentionally not included.
