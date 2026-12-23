# I2P integration

WISP is an I2P-only messenger. All peer traffic goes through an I2P router's SAM bridge; there is
no clearnet or Tor fallback, and WISP does not download or install router binaries at runtime.

## SAM bridge

WISP implements SAM in-tree under `i2pchat/sam/` (not PyPI `i2plib`). It opens a control
connection to SAM, sends HELLO, creates a session for the local Destination, and opens/accepts
streams. Default endpoints:

| Purpose | Default | Config |
|---------|---------|--------|
| Bundled i2pd SAM | `127.0.0.1:7656` | `bundled_sam_host` (loopback-only) / `bundled_sam_port` |
| External SAM | `127.0.0.1:7656` | `system_sam_host` / `system_sam_port` |
| Bundled HTTP proxy | `127.0.0.1:14444` | `bundled_http_proxy_port` |
| Bundled SOCKS proxy | `127.0.0.1:14447` | `bundled_socks_proxy_port` |
| Bundled control HTTP | `127.0.0.1:17070` | `bundled_control_http_port` |

Readiness is probed by TCP connect plus SAM `HELLO` (`wait_for_sam_ready`). Bundled startup waits
up to 60 s for SAM; external readiness uses `system_sam_timeout` (default 45 s, bounded 1–300 s).

## Modes

### Integrated bundled i2pd (default)

`RouterSettings` defaults: `backend="bundled"`, `bundled_auto_start=True`,
`bundled_sam_host="127.0.0.1"`, `bundled_sam_port=7656`, `system_sam_timeout=45.0`.

On startup WISP:

1. chooses the bundled binary for the platform (`vendor/i2pd/<platform>/i2pd[.exe]`, or frozen
   bundle equivalents);
2. verifies its SHA-256 when a pinned sidecar or `vendor/i2pd/i2pd.sha256` manifest is shipped
   (mismatch aborts launch with an integrity error);
3. builds a runtime directory under `<app-data>/router/` with `i2pd.conf`, `tunnels.conf`,
   data directory, pidfile, log, and `managed-process.json`;
4. starts i2pd with loopback-only SAM/HTTP/SOCKS/control listeners;
5. waits for SAM readiness, then marks the router state ready;
6. starts a crash watchdog after successful start (bounded restarts, default max 3, exponential
   backoff capped at 8 s).

If bundled startup fails, WISP stops the attempted runtime, clears manager state, and raises a
clear error ("Built-in i2pd router failed to start...") with log guidance. It does **not** switch
to an external SAM router behind the user's back.

### External SAM router (explicit)

Select **External SAM router** in Router settings (GUI/TUI). WISP connects to the configured
host/port, waits for SAM HELLO up to `system_sam_timeout`, and uses that router without managing
or killing it. It does not start, stop, configure, or clean up external router processes or files.

Host/port validation:

- loopback (`127.0.0.1`, `::1`, `localhost`) is allowed by default;
- non-loopback hosts are rejected unless the user explicitly enables "Router on another machine"
  (`allow_remote_sam=True`) or sets `I2PCHAT_ALLOW_REMOTE_SAM=1`;
- SAM is not encrypted, so remote SAM exposes traffic to the network path to that host.

### Build-time router-less builds

Distro/stores may ship builds without an embedded i2pd:

- `I2PCHAT_OMIT_BUNDLED_I2PD=1` during PyInstaller builds omits bundled binaries (e.g. winget
  validation zips);
- packaging can install `/usr/share/i2pchat/system-router-only` (or `/usr/local/share/...`);
- `I2PCHAT_DISABLE_BUNDLED_I2PD=1` also disables the bundled backend.

These are build/distribution choices, not runtime fallbacks: the app then requires an explicitly
configured external SAM router and shows that status. They never silently kill or adopt unrelated
routers.

## Persistent Destination

Each profile has a persistent I2P Destination (public address plus private key material). It is
loaded from the profile's `.dat` file under `profiles/<name>/<name>.dat`; private key storage may
also use the OS keyring under the compatibility service name `i2pchat`. The destination is reused
across restarts, so the `.b32.i2p` address stays stable for a given profile. Signing keys and trust
pins are likewise persisted per profile.

Compatibility:

- app-data root migration from legacy `I2PChat` / `.i2pchat` preserves profiles, keys, history,
  contacts, and backups;
- profile/backup filename formats and keyring service name are unchanged;
- existing I2PChat peers remain compatible because wire markers and framing are unchanged.

## Security boundaries

- Router config files, keys, and logs live in the per-user app-data directory, never in the
  installation directory.
- POSIX data/runtime directories are created with `0700`; router logs/configs are tightened to
  `0600` where supported.
- Keys are not written to application logs. Do not paste profile `.dat` files or logs containing
  sensitive metadata into public bug reports.
- Bundled i2pd binaries carry upstream licenses (GPLv2 for i2pd); see
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
