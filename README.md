<p align="center">
  <img src="assets/wisp_logo.png" alt="WISP logo" width="220" />
</p>

<h1 align="center">WISP</h1>

<p align="center">
  <b>A standalone, privacy-first messenger on the I2P network.</b><br>
  WISP bundles and manages its own I2P router (<code>i2pd</code>), configures SAM automatically,
  keeps a persistent I2P Destination, and lets you chat, share files, and use offline delivery
  without a separate I2P setup.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-blue.svg" alt="License"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12%2B-blue.svg" alt="Python"></a>
  <a href="docs/MANUAL_EN.md"><img src="https://img.shields.io/badge/manual-EN-blue.svg" alt="Manual"></a>
  <a href="docs/MANUAL_RU.md"><img src="https://img.shields.io/badge/руководство-RU-red.svg" alt="Manual RU"></a>
</p>

WISP is a fork/rebrand of the Python desktop **I2PChat-ng** client. It preserves the shared
protocol and core architecture (`I2PChatCore`, `i2pchat.sam`, BlindBox, vNext framing) so it
remains compatible with existing I2PChat peers, profiles, backups, and Android clients. Internal
Python package names, `I2PCHAT_*` environment variables, protocol markers, backup suffixes, and
the keyring service name remain unchanged for compatibility; user-facing identity, app-data
directories, icons, desktop integration, and release artifacts are WISP.

## Quick start

### Prebuilt packages

Release builds are published on the WISP releases page. New artifacts use **WISP** names
(`WISP-windows-x64-v<version>.zip`, `WISP-linux-<arch>-v<version>.zip`,
`WISP-macOS-<arch>-v<version>.zip`, `WISP-android-v<version>.apk`). Legacy `I2PChat-*` names
are still recognized by the updater for upgrades.

See **[INSTALLATION.md](INSTALLATION.md)** for platform-specific unpack/install steps and
checksum verification.

### From source

Requirements: **Python 3.12+** (3.14 recommended for release builds), **[uv](https://docs.astral.sh/uv/)**.

```bash
uv sync --frozen
uv run python -m i2pchat.gui     # PyQt6 desktop GUI
uv run python -m i2pchat.tui     # Textual TUI (terminal)
```

On Windows/PowerShell the same commands work after `uv sync --frozen`.

### First run

1. On first launch WISP creates its data directory (`%APPDATA%\WISP` on Windows,
   `~/Library/Application Support/WISP` on macOS, `~/.wisp` on Linux; override with
   `WISP_APP_DATA_DIR`). Existing legacy `I2PChat` / `.i2pchat` data is moved or merged on first
   launch without overwriting newer WISP files.
2. Choose or create a profile. The profile's I2P Destination (private key) and trust/contact data
   are stored persistently in `profiles/<name>/`; the private key may also be stored in the OS
   keyring under the compatibility service name `i2pchat`.
3. WISP starts its **bundled i2pd**, writing a local-only config under `<data>/router/` and
   waiting for SAM on `127.0.0.1:7656`. No manual router installation or configuration is needed.
4. Building I2P tunnels usually takes 1–2 minutes. The Status view shows real router/SAM/tunnel
   readiness and your `.b32.i2p` address.

If you already run an i2pd/I2P router and do not want WISP to start its own, open
**Router settings** and select **External SAM router** explicitly. WISP never silently switches
from a failed bundled router to an external one.

## Features

- **Bundled, lifecycle-managed i2pd** — automatic discovery, per-runtime config/data/log
  directories, local-only SAM/HTTP/SOCKS/control listeners, readiness probing, crash watchdog
  with bounded restarts, graceful shutdown, and no duplicate managed instances.
- **Persistent Destination** — your I2P identity survives restarts and is reused across sessions;
  profile migration preserves existing identities.
- **Two explicit networking modes** — integrated bundled i2pd (default) or an external SAM router
  with configurable host, port, and readiness timeout. Remote/LAN SAM requires an explicit opt-in
  because SAM is plaintext on the wire.
- **End-to-end encrypted chat** over I2P SAM with signed handshake, TOFU key pinning, safety
  numbers, multi-peer profiles, contacts, history, and trust controls.
- **Files, images, voice messages, and groups** over the same vNext stream.
- **BlindBox offline delivery** for named profiles (optional replicas).
- **PyQt6 desktop GUI** and **Textual TUI** on one shared async core.
- **Android client** (Kotlin + Compose over `cpp/core`) sharing the same protocol; see
  [android/README.md](android/README.md).
- **Security hardening** — release checksum/GPG pipeline, bundled i2pd hash verification,
  no clearnet/Tor fallback, no keys in logs or install directories, secure data-directory
  permissions, and preserved AGPL/upstream notices.

## Documentation

| Document | Contents |
|----------|----------|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, shared core, frontends, protocol, data flow |
| [I2P_INTEGRATION.md](I2P_INTEGRATION.md) | SAM, persistent Destination, bundled i2pd, external router |
| [ROUTER_MANAGEMENT.md](ROUTER_MANAGEMENT.md) | Router lifecycle, directories, watchdog, errors, no-duplicate rules |
| [INSTALLATION.md](INSTALLATION.md) | Install/unpack, first run, app-data migration, platform notes |
| [BUILD.md](BUILD.md) | Release builds for Windows/Linux/macOS/Android, checksums, verification |
| [TESTING.md](TESTING.md) | Test suites, mocked vs real i2pd tests, how to run |
| [SECURITY.md](SECURITY.md) | Threat model, permissions, key storage, update/checksum policy |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | Upstream license and third-party notices |
| [CHANGELOG.md](CHANGELOG.md) | WISP rebrand and integration changes |
| [docs/MANUAL_EN.md](docs/MANUAL_EN.md) / [docs/MANUAL_RU.md](docs/MANUAL_RU.md) | Full user manual (English/Russian) |
| [docs/PROTOCOL.md](docs/PROTOCOL.md) | vNext wire protocol specification |

## Core architecture

WISP keeps the shared async engine: **`I2PChatCore`** handles profile/session bootstrap,
accept/connect, handshake/TOFU, send/receive, ACKs, files/images, BlindBox, and groups.
**`SessionManager`** tracks per-peer transport policy; **`GroupManager`** handles text groups;
**`i2pchat.sam`** implements SAM internally. Thin frontends (`main_qt.py` and `chat_python.py`)
call the same core. See [ARCHITECTURE.md](ARCHITECTURE.md) for details and the repository map.

## Networking modes

| Mode | Default | Behavior |
|------|---------|----------|
| **Integrated bundled i2pd** | yes | WISP resolves its bundled `i2pd` binary, verifies its pinned SHA-256 (when a sidecar/manifest ships), launches it with a generated loopback-only config, waits for SAM `127.0.0.1:7656`, manages it, and stops it on exit. |
| **External SAM router** | no (explicit opt-in) | WISP connects to an already-running SAM bridge at the configured host/port, waits up to the configured timeout (default 45 s), and never starts/stops/kills that router. Host defaults to loopback; non-loopback requires `allow_remote_sam` / `I2PCHAT_ALLOW_REMOTE_SAM=1`. |

There is no clearnet or Tor fallback. A build-time opt-out (`I2PCHAT_OMIT_BUNDLED_I2PD=1` for
packaging, or the system-router-only marker used by distro packages) produces builds without an
embedded router; those builds require an external router.

## Protocol metadata and padding profile

WISP keeps the upstream vNext protocol and optional payload padding for traffic-shape mitigation.
The default profile is `balanced`; set `I2PCHAT_PADDING_PROFILE=off` to disable padding or use the
other documented profiles. Example:

```bash
I2PCHAT_PADDING_PROFILE=off python -m i2pchat.gui
```

Environment variables retain the `I2PCHAT_*` prefix for compatibility with existing deployments
and tests (`I2PCHAT_PADDING_PROFILE`, `I2PCHAT_DISABLE_BUNDLED_I2PD`, `I2PCHAT_LANG`, etc.), with
`WISP_APP_DATA_DIR` added for overriding the application data root.

## Security and privacy notes

- I2P traffic only; the client does not fall back to direct TCP, clearnet, or Tor.
- Private destination keys are kept in the profile data directory and/or OS keyring; they are
  never written to logs or the installation directory.
- Router secrets and runtime files live under the per-user app-data directory (`<data>/router/`).
  On POSIX, WISP applies `0700` to its data/runtime directories and `0600` to router logs/configs.
- Release archives are covered by `SHA256SUMS` and a detached GPG signature `SHA256SUMS.asc`;
  bundled binaries are verified against pinned checksums when a manifest/sidecar is present.
- No runtime download/installation of router binaries is performed.

See [SECURITY.md](SECURITY.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License and upstream

WISP is distributed under **AGPL-3.0-or-later** (`LICENSE`). It is based on I2PChat-ng by
MetanoicArmor and contributors; upstream authorship and license notices are preserved in
`AUTHORS`, `LICENSE`, and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Bundled i2pd,
native codecs, and Python dependencies retain their respective licenses.
