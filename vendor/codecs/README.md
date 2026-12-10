# Bundled call codecs (libopus / libvpx)

Desktop builds compile pinned libopus into the platform folder and ship it inside the app:

```bash
python3 scripts/stage_bundled_opus.py
```

`build-macos.sh`, `build-linux.sh`, and `build-windows.ps1` run that before PyInstaller. The binaries are not committed.

Expected layout:

- `darwin-arm64/`, `darwin-x64/` — `libopus*.dylib`, optional `libvpx*.dylib`
- `linux-x86_64/`, `linux-aarch64/` — `libopus.so*`, optional `libvpx.so*`
- `win-x64/` — `opus.dll` / `libopus-0.dll`

`opuslib` is a normal Python dependency. Optional `av` (PyAV) is only for VP8. Android voice notes use the platform Opus encoder and do not use these files.

Without libopus, call audio falls back to PCM16. Voice messages need the bundled library.
