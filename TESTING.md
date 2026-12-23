# Testing WISP

WISP keeps the upstream I2PChat-ng Python test suite and adds focused tests for the WISP rebrand,
app-data migration, router defaults, watchdog lifecycle, and removal of silent router fallback.

## Test categories

### Mocked / deterministic tests (default)

Most tests in `tests/` are unit/integration tests with fake SAM endpoints, fake subprocesses, or
temporary directories. They do not require a running I2P router, network access, or a display
server.

Key suites:

- `tests/test_wisp_rebrand.py` — branding constants (`WISP`, `org.wisp.messenger`, legacy keyring
  service `i2pchat`), legacy app-data migration (move/merge/no-op, `WISP_APP_DATA_DIR`), bundled
  i2pd watchdog restart/backoff/limit, GUI no-silent-fallback and external SAM timeout wiring.
- `tests/test_router_settings.py` — default bundled backend/ports, timeout normalization, explicit
  external backend settings, build-level disable behavior.
- `tests/test_tui_router_defaults.py` — TUI defaults, router status wording, timeout field.
- `tests/test_release_index.py` — `papanya02/wisp` release parsing, `WISP-*` artifact prefixes, and
  legacy `I2PChat-*` compatibility.
- `tests/test_bundled_i2pd_config.py`, `tests/test_sam_internal.py`, and the broader `tests/`
  suite cover protocol, crypto, BlindBox, groups, storage, GUI/TUI helpers, and security policy
  checks (including `tests/test_audit_remediation.py`).

Run the full suite (offscreen Qt on headless machines):

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONIOENCODING = "utf-8"
python -m pytest -q
```

or with `uv`:

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q
```

Targeted example:

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q tests/test_wisp_rebrand.py tests/test_router_settings.py tests/test_tui_router_defaults.py tests/test_release_index.py tests/test_audit_remediation.py
```

### Real bundled i2pd smoke test (Windows, opt-in)

A real smoke test launches the actual bundled `vendor/i2pd/windows-x64/i2pd.exe` through
`BundledI2pdManager` (not a mocked process), checks the pinned SHA-256, waits for SAM readiness,
verifies the managed process is running, then stops it and verifies cleanup. It is intentionally
opt-in so normal unit runs stay fast and offline-safe:

```powershell
$env:WISP_RUN_REAL_I2PD_SMOKE = "1"
python -m pytest -q tests/test_real_bundled_i2pd_smoke.py -s
```

The test is intentionally opt-in because it launches a real local router. The same check can also
be run manually with `BundledI2pdManager` against a temporary `WISP_APP_DATA_DIR`; see
[ROUTER_MANAGEMENT.md](ROUTER_MANAGEMENT.md).

Notes:

- Running the real router may require loopback port availability (`7656`, `14444`, `14447`,
  `17070` by default) and may take tens of seconds for SAM startup/router bootstrap. Without
  internet access i2pd can still start and expose local SAM; tunnel readiness to peers may stay
  pending.
- **Mocked tests do not prove real router/network behavior.** Conversely, this smoke test proves
  local process lifecycle/SAM readiness only; it does not prove peer-to-peer tunnel connectivity.

## Environment-related expected failures

On the Windows development machine used for this change, the full upstream suite baseline before
WISP edits had **9 pre-existing failures** caused by Windows environment constraints:

- POSIX permission-bit assertions (`0o700`/`0o600`) on NTFS;
- symlink creation privileges not enabled;
- `NamedTemporaryFile` locking behavior (`PermissionError`);
- one Qt drop-event helper test (`tests/test_gui_unread_smoke.py::test_message_input_drop_local_file_routes_to_sender`).

These failures are unrelated to the WISP changes; compare against the baseline when evaluating
Windows test runs. CI on Linux is the authoritative platform for POSIX permission/symlink tests.

## What was actually verified

The final implementation report records exact commands and counts from this environment, including
targeted WISP tests, the full pytest run, and the real Windows bundled-i2pd smoke result. Desktop
PyInstaller builds, Android Gradle/APK builds, and on-device Android tests were not executable in
this environment because the required toolchains/devices were absent; do not treat unexecuted
targets as verified.
