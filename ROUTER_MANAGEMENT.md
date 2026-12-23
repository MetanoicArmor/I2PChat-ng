# Router management

WISP's integrated router lifecycle is implemented in `i2pchat/router/bundled_i2pd.py` and
configured by `i2pchat/router/settings.py`. External routers are never managed.

## Discovery and binary resolution

`resolve_bundled_i2pd_binary()` checks, in order:

1. repository path `vendor/i2pd/<platform>/i2pd[.exe]` relative to the package;
2. frozen bundle `sys._MEIPASS/vendor/i2pd/<platform>/...`;
3. frozen executable directory `vendor/i2pd/<platform>/...`.

Platforms: `windows-x64`, `linux-x86_64`, `linux-aarch64`, `darwin-x64`, `darwin-arm64`.
Linux shared libraries (`*.so*`) and macOS `*.dylib` are loaded from the same directory.

Before launch, `verify_bundled_i2pd_integrity()` computes SHA-256 and compares it with:

- `<binary>.sha256` sidecar (bare digest or `<digest>  <filename>`), or
- `vendor/i2pd/i2pd.sha256` manifest (`<digest>  <platform>/<binary>`).

A mismatch refuses to launch (`RuntimeError`). If no pinned digest ships, verification is a no-op
and integrity rests on the signed release archive.

## Runtime directories and files

All runtime state lives under `<app-data>/router/` (e.g. `~/.wisp/router`, `%APPDATA%\WISP\router`):

- `i2pd.conf` — generated loopback-only config (SAM, HTTP proxy, SOCKS proxy, control HTTP, log);
- `tunnels.conf` — generated client tunnel config (empty by default);
- `data/` — i2pd netDb and router data;
- `router.log` — i2pd log (rotated aside on restart so stale errors do not confuse diagnostics);
- `i2pd.pid` — pidfile;
- `managed-process.json` — owner/managed PID state for adoption and cleanup.

POSIX directories use `0700`; config/log/state files are tightened to `0600` where possible.
Windows cleanup uses process discovery restricted to this runtime's command line/config/data paths;
it never kills arbitrary i2pd processes.

## Lifecycle

### Start (`BundledI2pdManager.start()`)

1. If a child or managed PID is already alive, return the existing SAM address (no duplicate
   instance).
2. Resolve and verify the binary.
3. Check for an existing runtime matching this installation's state/pidfile/config and adopt it
   when safe.
4. Build runtime paths, write config, rotate log, spawn i2pd (`CREATE_NO_WINDOW` on Windows).
5. Wait up to 60 s for SAM HELLO. On failure call `stop()` and re-raise with log-derived
   diagnosis/advice.
6. Record managed/launch PIDs, state JSON, and parent-exit cleanup helpers.
7. Return the SAM `(host, port)`.

No duplicate instance: a second `start()` on the same manager returns the current address; config
and pid/state checks prevent launching a second managed i2pd for the same runtime, and unrelated
external i2pd processes are ignored.

### Monitor and restart

After a successful start, GUI/TUI call `manager.start_watchdog(...)`:

- default poll interval 2 s, max restarts 3, backoff 1 s (exponential, capped 8 s);
- detects child exit (`proc.returncode != None`) or managed PID death;
- emits events to logs/UI (`on_event` callback);
- restarts via the same manager, re-waiting for SAM;
- stops after the restart limit with a clear message ("automatic restart limit reached").

The watchdog only monitors the manager's own child/runtime. It never touches an external router.

### Stop (`BundledI2pdManager.stop()`)

1. Cancel and await the watchdog (if any).
2. Terminate the managed runtime:
   - Windows: enumerate and stop only processes matching this runtime's config/data/pid, with
     fallback delayed cleanup if termination is still pending;
   - POSIX: signal managed/launch PID, escalating INT → TERM → KILL with timeouts.
3. Close log handle, remove runtime state when stopped; if termination is delayed, persist state
   for later cleanup.

Graceful app shutdown calls `stop()`. Parent-exit helpers (Unix reaper subprocess, Windows
detached cleanup) stop orphaned bundled i2pd if the GUI/TUI is killed unexpectedly.

## Integration in UI

- **GUI** (`main_qt.py`): `_ensure_router_backend_ready()` handles bundled/external modes. On
  bundled start failure it stops the manager, clears `_active_http_proxy_address`, and raises
  `RuntimeError("Built-in i2pd router failed to start: ...")` for a visible error dialog/message.
  There is no silent fallback to system SAM. Watchdog events are routed to `handle_system`.
- **TUI** (`chat_python.py`): router screen exposes bundled/external backend, external host/port/
  timeout; status line reports selected/starting/ready/failed states truthfully, including
  `bundled i2pd selected (not started yet)` before startup.
- Both frontends persist settings in `<data>/router_prefs.json` via `save_router_settings`.

## Failure behavior and diagnostics

- Missing bundled binary: clear error; does not attempt runtime download.
- Checksum mismatch: refuses launch with integrity error.
- i2pd exits before SAM ready: log tail diagnosis is included; manager cleaned up.
- SAM timeout: timeout error with last SAM error and log advice.
- Port conflicts: log-derived diagnosis (e.g. address in use); user can change ports in settings.
- External router unreachable: reports SAM unreachable at configured address after configured
  timeout; does not start a bundled router instead.
- Repeated crashes: watchdog restarts up to limit, then stops and reports.

## External router guarantees

- WISP never launches, stops, kills, reconfigures, or writes into an external router's files.
- WISP never adopts an external router as its managed child.
- Remote/LAN SAM requires explicit opt-in (`allow_remote_sam` or `I2PCHAT_ALLOW_REMOTE_SAM=1`).
