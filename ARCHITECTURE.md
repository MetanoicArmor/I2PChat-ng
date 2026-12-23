# WISP architecture

WISP is a standalone I2P privacy messenger built on the shared I2PChat-ng Python core.
Internal package names (`i2pchat`), wire markers, environment variable prefixes (`I2PCHAT_*`),
profile/backup filenames, and the keyring service name (`i2pchat`) are intentionally retained for
compatibility; user-facing identity, app-data roots, icons, and release artifacts are WISP.

## Component map

```
Entrypoints / frontends
  i2pchat/run_gui.py, i2pchat/run_tui.py
  i2pchat/gui/main_qt.py          PyQt6 GUI (ChatWindow + qasync)
  i2pchat/gui/chat_python.py      Textual TUI
  i2pchat/presentation/*          notices, i18n, status, drafts, unread, replies
  i2pchat/platform/notifications.py

Shared async core
  i2pchat/core/i2p_chat_core.py   I2PChatCore: profiles, session, handshakes, TOFU,
                                  send/receive, files/images, BlindBox, groups
  i2pchat/core/session_manager.py per-peer transport lifecycle and outbound policy
  i2pchat/core/live_peer_session.py live SAM stream state
  i2pchat/groups/*                GroupManager, wire format, invites, topology
  i2pchat/protocol/*              vNext framing and delivery semantics
  i2pchat/crypto.py               X25519, Ed25519, HKDF, SecretBox, HMAC
  i2pchat/blindbox/*              offline delivery client/server helpers

Networking / router
  i2pchat/sam/*                   in-tree SAM client (HELLO/SESSION/STREAM/NAMING)
  i2pchat/router/settings.py      RouterSettings, normalization, router_prefs.json
  i2pchat/router/bundled_i2pd.py  BundledI2pdManager lifecycle + watchdog + config
  i2pchat/router/runtime.py       TCP probing, SAM HELLO readiness, port helpers
  i2pchat/router/diagnostics.py   router log diagnosis

Storage
  i2pchat/core/i2p_chat_core.py   app-data root resolution + legacy migration
  i2pchat/storage/*               contacts, history, backups, drafts, media prefs
  i2pchat/branding.py             WISP identity constants and compatibility markers

Platform clients
  android/                        Kotlin + Jetpack Compose over cpp/core (same protocol)
  cpp/core/                       shared C++ protocol core
```

## Shared core and frontends

`I2PChatCore` is UI-agnostic and emits callbacks. The PyQt6 GUI and Textual TUI both drive the
same core for profile loading, SAM session startup, handshakes, messaging, file transfer,
BlindBox, and groups. The TUI and GUI share router settings (`router_prefs.json`), app-data
directories, and profile formats. The C++ core and Android client implement the same vNext
protocol and interoperate with desktop WISP.

## Startup flow

1. `get_profiles_dir()` resolves the WISP app-data root:
   - Windows: `%APPDATA%\WISP` (legacy `%APPDATA%\I2PChat`)
   - macOS: `~/Library/Application Support/WISP` (legacy `.../I2PChat`)
   - Linux: `~/.wisp` (legacy `~/.i2pchat`)
   - override: `WISP_APP_DATA_DIR`
   Existing legacy data is atomically moved when the new root does not exist, or merged without
   overwriting files that already exist in the new root. POSIX data directories are chmod `0700`.
   Legacy flat profile files (`<root>/<name>.dat`) are migrated into `profiles/<name>/`.
2. The frontend loads `RouterSettings` from `<data>/router_prefs.json`, normalizing defaults and
   bounds. The default is the integrated bundled i2pd backend (`127.0.0.1:7656`).
3. The UI calls `_ensure_router_backend_ready()` / `_ensure_router_backend_ready`:
   - bundled mode: create `BundledI2pdManager`, `start()` it (launch/watchdog config, wait for
     SAM HELLO), and start the crash watchdog. Failure is surfaced as a clear `RuntimeError`, the
     manager is stopped, and no silent fallback to an external router occurs.
   - external mode: validate/connect to the configured SAM host/port and wait up to
     `system_sam_timeout`. WISP never starts or stops this router.
4. `I2PChatCore.init_session()` loads/creates the persistent profile Destination, opens a SAM
   session, builds tunnels, and starts accept/tunnel loops. The UI remains responsive while these
   async operations run and reports real readiness states.

## Persistent Destination and profiles

Each profile has a persistent I2P Destination. The profile's private key/destination material is
stored under `profiles/<name>/<name>.dat` and, when available, in the OS keyring under the
compatibility service name `i2pchat` (so existing keyring entries remain valid). Trust pins,
contacts, signing seeds, history, and BlindBox state are stored per profile. Backups use the
existing `.i2pchat-profile-backup` / `.i2pchat-history-backup` formats so existing backups import
unchanged; user-facing labels use WISP. See [I2P_INTEGRATION.md](I2P_INTEGRATION.md).

## Router management layer

`BundledI2pdManager` owns the integrated router lifecycle:

- resolves the bundled binary for the current platform from repository/frozen locations;
- verifies the SHA-256 against a `<binary>.sha256` sidecar or the shared
  `vendor/i2pd/i2pd.sha256` manifest when present;
- adopts an already-running runtime only when it matches this runtime's state/pidfile/config;
- writes a generated loopback-only `i2pd.conf` under `<data>/router/` with SAM, HTTP proxy,
  SOCKS proxy, control HTTP, data directory, and log path;
- spawns i2pd, waits for SAM readiness, records owner/managed PIDs, and arranges cleanup if the
  app exits unexpectedly;
- runs an opt-in watchdog (`start_watchdog`) with bounded restarts (default 3) and exponential
  backoff (capped at 8 s), reporting events to the UI;
- stops only its own managed runtime with escalating termination and removes state on graceful
  shutdown.

See [ROUTER_MANAGEMENT.md](ROUTER_MANAGEMENT.md) for details and failure handling.

## Protocol and transport

Application traffic uses I2P SAM streams and vNext frames (magic/version/type/flags/message-id/
length/payload). Handshake frames are plaintext identity/signature exchanges; after TOFU key
verification, session subkeys are derived and payloads are encrypted with sequence numbers and
MACs. BlindBox provides optional offline delivery using deterministic per-peer keys and encrypted
blobs. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Packaging architecture

PyInstaller specs (`WISP.spec` for GUI+TUI onedir, `WISP-tui.spec` for slim TUI) bundle:

- the Python application and all frontend assets;
- platform i2pd binaries plus (on Linux) required shared libraries;
- native opus/codec libraries staged under `vendor/codecs/<platform>`;
- `vendor/i2pd/i2pd.sha256` for runtime integrity verification;
- `LICENSE`, `AUTHORS`, `THIRD_PARTY_NOTICES.md`, `VERSION`, `CHANGELOG.md`, and icons.

Build scripts produce release zips/AppImage/app bundles and `SHA256SUMS` + `SHA256SUMS.asc`.
Android builds are documented in [android/README.md](android/README.md); the application id stays
`org.i2pchat.android` for update compatibility (see [INSTALLATION.md](INSTALLATION.md#android)).
