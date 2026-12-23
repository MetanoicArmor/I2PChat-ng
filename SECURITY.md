# WISP security model

WISP is a privacy-focused I2P messenger. This document summarizes the intended security
properties and operational guidance; it is not a substitute for an independent security audit.

## Network boundaries

- WISP talks to peers only through I2P SAM streams. There is **no clearnet or Tor fallback**.
- **Integrated mode (default):** WISP launches its bundled i2pd with loopback-only listeners:
  SAM `127.0.0.1:7656`, HTTP proxy `127.0.0.1:14444`, SOCKS proxy `127.0.0.1:14447`, control HTTP
  `127.0.0.1:17070` (configurable in Router settings). Generated config/data/logs live under the
  user's app-data directory, not the install directory.
- **External mode:** WISP connects to the SAM host/port the user explicitly configured and never
  starts, stops, or kills that router. Loopback is allowed by default; non-loopback hosts require
  explicit opt-in (`allow_remote_sam` / `I2PCHAT_ALLOW_REMOTE_SAM=1`) because SAM is plaintext and
  remote SAM exposes session traffic and destination/control data to the network path.
- WISP never silently switches from a failed bundled router to an external one; failure is surfaced
  with diagnostics.

## Keys, profiles, and local data

- Profile Destination private keys, signing keys, trust pins, contacts, history, and backups reside
  under the per-user app-data directory (`%APPDATA%\WISP`, `~/Library/Application Support/WISP`,
  `~/.wisp`, or `WISP_APP_DATA_DIR`). They are never written into the installation directory.
- The OS keyring may store profile secrets under the compatibility service name `i2pchat` so
  existing keyring entries continue to work.
- On POSIX, WISP creates its app-data and router runtime directories with `0700` and tightens
  router config/log/state files to `0600` where supported. Windows relies on per-user ACLs under
  `%APPDATA%`.
- Profile/backup formats retain the historical `i2pchat` naming so existing encrypted backups import
  unchanged. Backups are password-protected and should be handled as sensitive.
- Legacy app-data migration preserves existing files and does not overwrite newer WISP data.
- Do not post `.dat` profile files, private keys, or router logs containing sensitive metadata in
  public issue reports.

## Router binaries and integrity

- WISP refuses to download or install router binaries at runtime.
- Before launching a bundled i2pd, `BundledI2pdManager` verifies its SHA-256 against a
  `<binary>.sha256` sidecar or the shipped `vendor/i2pd/i2pd.sha256` manifest. A mismatch aborts
  launch with an integrity error. If no pinned digest is present, integrity relies on the signed
  release archive as a whole.
- Packaged builds include `vendor/i2pd/i2pd.sha256` and `vendor/i2pd/LICENSE` (plus
  `THIRD_PARTY_NOTICES.md`, `LICENSE`, `AUTHORS`, `VERSION`, `CHANGELOG.md`).
- Managed process identification is scoped to WISP's runtime config/data/pid paths; cleanup never
  kills unrelated or external i2pd processes.

## Release and update supply chain

- Release scripts produce `SHA256SUMS` and a detached GPG signature `SHA256SUMS.asc`. CI can
  enforce signing with `I2PCHAT_REQUIRE_GPG=1`.
- The update checker only reads release metadata from `papanya02/wisp`; it does not silently
  download or execute installers. Users must verify checksums/signatures before running packages.
- Source/build dependencies are pinned by `uv.lock`; the security workflow audits exported
  dependencies with `pip-audit` and secret scanning uses gitleaks in CI.
- The repository retains upstream licensing/notices; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Protocol and crypto notes

- WISP retains the upstream vNext protocol: signed handshake, TOFU signing-key pinning, HKDF-derived
  directional session keys, encrypted frames with sequence/MAC protection, and optional BlindBox
  offline delivery.
- Payload padding is `balanced` by default; `I2PCHAT_PADDING_PROFILE=off` disables it at the cost of
  more length metadata leakage.
- Metadata such as connection timing and frame sizes is still partially observable on the I2P
  network; I2P provides network-level anonymity, not endpoint compromise protection.

## Reporting

Please report suspected vulnerabilities privately to the repository maintainers rather than
opening a public issue with exploit details. Include affected version/commit, platform, and
minimal reproduction without live private keys or peer addresses.
