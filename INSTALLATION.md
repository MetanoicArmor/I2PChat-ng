# Installing WISP

## Prebuilt packages

WISP release artifacts use WISP names:

| Platform | Artifact | Notes |
|----------|----------|-------|
| Windows x64 | `WISP-windows-x64-v<ver>.zip` | Extract and run `WISP\WISP.exe` (GUI) or `WISP\WISP-tui.exe` (console TUI). No Python install required. `*-winget-*` zips omit embedded i2pd and require an external router. |
| Windows TUI | `WISP-windows-tui-x64-v<ver>.zip` | TUI-only tree (`WISP\WISP-tui.exe`, `_internal`, `vendor`). |
| Linux x86_64/aarch64 | `WISP-linux-<arch>-v<ver>.zip` | Contains a WISP AppImage; `chmod +x` and run. TUI zip `WISP-linux-<arch>-tui-v<ver>.zip` has launcher plus `usr/bin/WISP-tui`. |
| macOS arm64/x64 | `WISP-macOS-<arch>-v<ver>.zip` | Unzip and open `WISP.app`; TUI binary is `WISP.app/Contents/MacOS/WISP-tui`. TUI-only zip `WISP-macOS-<arch>-tui-v<ver>.zip`. |
| Android arm64/x86_64 | `WISP-android-v<ver>.apk` | Sidebar/sideload APK built from `android/`; `--arm32` variant has no bundled i2pd. |

Legacy `I2PChat-*` archives are still recognized by the in-app update checker so existing users can
find WISP upgrades on the `papanya02/wisp` releases page.

Verify downloads before running (release checksums and optional GPG signature):

```bash
sha256sum -c SHA256SUMS          # or Get-FileHash on Windows
gpg --verify SHA256SUMS.asc SHA256SUMS
```

## First run

1. Start the GUI (`python -m i2pchat.gui` from source, or `WISP`/`WISP.exe` from a bundle) or TUI
   (`python -m i2pchat.tui`, `WISP-tui`). You may pass a profile name as the first argument.
2. WISP creates its data root:
   - Windows: `%APPDATA%\WISP`
   - macOS: `~/Library/Application Support/WISP`
   - Linux/other Unix: `~/.wisp`
   - override: `WISP_APP_DATA_DIR=/path/to/dir`
3. Legacy data under `%APPDATA%\I2PChat`, `~/Library/Application Support/I2PChat`, or `~/.i2pchat` is
   migrated automatically on first run. If the WISP root does not exist, legacy data is moved
   atomically where possible; if both roots exist, missing files are copied/merged without
   overwriting existing WISP files. Legacy flat `<root>/<profile>.dat` files are moved into
   `profiles/<profile>/`.
4. Choose or create a profile. The I2P Destination key material and trust/contact data live under
   `profiles/<name>/` (and optionally the OS keyring under compatibility service name `i2pchat`).
5. WISP starts its **bundled i2pd** router by default, writes loopback-only config under
   `<data>/router/`, and waits for SAM on `127.0.0.1:7656`. First tunnel construction can take
   1–2 minutes. The UI remains responsive and reports real router/SAM/tunnel readiness.

No separate I2P router installation is required for desktop builds that include bundled i2pd.

## External router mode

If you already run i2pd/I2P with SAM enabled, open **Router settings** (GUI/TUI) and explicitly
select **External SAM router**; set host, port, and readiness timeout (default 45 s, 1–300 s).
WISP connects to that endpoint and never starts, stops, kills, or adopts the external router.
Non-loopback SAM hosts require explicit opt-in (`Router on another machine` / `allow_remote_sam`,
or `I2PCHAT_ALLOW_REMOTE_SAM=1`) because SAM is plaintext on the wire.

WISP never silently switches from a failed bundled router to an external one. If bundled i2pd
fails, WISP shows an error with log guidance.

## Platform notes

- **Windows**: SmartScreen may warn on unsigned local builds; official release archives are
  checksummed/GPG-signed. Bundled i2pd is verified against the shipped SHA-256 manifest before
  launch. `dist\WISP` from `build-windows.ps1` restores the bundled router beside the executable
  after the winget pass.
- **Linux**: AppImages may need `libfuse2` or can be run with `--appimage-extract-and-run`
  (`APPIMAGE_EXTRACT_AND_RUN=1`). Distro packages may omit bundled i2pd and require a system router
  with SAM; they install a `system-router-only` marker. `.deb`/`.rpm` package names retain
  `i2pchat`/`i2pchat-tui` for repository continuity while desktop entries/labels are WISP.
- **macOS**: `WISP.app` uses bundle id `org.wisp.messenger`; gatekeeper may require right-click →
  Open for un-notarized builds. Existing profiles under `Application Support/I2PChat` migrate on
  first launch.
- **Router-less builds** (for example winget validation zips built with
  `I2PCHAT_OMIT_BUNDLED_I2PD=1`): select an external SAM router before connecting.

## Android

The Android client is built from `android/` in Android Studio or with `./build-android.sh`
(JDK 17+, Android SDK, NDK r28). Release output is
`dist/WISP-android-v<version>-release.apk` (plus `.sha256` sidecar).

### Compatibility and app-data update path

- The package/application id intentionally remains **`org.i2pchat.android`** so existing installs
  of the upstream Android app can update in place without losing profiles or trust pins. The
  launcher label, notification strings, and user-facing branding are **WISP**.
- App-private storage remains `files/i2pchat/` with the same `profiles/<name>/` layout as desktop,
  so existing profiles/backups remain readable and desktop backups remain importable.
- **Planned full app-id migration:** changing to a WISP application id (for example
  `org.wisp.messenger`) would create a separate app identity: Android treats it as a new install
  with a different data sandbox. A safe future migration requires a dedicated one-time
  export/import path (backup bundle from the old app, install the new app, import) and cannot rely
  on in-place update alone. Until that flow is implemented and device-tested, WISP Android keeps
  `org.i2pchat.android` and `files/i2pchat/` to avoid data loss.
- **ARM64 packaging status:** `arm64-v8a` is the default release ABI with bundled PurpleI2P
  `libi2pd.so` (3.0.0, 16 KiB aligned, digest pinned in `android/app/src/main/jniLibs/libi2pd.sha256`).
  `x86_64` emulator libraries are included; `--arm32` is sideload-only and router-less.
- Android build/device execution was not verified in the current environment (no JDK 17+/SDK/NDK/
  device); see [android/README.md](android/README.md) and [BUILD.md](BUILD.md).

## From source

Requires Python 3.12+ and `uv`:

```bash
uv sync --frozen
uv run python -m i2pchat.gui
uv run python -m i2pchat.tui
```

See [BUILD.md](BUILD.md) for packaging and [TESTING.md](TESTING.md) for the test suite.
