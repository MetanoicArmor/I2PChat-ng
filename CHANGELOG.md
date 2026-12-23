# Changelog

All notable changes to WISP are documented here. WISP is a rebrand/fork of I2PChat-ng; upstream
protocol constants (`I2PCHAT-*`), Python package `i2pchat`, environment variables `I2PCHAT_*`,
profile/backup filenames, and keyring service `i2pchat` are intentionally retained for
compatibility.

## WISP 1.8.0 (rebrand fork, unreleased)

### Branding and identity

- Added `i2pchat/branding.py` with WISP identity constants (`WISP`, `org.wisp.messenger`,
  compatibility keyring service `i2pchat`).
- Rebranded user-facing GUI/TUI titles, dialogs, notifications, hints, release update checks, and
  Android launcher strings from I2PChat/I2PChat-ng to WISP.
- Added generated WISP mark: `icon.png`, `image.png`, `wisp.ico`, `WISP.icns`, `assets/wisp_logo.png`
  (`make_icon.py` now draws the WISP mark and outputs these assets); removed old
  `i2pchat.ico`/`I2PChat.icns`.
- Added `WISP.spec` and `WISP-tui.spec` (replacing `I2PChat*.spec`) building `WISP`/`WISP-tui`
  binaries and embedding router/config/libs/licenses/notices/checksum manifest.
- Updated desktop/macOS desktop entries, macOS bundle id (`org.wisp.messenger`), Windows build
  scripts, Linux/macOS build scripts, release workflows, and release artifact names to `WISP-*`.
- Release index now targets `papanya02/wisp`, recognizes `WISP-*` plus legacy `I2PChat-*` zips.

### App-data directory and migration

- New app-data roots: `%APPDATA%\WISP`, `~/Library/Application Support/WISP`, `~/.wisp`, with
  `WISP_APP_DATA_DIR` override.
- Automatic safe migration from legacy `I2PChat` / `.i2pchat` roots: atomic move when target is
  absent, non-overwriting merge when both exist, and legacy flat `<name>.dat` profile migration.
- POSIX data/runtime directories use `0700`; router state files tightened to `0600`.

### Integrated router lifecycle

- Default networking is now integrated bundled i2pd (`backend="bundled"`,
  `bundled_auto_start=True`, SAM `127.0.0.1:7656`, external readiness timeout default 45 s,
  bounded 1–300 s).
- Removed silent GUI fallback from failed bundled startup to system SAM; failures now clean up and
  raise a clear error with log guidance.
- Added bundled i2pd watchdog (`start_watchdog`) with bounded restarts (default 3), exponential
  backoff capped at 8 s, and event callbacks; `stop()` cancels the watchdog before termination.
- Added SHA-256 verification of bundled i2pd against sidecar or `vendor/i2pd/i2pd.sha256`
  manifest before launch.
- Wired watchdog and external SAM timeout through GUI/TUI router settings and dialogs.
- Documented explicit external SAM mode, remote SAM opt-in, and no-duplicate/no-kill guarantees.

### Packaging, docs, tests

- Added required top-level docs: `README.md`, `ARCHITECTURE.md`, `I2P_INTEGRATION.md`,
  `ROUTER_MANAGEMENT.md`, `BUILD.md`, `INSTALLATION.md`, `TESTING.md`, `SECURITY.md`,
  `THIRD_PARTY_NOTICES.md`, `CHANGELOG.md`; updated user manuals and Android README for WISP,
  migration, and ARM64/application-id status.
- Added `tests/test_wisp_rebrand.py` and updated router/default/release tests.
- Documented Android application id `org.i2pchat.android` and `files/i2pchat/` retention for
  in-place update safety, and the planned export/import migration path for a future app-id change.
- Desktop PyInstaller builds and Android APK builds were not executed in the implementation
  environment; see `BUILD.md` / `TESTING.md`.
