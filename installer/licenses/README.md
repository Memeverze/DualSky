# Third-party components

The package uses the verified native CI binary of the modified TPainter dump1090 source at
https://github.com/Memeverze/dump1090_DualSky/tree/8e290a1d300f50c58911d850a392819574af2979
and includes its license. Corresponding source is attached to the release.

The initial-install V4-compatible x86 runtime is from the RTL-SDR Blog
v1.3.6 official Windows release (source archive attached).
https://github.com/rtlsdrblog/rtl-sdr-blog/releases/tag/v1.3.6
The install script retains previously installed receiving DLLs on upgrades.

Upstream notices for libusb, pthreads-win32, RTL-SDR and winposixclock are
retained. Microsoft redistributable components in the upstream Windows runtime
remain subject to their original license. CPython's embedded distribution
includes its own LICENSE.txt.
