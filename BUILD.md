# Building WISP

WISP builds on the existing I2PChat-ng Python packaging pipeline. Build scripts use
[`uv`](https://docs.astral.sh/uv/) with the committed `uv.lock` (`uv sync --frozen --group build`)
and PyInstaller. Release builds must be produced on the target platform (or the matching CI
runner/Docker image); cross-compiling desktop PyInstaller bundles is not supported.

## Prerequisites

- Python 3.12+ (3.14 recommended for release builds; PyInstaller 6.19 in `uv.lock` supports
  3.12–3.14).
- `uv` on `PATH` (or a pre-created `.venv` matching `uv.lock`).
- `gpg` for detached signatures (`I2PCHAT_SKIP_GPG_SIGN=1` to skip locally;
  `I2PCHAT_REQUIRE_GPG=1` to enforce in release/CI).
- Platform tools: PowerShell on Windows; `appimagetool`/`fuse` or extraction support for Linux
  AppImage; `ditto`/`zip`/`codesign` on macOS.
- Optional bundled i2pd payloads under `vendor/i2pd/`. The repository includes Windows x64,
  Linux x86_64/aarch64, and macOS x64/arm64 binaries plus `vendor/i2pd/i2pd.sha256`; build scripts
  can also stage modern payloads from the upstream
  [`i2pchat-bundled-i2pd`](https://github.com/MetanoicArmor/i2pchat-bundled-i2pd) repository.
  Runtime never downloads a router.

## Icon/asset generation

```bash
python make_icon.py
```

This regenerates the WISP mark in repository root from code (or pass a square PNG as `argv[1]`):

- `icon.png` / `image.png` — 1024×1024 master
- `wisp.ico` — Windows multi-size icon
- `WISP.icns` — macOS ICNS

PyInstaller specs and build scripts reference these WISP assets. The desktop icon is also
embedded as `icon.png` inside bundles and set as the Qt application/window icon at runtime.

## Desktop build scripts

| Target | Command | Outputs |
|--------|---------|---------|
| Linux x86_64/aarch64 | `./build-linux.sh` | `dist/WISP`, `dist/WISP-tui`, AppImage, `WISP-linux-<arch>-v<ver>.zip` (GUI), `WISP-linux-<arch>-tui-v<ver>.zip` (TUI), `SHA256SUMS`, optional `SHA256SUMS.asc` |
| macOS arm64/x64 | `./build-macos.sh` | `dist/WISP.app` (`org.wisp.messenger`, `Contents/Resources/WISP.icns`), `dist/WISP-tui`, `WISP-macOS-<arch>-v<ver>.zip`, `WISP-macOS-<arch>-tui-v<ver>.zip`, checksums |
| Windows x64 | `.\build-windows.ps1` | `dist\WISP\WISP.exe`, `dist\WISP\WISP-tui.exe`, `dist\WISP-windows-x64-v<ver>.zip`, `dist\WISP-windows-tui-x64-v<ver>.zip`, `*-winget-*` zips without embedded i2pd, `SHA256SUMS` |

### What gets embedded

- Python runtime and application code (GUI/TUI). `WISP.spec` builds GUI + TUI in one onedir;
  `WISP-tui.spec` builds a slim TUI-only onedir without PyQt6.
- Platform bundled i2pd binary and adjacent shared libraries (`*.dll`, `*.so*`, `*.dylib`) under
  `vendor/i2pd/<platform>/`.
- Bundled call codec libraries staged by `scripts/stage_bundled_opus.py` under
  `vendor/codecs/<platform>/`.
- `vendor/i2pd/i2pd.sha256` and `vendor/i2pd/LICENSE` so the runtime can verify the router binary
  and the redistribution carries the router license.
- `LICENSE`, `AUTHORS`, `THIRD_PARTY_NOTICES.md`, `VERSION`, `CHANGELOG.md`, icons, sounds, and
  bundled emoji/UI assets.
- Generated runtime router config is **not** shipped; `BundledI2pdManager` writes it under the
  user's app-data directory at first start. Profile keys are never placed in the install directory.

Use `I2PCHAT_OMIT_BUNDLED_I2PD=1` to build router-less packages for store/winget validation; those
builds require an explicitly configured external SAM router. `I2PCHAT_DISABLE_BUNDLED_I2PD=1` is
the runtime/build environment opt-out, and distro packaging can install
`/usr/share/i2pchat/system-router-only`. These are explicit build choices, not runtime fallbacks.

## Release verification

Each platform script writes `SHA256SUMS` for its release archives. CI signs it into
`SHA256SUMS.asc`; assemble combined release checksums with
`scripts/sign_release_checksums.sh` and verify:

```bash
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c SHA256SUMS
```

`scripts/verify_github_release_assets.sh` defaults to `papanya02/wisp` and expects WISP artifact
names (plus compatibility package names for `.deb`/`.rpm`). `packaging/refresh-checksums.sh`
prints hashes for packaging manifests.

## Packaging scripts

- `packaging/debian/build-deb-from-appimage.sh` and
  `packaging/debian/build-tui-deb-from-release-zip.sh` repackage Linux release zips into
  compatibility-named `i2pchat` / `i2pchat-tui` Debian packages with WISP desktop entries.
- `packaging/fedora/build-rpm-from-release.sh` and `packaging/fedora/i2pchat.spec` build RPMs from
  the Linux release zip. The spec still uses the historical package name `i2pchat` for distro
  upgrade continuity; user-visible desktop labels are WISP.
- `packaging/docker/` runs Linux builds inside Ubuntu Docker images and expects WISP zip names.
- `packaging/apt/`, `packaging/aur/`, `packaging/fedora/`, `packaging/flatpak/`,
  `packaging/homebrew/`, and `packaging/winget*` contain maintainer recipes/templates inherited
  from upstream. Verify their URLs/checksums before publishing new releases; they are not all
  automatically updated by the build scripts.

## Android (investigation and status)

`./build-android.sh` builds the Kotlin/Compose Android client over `cpp/core` with JDK 17+,
Android SDK, NDK r28 (`28.2.13676358`), and CMake. The arm64-v8a flavor is the default release
ABI; it bundles PurpleI2P `libi2pd.so` with 16 KiB ELF alignment from `android/app/src/main/jniLibs/`.
`x86_64` is included for emulator testing; `--arm32` produces a sideload-only `armeabi-v7a` APK
without bundled i2pd.

- Artifact names are now `dist/WISP-android-v<VERSION>-<debug|release>.apk` (and
  `WISP-android-v<VERSION>-arm32-<debug|release>.apk`) with `.sha256` sidecars.
- **Application id stays `org.i2pchat.android`** and app storage stays `files/i2pchat/` to preserve
  Android in-place updates and existing profiles. Changing the application id is an app identity
  migration (new signing install or explicit export/import bridge), not a cosmetic rename; see
  [INSTALLATION.md](INSTALLATION.md#android).
- A local Android build/device verification was **not** executed in the current environment
  because JDK 17+, Android SDK/NDK, Gradle, and a device/emulator were unavailable. CI workflow
  `.github/workflows/android.yml` is updated to archive `dist/WISP-android-*.apk`.

## Current environment build status

In the development environment where this rebrand was implemented, `uv` and PyInstaller are not
installed in the system Python, so desktop PyInstaller artifacts were not produced here. Spec
files, scripts, icons, checksums, and notices are present and syntax-checked/documented; CI or a
machine with the prerequisites above should run the release build.
