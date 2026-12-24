# Decoder runtime (not committed)

Copy the **known-working Win32** dump1090.exe and matching RTL-SDR, libusb,
pthread, clock and VC runtime files from your own existing decoder directory.
Use Install-Decoder.ps1 from the project root. For DualSky1090, put the modified
executable here under dump1090-dualsky.exe and change decoder_exe in config.json.
Keep the original for immediate fallback. Do not mix 64-bit DLLs with x86 EXEs.
