# TPainter dump1090-win v1.15-dev compatibility findings

The user's decoder startup log identifies dump1090-win v1.15-dev and rejects `--write-json` although it appears in the help. The exact release-tag source, not current dump1090-fa/readsb documentation, explains this.

## 1. JSON file output is deliberately excluded from Windows

- [dump1090.c, lines 739–741](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L739-L741): generic help advertises the three options.
- [dump1090.c, lines 1114–1130](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L1114-L1130): the option parser wraps `--write-json`, `--write-json-every`, and `--json-location-accuracy` in a non-Windows preprocessor condition. On Windows these options are not parsed and the generic bad-argument branch exits with status 1.
- [net_io.c, lines 1204–1251](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/net_io.c#L1204-L1251): the actual file-writing function is also excluded from Windows. It uses Unix-style temporary-file, permission, and rename operations.
- This is not a missing directory, a quoting issue, a Python issue, or a mapped-drive-specific issue.

Fix: stop requesting file JSON output. Use the embedded HTTP server.

- [README-json.md, lines 7–20](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/README-json.md#L7-L20): describes HTTP JSON access.
- [net_io.c, lines 1264–1275](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/net_io.c#L1264-L1275): registers aircraft.json, receiver.json, stats.json, and history handlers directly.
- [net_io.c, lines 1327–1344](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/net_io.c#L1327-L1344): dynamic endpoints are generated before static HTML files are involved. They do not require a public_html directory.

DualSky 1.0.2 connects directly to the decoder's loopback HTTP ports using Python's http.client rather than relying on disk JSON or system proxies.

## 2. Legacy Beast flag changes port assignment

- [dump1090.c, lines 1012–1035](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L1012-L1035): when the legacy Beast flag precedes `--net-ro-port`, that port option configures Beast output instead of raw output. An explicit `--net-bo-port` later overwrites it.
- [dump1090.c, lines 157–178](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L157-L178): raw and Beast output have separate nonzero defaults.
- [net_io.c, lines 236–269](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/net_io.c#L236-L269): both configured services listen separately.

With the prior launcher argument order, both decoders could leave TCP 30002 at its default. That would create a collision after the invalid JSON arguments were removed. Version 1.0.2 omits the legacy selector and uses explicit raw and Beast port options. RX1 now gets the entire 310xx block, RX2 the entire 320xx block.

## 3. Low-latency settings and original RF tuning

Source inspection verifies the other generated arguments are present in the Windows parser. The legacy option alias is not needed to enable Beast. The decoder enables its explicitly configured Beast listener independently. The RF options and gain, PPM, and max-range settings are retained.

- [net_io.c, lines 365–373](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/net_io.c#L365-L373): zero minimum output buffer causes immediate flush after each queued write.
- [dump1090.c, lines 971–1069 and 1088–1113](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L971-L1113): validates the RF/port/heartbeat/low-latency and other generated settings. Actual sample-block processing can still introduce arrival jitter.

## 4. Validation approach

- Source-tag command parser review: all emitted flag names appear in the Windows parser, all 14 internal ports are distinct.
- User-supplied binary remains unmodified.
- Automated tests include the actual version's port and command semantics and mock HTTP responses at its registered JSON paths.
- On the actual Windows node, run Probe-Decoder.cmd with DualSky stopped: both original executables are launched with their real arguments plus --net-only. This checks whether both can run concurrently and produce HTTP JSON, without opening either SDR. Then run Start-DualSky.cmd for live reception. The probe must still be run on Windows; it cannot be executed against the Windows binary in this Linux build environment.

Source file blob IDs fetched from the v1.15-dev tag:
- dump1090.c: b7af438ac6f15aa570e17e65006016ee155091ad
- net_io.c: 495f2fcd885389dbe6a95900db8c59baf8e675bc
- README-json.md: b6599aa5842c6d175fe148fb0b2a3c5fe950d7f8

## 5. Stable device identities (DualSky 1.1.0)

- [dump1090.c, lines 895–952](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L895-L952): the selector enumerates each RTL-SDR's numeric index, vendor, product, and serial. It attempts numeric index selection first (base 0), then exact, prefix and suffix serial matches. An unmatched selector exits without opening a tuner.
- [dump1090.c, lines 298–325](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L298-L325): the selected descriptor is printed before the RTL device is opened, and a failed selection returns before opening it.
- [dump1090.c, lines 620–639](https://github.com/tpainter/dump1090_win/blob/v1.15-dev/dump1090.c#L620-L639): after loss of the USB device the binary logs a warning, sleeps for five seconds, and tries to reopen its previous selector.

DualSky now pairs unique exact descriptor fingerprints to logical RX1/RX2 roles. At launch it resolves current numeric indexes from the real decoder listing and verifies the selected descriptor in the console before making the source live. It monitors the console for USB loss and preempts the decoder's own reconnect, allowing a new enumeration and identity verification. It doesn't infer whether a device is genuine from its USB strings, perform prefix matching, guess from legacy index configuration, or edit the hardware EEPROM. The first pairing must identify the physical V3c correctly. An ambiguity or missing device blocks that receiver instead of replacing it with another.


## 6. Field-log correction (DualSky 1.1.1)

The Windows node reported RX1 starting with numeric index 1 and the DLL line
`Found Rafael Micro R820T tuner`; RX2 started with numeric index 0 and the lines
`Found Rafael Micro R828D tuner` and `RTL-SDR Blog V4 Detected`.
The expected selected-device descriptor row was absent from the redirected console.
1.1.0 mistakenly terminated these children when its selected-row gate timed out.
The repeated USB descriptor probes during this cycle also risked reading already-open
devices; the user observed unreadable/garbled descriptors.

- [RTL-SDR Blog librtlsdr.c, rtlsdr_get_device_usb_strings](https://github.com/rtlsdrblog/rtl-sdr-blog/blob/master/src/librtlsdr.c#L1444-L1490): this routine opens the libusb device and reads descriptor strings, and reports failures. TPainter's listing (linked in section 5) does not check this return code. This is a source-based explanation of how a failed descriptor read can appear as invalid text; the precise WinUSB error is not in the field log. The current upstream RTL-SDR Blog source is a reference, not an assertion that the supplied DLL was built from the same revision.
- [Microsoft SetupDiGetClassDevsW](https://learn.microsoft.com/en-us/windows/win32/api/setupapi/nf-setupapi-setupdigetclassdevsw), [SetupDiEnumDeviceInfo](https://learn.microsoft.com/en-us/windows/win32/api/setupapi/nf-setupapi-setupdienumdeviceinfo), and [SetupDiGetDeviceInstanceIdW](https://learn.microsoft.com/en-us/windows/win32/api/setupapi/nf-setupapi-setupdigetdeviceinstanceidw): query present USB PnP device instance metadata without libusb device acquisition. DualSky uses these APIs to detect topology changes, not to assign RTL-SDR numeric indexes.

The 1.1.1 coordinator scans only when neither of its decoder processes owns a
radio, caches that inventory, serializes startup, and validates the mapped index
against a selected row when available or the known tuner markers plus the
receiver.json HTTP response for the two reported hardware profiles. A wrong
selected descriptor or contradictory tuner marker blocks forwarding. Legacy
TPainter itself can still enumerate USB descriptors internally during startup;
the manager does not initiate additional discovery subprocesses while either
owned decoder is active. The fallback is not a proof of hardware authenticity.
On device topology changes a coordinated rescan temporarily interrupts RF
reception from both radios, but retains the output sockets.

Regression tests include the exact field tuner-only logs, the same serial on
distinct descriptors, two concurrent real synthetic subprocesses, serialized
startup, prohibition of active-device discovery, and identity reassignment after
a simulated index reversal. The suite runs in a Linux execution environment;
the actual Windows binary, WinUSB stack, and these physical receivers still
need field validation. A topology change involving unrelated USB hardware can
also conservatively trigger a brief rescan.
