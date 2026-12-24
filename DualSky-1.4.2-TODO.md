# DualSky 1.4.2 Prototype — engineering backlog
Updated 2026-12-24. Status: prototype implementation started. This is the original detailed research backlog; see COOPERATIVE.md for implemented vs unvalidated items. Baseline: DualSky 1.4.1 Prototype on Windows; keep separate from ReceptionLab.

## P0 — reliability before a new 24-hour benchmark
- [ ] Recover the capture writer after transient path/I/O failures, with bounded retry, queue accounting, explicit gap markers and validated segment sealing. Fix the error state so it cannot silently stop capturing while live decoding remains healthy. Preserve existing partial/sealed files; never overwrite valid records.
- [ ] Support configurable local data/capture/history paths independently of the executable and recommend local SSD for live storage (NAS for backups). Retry SQLite opens safely, ensure connection closure and distinguish stale from healthy telemetry.
- [ ] Verify capture retention/space limits and diagnostic exports on Windows, including temporary SMB unavailability and process restart. Keep 24h exact decoder-exposed accepted-frame records, 14-day forecast/historical analysis and existing configurable history retention.
- [ ] Continue investigating MLAT feedback: 21 connected clients did not prove network synchronization; 19 eligible bridge connections but no reports in the Dec 24 snapshot. Preserve separate single-clock port 30035 and clock quarantine/keepalive behavior.

## P1 — cooperative reception engine (stock decoder compatible)
- [ ] Shadow-mode per-aircraft primary/secondary ownership, based on fresh message rate, matched signal/SNR, position continuity, format mix, range/bearing/altitude, exclusive receptions and data gaps; use quality hysteresis and minimum dwell. Aircraft ownership is metadata, not an RF channel assignment.
- [ ] Preserve every legitimate unique frame in combined Beast 30005 regardless of ownership; deduplicate only matched copies. Keep individual 30015/30025 independent. Never switch SDR clocks per message/aircraft on MLAT 30035.
- [ ] Record proposed and actual handoffs, decision reasons, confidence, exclusive/unique-frame recovery, history, and per-aircraft/bearing/altitude diagnostics. Do not invent per-aircraft CRC statistics when unavailable.
- [ ] Adaptive gain diversity: baseline both at 49.6 dB, compare valid tuner-specific gain steps on non-elected RX only, measure combined unique clean frames, robust P95 coverage, noise, clean fraction, tracked aircraft, samples dropped, MLAT continuity and CPU. Use comparable traffic windows, randomized or interleaved baseline trials, cool-down, rollback, no learning during degraded data or switching. Do not assume lower gain is superior.
- [ ] Evaluate full/eco/standby strategies and aggressive power management alongside forecast without sacrificing elected clock or exclusive aircraft; label lost reception rather than hiding it. Keep automatic power changes opt-in.
- [ ] Compare hardware/antenna placement by controlled antenna swap; avoid treating dBFS as calibrated RF power.

## P1 — TPainter decoder engineering investigation
Upstream is the GPLv3-or-later Windows fork of dump1090-mutability:
https://github.com/tpainter/dump1090_win
Exact source tag inspected: https://github.com/tpainter/dump1090_win/tree/v1.15-dev

Local binary inspection: uploaded July 31 2015 dump1090.exe is PE32 x86 and imports rtlsdr.dll (including tuning calls). The bundled rtlsdr.dll is also PE32; the supplied archive dates it to 2024, separate from the 2015 decoder. Preserve this known-working V4-compatible DLL and matched dependencies. Source tag and archive are consistent with the existing compatibility investigation, but the binary has not been reproducibly matched against a build of that tag.

### Candidate diagnostics side channel
- [ ] Fork/checkout exact tag; first reproduce baseline using Win32 build and existing compatible runtime library set. Keep the original executable as fallback.
- [ ] In demod_2400.c, export candidate metadata BEFORE scoring/discard and at failed decode. At lines 287 and 397–418, bestscore begins at -2 and only improving scores are kept; an invalid -2 candidate can be lost entirely. Capture the actual bytes/valid bits per evaluated trial, not uninitialized bestmsg or guessed missing bytes. At lines 423–441 compute/retain receiver sample timestamp and decode rejection outcome. Handle unknown DF and incomplete bit length explicitly.
- [ ] In demod_2000.c, add analogous observation of early demodulation rejection and final decoder outcome (~lines 759–891). Avoid duplicates from retries; tag phase/trial ID.
- [ ] Record receiver ID, stream/clock epoch, original 12 MHz sample timestamp, approximate decoder system timestamp, host capture timestamp, DF hypothesis, exact valid bit count, raw bytes, CRC syndrome where meaningful, rejection code/stage, score, phase, signal/noise estimates and optional signed soft-bit confidence. Clearly flag unavailable/uncertain fields and corrected versus original bytes. Assess confidence extraction at the sample slicers, not by imagining missing bits.
- [ ] Keep accepted-frame behavior unchanged by diagnostic feature. Use a separate versioned, loopback-only binary side stream with bounded asynchronous queue, rejection categories, rate cap/sampling, storage quota and explicit lost-record counters. No candidate stream injection into Beast or external MLAT.
- [ ] Default to summaries and selected high-value candidates (e.g. unknown ICAO and near-valid), with opt-in rolling full candidate capture if measured capacity permits. Prior telemetry showed roughly 1.9M bad counts across two one-minute windows; a hypothetical 32k records/s at 64 bytes is ~175 GB/day uncompressed. Counters are not necessarily unique candidate events and this is an illustrative capacity estimate. Retain 24h accepted capture independently.
- [ ] Shadow-only matching/analysis and recovery experiments. Correlate by independent source epochs and local timing windows, not raw timestamp equality between dongles; use confidence, complete payload/CRC and ambiguity checks. Do not promote a speculative reconstruction into the live feeder. Independent-clock matched candidates and soft-bit diversity need validation; true coherent IQ combining is a separate research project.

Source anchors:
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/demod_2400.c#L287-L444
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/demod_2000.c#L759-L906
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.h#L373-L387

### Shared verified ICAO cache
- [ ] mode_s.c scoreModesMessage (331–423) and decodeModesMessage (441–569) consult icaoFilterTest for address-parity messages. DF0/4/5/16/24 and DF20/21 exact-match checks can benefit from externally corroborated recently verified ICAO addresses. DF11 has special interrogator parity rules.
- [ ] Share ONLY fresh independently validated real ICAO addresses, conservatively derived from clean locally received messages, with source, observation age, bounds, expiry, provenance and replay prevention. Do not seed from registry, MLAT results, guessed syndrome or rejected packets alone. Distinguish non-ICAO DF18 addresses and avoid echoing imported cache entries as evidence.
- [ ] Extend icao_filter.c with explicit trusted peer entries and TTL; apply on decoder processing thread, not over unsynchronized shared memory. Existing cache is double-table rotation; bound entries and cap refresh. Compare shadow false-accept rates and recovered counts against stock decoder; no change to public feeds until validated. Keep MLAT on directly received valid single-clock records.
- [ ] Do not enable fuzzy Data Parity matching merely to increase numbers: upstream disables it because errors can look like valid overlay control.
Source: https://github.com/tpainter/dump1090_win/blob/v1.15-dev/mode_s.c#L331-L569
Clean address seeding: https://github.com/tpainter/dump1090_win/blob/v1.15-dev/mode_s.c#L663-L675
Cache code: https://github.com/tpainter/dump1090_win/blob/v1.15-dev/icao_filter.c#L80-L179

### Live runtime controls (no process restart where verified safe)
- [ ] Add versioned local control endpoint or Windows named pipe with strict schema, bounded messages, local-only restricted access, validated range, request ID, acknowledgments, actual setting readback, timeout/error and persisted configuration revision. Advertise capabilities so existing binaries fall back to staged restarts.
- [ ] First implement gain using supported tuner gain list and rtlsdr_set_tuner_gain / rtlsdr_get_tuner_gain on the owning decoder's device, with coordination with reader/reconnect lifecycle; no second SDR handle. Avoid resetting USB buffers for a routine gain change. Test async-read compatibility of shipped V4 DLL; capture settling interval, sample continuity, gain epoch, reversible fail-safe rollback. Never promise zero interruption until measured.
- [ ] Phase-enhance and max-range are main-thread decision settings; apply between demodulation buffers. CRC correction requires selecting/rebuilding checksum tables (modesChecksumInit is startup-only; manage memory ownership and atomic swap, never call repeatedly unchecked). Initially keep CRC mode fixed until tests pass.
- [ ] DC filter and measure-noise are selected by startup init_converter and involve state and converter thread; reconfigure via reader-owned safe buffer boundary, manage state and mark telemetry discontinuity. Do not simply toggle flags. Preserve measurement comparability.
- [ ] PPM/frequency/sample rate/oversampling and USB device selection: treat as clock-affecting or stream-reinitializing changes until tested. Oversampling changes sample rate, trailing buffers, conversion and timestamp scaling. Use staged restart/new epoch and MLAT resync rather than silently switching. Standby may still need to close the SDR.
- [ ] Learn exact tuner gain steps dynamically; only tune non-elected receiver initially. Compare reported tuning vs actual, record all settings epochs, keep clock audit and disconnect-on-discontinuity. Never retune both at once. Protect 30005 and 30035 availability and stable receiver identity RX1=V3c, RX2=V4 clone.
Source anchors:
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L327-L390
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L189-L292
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L415-L500
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L615-L638
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/crc.c#L356-L400
- https://github.com/tpainter/dump1090_win/blob/v1.15-dev/rtlsdr/rtl-sdr.h#L197-L251

## Build, distribution and acceptance
- [ ] Keep a dedicated modified GPLv3-or-later decoder fork (proposed name: DualSky1090). Upstream Visual Studio 2010 solution is Win32. Retarget or reproduce original toolchain; test dynamic rtlsdr.dll ABI, preserve libusb/pthread/winposixclock compatibility, bundle applicable licenses and corresponding modified source/build instructions when distributing. Do not replace the working driver package without testing.
- [ ] Offline deterministic IQ replay tests from provided/upstream test fixtures, plus generated corruption cases with known ground truth. Verify pre/post change valid data exactly with instrumentation off; tests for incomplete bits, rejected frames, strict cache provenance, ambiguous pairing and throughput.
- [ ] Simulate control concurrency, unplug/reconnect, USB loss, capture disk/network error and restart/clock epochs. Stress diagnostic rate limiting; no sample loss or output starvation due to diagnostics.
- [ ] On real Windows hardware, run A/B with same settings and antennas, confirm both SDR identities/pairing and gain changes while sampling, no suspicious clock continuity loss or new sample drops, no degraded 30005/30035, and compare 24h capture/MLAT network evidence. Preserve stock fallback and default all decoding enhancements to shadow/opt-in.
- [ ] Release only when tests and measured safety gates are met. No performance improvement or live tuning support has been demonstrated yet; this is research and a backlog, not new executable code.
