# Cooperative RF prototype v1.4.2

This is a working **source prototype**, not a verified Windows hardware release.
The stock decoder and all original dual-SDR features remain usable. The
modified decoder adds local diagnostics and controls; keep stock as fallback.

## Windows installation and upgrade

1. Stop DualSky 1.4.1 cleanly. Back up its config.json and data directory.
2. Clone/download this repository to a fresh directory on local SSD, e.g.
   C:\DualSky-1.4.2. Copy your saved config.json into this directory
   (missing cooperative defaults will be added). Preserve original identities,
   station coordinates, ports, and MLAT feedback URL. Do not commit a live config.
3. In PowerShell, install your original known-working runtime directory:

       .\Install-Decoder.ps1 -SourceDirectory 'C:\path\to\old\DualSky\decoder'

   For the modified decoder, download/build the Win32 exe from
   https://github.com/Memeverze/dump1090_DualSky/tree/prototype/v1.4.2
   and run the install script with `-ModifiedExe 'C:\path\to\dump1090.exe'`.
   Set `"decoder_exe": "decoder/dump1090-dualsky.exe"` in config.json.
   **Use your current V4-compatible x86 rtlsdr.dll**, not an old static driver.
   Do not substitute uncertain upstream binaries. Stock fallback remains
   `decoder/dump1090.exe`.
4. To preserve the 24h and 14-day history, while stopped copy the old data
   folder to local SSD. Either place it at this checkout's data or set:

       $env:DUALSKY_DATA_DIR = 'C:\DualSkyData'
       python dualsky.py --no-browser

   If using an alternate data directory, set this env or use --data-dir for
   every run and export. Set it persistently for subsequent sessions if desired.
   Ensure free disk space. Do not run two DualSky managers simultaneously.
5. Double-click Start-DualSky.cmd from the fresh folder (or run python dualsky.py).
   Run Run-Tests.cmd for the local Python tests.
6. ADS-B remains TCP 30005. Elected single-clock MLAT remains TCP 30035.
   Individual inputs 30015/30025 remain unchanged. Do not reconfigure feeders.
   RX1 is your paired V3c; RX2 is the paired V4 clone. Existing pairing and USB
   identity verification remain independent of runtime capabilities.

## Cooperative RF tab

- Shadow per-aircraft preferred receiver: message-count delta, observation
  freshness, fresh position and estimated signal/noise. Requires sustained
  advantage before handoff; immediately fails over when primary disappears.
  This does not allocate RF slots, drop legitimate unique messages, or modify
  Beast output. Rates sampled from decoder aircraft JSON, not a calibrated RF
  measurement. Preferred RX displayed in aircraft comparison.
- Modified decoder capability and UDP diagnostics: actual demodulated bytes,
  valid whole bits, sample clock ticks, phase, score/rejection stage, corrected
  count for accepted candidates. Accepted raw CRC-zero DF17 messages prime
  per-receiver short-lived ICAO cache; received AP candidates can be evaluated
  against peer cache in shadow only. Recovered complete DF17 candidates require
  fresh verified ICAO, near-time pair differing in two bits, unique CRC-consistent
  hypothesis. This is not proof that candidate packets belong to a single real
  transmission; no hypothesis is promoted into the feeder.
- Candidate cap and optional journal: rejected diagnostic reports are sampled
  (default 200/s per receiver, not all RF attempts); accepted evidence capped
  separately at 500/s. UDP loss, rate-limit counters and parse errors visible.
  Optional separate gzip JSONL journal up to 24 hours / approximate configured
  MiB size cap (rotating cleanup, active segment can temporarily exceed cap).
  Raw diagnostics are off by default; summaries and recent hypotheses remain.
- Manual session tuning: after enabling experimental tuning in Cooperative RF
  and restarting the modified decoder, choose a reported tuner gain step,
  phase-enhance 0/1, or range limit. Requires other SDR currently elected and
  target healthy/full-power. Target excluded from MLAT election for 20 seconds,
  power transitions held. Requested gain must be exactly supported. Acknowledged
  actual settings are shown in the tab and capture event log; startup config
  remains the fallback. If timeout, actual hardware state may be unknown;
  inspect readback and revert/restart non-elected SDR. No automatic tuning.
- Gain study: opt-in observational ranking of stable full-power gain pairs
  among similar live traffic bands; recorded in history, not a causal
  comparison. Manually test gains on the non-elected receiver, wait for
  settling and compare repeated baseline/trial windows. Recommend keeping
  both 49.6 dB until evidence supports change. No claim of greater sensitivity.
- Capture filesystem retry: the writer keeps running through temporary path
  errors, retains partial files, retries after bounded delay, logs gap/recovery
  and counts uncertain unsealed records. Use local SSD for best reliability.
  Cannot recover lost bytes; review gaps before claiming full capture.

Export after stopping, including the data directory selection when relevant:

    python export_diagnostics.py --hours 24 --include-candidates --data-dir C:\DualSkyData

Omit --include-candidates for normal review bundles. Review files can contain
aircraft, exact station coordinates, and configuration. Share intentionally.

## Validation and intentional limitations

Python unit/integration and synthetic native decoder tests run without radio
hardware; Windows actual DLL ABI/async gain behavior and live MLAT continuity
need hardware validation. Gain, phase and range controls are opt-in. CRC table
changes, DC/noise converter reconfiguration, PPM, sample-rate/oversampling,
true soft-bit confidence export and actual peer-cache seeding are remaining
research. No RF IQ combining, no speculative messages sent to aggregators.
The existing MLAT selector and clock quarantine rules are unchanged apart from
the explicit tuning exclusion; both normal ADS-B streams keep decoding.
