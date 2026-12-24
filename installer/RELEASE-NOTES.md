# DualSky 1.4.2 Prototype — Windows installer

Download and run **DualSky-1.4.2-Prototype-Setup-x64.exe**. This per-user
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

Source/build information:
- DualSky source: this release's source archive.
- Decoder pinned source: https://github.com/Memeverze/dump1090_DualSky/tree/8e290a1d300f50c58911d850a392819574af2979
- Decoder corresponding build source snapshot attached; GPL terms included. Native executable is the exact successful decoder CI artifact, run 51594515651, with its SHA-256 pinned in the installer build.
- RTL-SDR Blog V1.3.6 driver: https://github.com/rtlsdrblog/rtl-sdr-blog/releases/tag/v1.3.6
- RTL-SDR source archive attached; upstream Windows dependencies and notices
  included in the package.
- CPython: https://www.python.org/ (embedded runtime, license included).
