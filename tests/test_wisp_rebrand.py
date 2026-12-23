"""WISP identity, app-data migration, router defaults and watchdog tests."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from i2pchat import branding
from i2pchat.core.i2p_chat_core import (
    get_profiles_dir,
    migrate_legacy_app_data_dir,
)
from i2pchat.router.bundled_i2pd import BundledI2pdManager
from i2pchat.router.settings import RouterSettings


class WispBrandingTests(unittest.TestCase):
    def test_identity_constants(self) -> None:
        self.assertEqual(branding.APP_NAME, "WISP")
        self.assertEqual(branding.APP_DATA_DIR_NAME, "WISP")
        self.assertEqual(branding.APP_DATA_DIR_ENV, "WISP_APP_DATA_DIR")
        self.assertEqual(branding.MACOS_BUNDLE_ID, "org.wisp.messenger")
        # Keyring service name stays compatible with existing profiles.
        self.assertEqual(branding.KEYRING_SERVICE, "i2pchat")

    def test_router_settings_wisp_defaults(self) -> None:
        settings = RouterSettings()
        self.assertEqual(settings.backend, "bundled")
        self.assertTrue(settings.bundled_auto_start)
        self.assertEqual(settings.bundled_sam_host, "127.0.0.1")
        self.assertEqual(settings.bundled_sam_port, 7656)
        self.assertEqual(settings.system_sam_host, "127.0.0.1")
        self.assertEqual(settings.system_sam_port, 7656)
        self.assertEqual(settings.system_sam_timeout, 45.0)


class AppDataMigrationTests(unittest.TestCase):
    def test_atomic_move_when_new_root_absent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            legacy = Path(td) / ".i2pchat"
            new = Path(td) / ".wisp"
            (legacy / "profiles" / "default").mkdir(parents=True)
            (legacy / "profiles" / "default" / "identity.dat").write_bytes(b"secret")
            (legacy / "ui_prefs.json").write_text('{"theme":"x"}', encoding="utf-8")

            self.assertTrue(migrate_legacy_app_data_dir(str(new), str(legacy)))
            self.assertFalse(legacy.exists())
            self.assertEqual(
                (new / "profiles" / "default" / "identity.dat").read_bytes(),
                b"secret",
            )
            self.assertTrue((new / "ui_prefs.json").is_file())

    def test_merge_preserves_existing_and_copies_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            legacy = Path(td) / "I2PChat"
            new = Path(td) / "WISP"
            (legacy / "profiles" / "old").mkdir(parents=True)
            (legacy / "profiles" / "old" / "history.json").write_text(
                "old-history", encoding="utf-8"
            )
            (legacy / "gui.json").write_text("legacy-gui", encoding="utf-8")
            (new / "profiles" / "new").mkdir(parents=True)
            (new / "gui.json").write_text("new-gui", encoding="utf-8")

            self.assertTrue(migrate_legacy_app_data_dir(str(new), str(legacy)))
            # Existing WISP data wins; missing legacy data is copied.
            self.assertEqual((new / "gui.json").read_text(encoding="utf-8"), "new-gui")
            self.assertEqual(
                (new / "profiles" / "old" / "history.json").read_text(encoding="utf-8"),
                "old-history",
            )
            # Legacy root remains as a read-only fallback after a merge.
            self.assertTrue(legacy.is_dir())

    def test_same_or_missing_legacy_root_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "WISP"
            self.assertFalse(migrate_legacy_app_data_dir(str(root), str(root)))
            self.assertFalse(
                migrate_legacy_app_data_dir(str(root), str(Path(td) / "missing"))
            )

    def test_profiles_dir_honors_wisp_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "custom-wisp-data"
            env = {"WISP_APP_DATA_DIR": str(target)}
            with mock.patch.dict(os.environ, env, clear=False):
                self.assertEqual(get_profiles_dir(), os.path.abspath(str(target)))
            self.assertTrue(target.is_dir())


class BundledWatchdogTests(unittest.TestCase):
    def test_watchdog_restarts_crashed_child_and_reports(self) -> None:
        async def _run() -> None:
            manager = BundledI2pdManager(RouterSettings())
            events: list[str] = []
            starts: list[int] = []

            class _FakeProc:
                def __init__(self, returncode: int | None) -> None:
                    self.returncode = returncode

            manager._proc = _FakeProc(1)

            async def _fake_stop_process() -> None:
                manager._proc = None

            async def _fake_start() -> tuple[str, int]:
                starts.append(1)
                manager._proc = _FakeProc(None)
                return ("127.0.0.1", 7656)

            manager._stop_process = _fake_stop_process  # type: ignore[method-assign]
            manager.start = _fake_start  # type: ignore[method-assign]

            manager.start_watchdog(
                interval=0.05,
                max_restarts=2,
                restart_backoff=0.05,
                on_event=events.append,
            )
            await asyncio.sleep(0.2)
            await manager.stop()
            self.assertEqual(len(starts), 1)
            self.assertTrue(any("restarting (1/2)" in e for e in events), events)
            self.assertTrue(any("restarted" in e for e in events), events)
            self.assertIsNone(manager._watch_task)

        asyncio.run(_run())

    def test_watchdog_stops_after_max_restarts(self) -> None:
        async def _run() -> None:
            manager = BundledI2pdManager(RouterSettings())
            events: list[str] = []
            attempts = {"count": 0}

            class _FakeProc:
                returncode = 1

            manager._proc = _FakeProc()

            async def _fake_stop_process() -> None:
                return None

            async def _fake_start() -> tuple[str, int]:
                attempts["count"] += 1
                # Immediately crashed again.
                manager._proc = _FakeProc()
                return ("127.0.0.1", 7656)

            manager._stop_process = _fake_stop_process  # type: ignore[method-assign]
            manager.start = _fake_start  # type: ignore[method-assign]

            manager.start_watchdog(
                interval=0.05,
                max_restarts=1,
                restart_backoff=0.05,
                on_event=events.append,
            )
            await asyncio.sleep(0.7)
            task = manager._watch_task
            if task is not None:
                await asyncio.wait_for(task, timeout=1.0)
            self.assertEqual(attempts["count"], 1)
            self.assertTrue(any("restart limit reached" in e for e in events), events)

        asyncio.run(_run())


class GuiRouterFallbackTests(unittest.TestCase):
    def test_bundled_failure_does_not_switch_to_system_sam(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from i2pchat.gui import main_qt
        except Exception as exc:  # pragma: no cover - optional PyQt6
            raise unittest.SkipTest(f"PyQt6 unavailable: {exc}")

        class _FailingManager:
            def __init__(self, settings: RouterSettings) -> None:
                self.settings = settings
                self.stops = 0

            async def start(self) -> tuple[str, int]:
                raise OSError("i2pd exited before SAM was ready")

            async def stop(self) -> None:
                self.stops += 1

        created: list[_FailingManager] = []

        def _factory(settings: RouterSettings) -> _FailingManager:
            manager = _FailingManager(settings)
            created.append(manager)
            return manager

        window = main_qt.ChatWindow.__new__(main_qt.ChatWindow)
        window._router_settings = RouterSettings(
            backend="bundled", bundled_auto_start=True
        )
        window._bundled_router_manager = None
        window._active_http_proxy_address = ("127.0.0.1", 14444)

        fallback_called = {"count": 0}

        async def _fake_wait(*args, **kwargs):
            fallback_called["count"] += 1

        with mock.patch.object(main_qt, "save_router_settings", lambda s: None), \
                mock.patch.object(main_qt, "BundledI2pdManager", _factory), \
                mock.patch.object(main_qt, "wait_for_sam_ready", _fake_wait):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(window._ensure_router_backend_ready())

        self.assertIn("Built-in i2pd router failed to start", str(ctx.exception))
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].stops, 1)
        self.assertIsNone(window._bundled_router_manager)
        self.assertIsNone(window._active_http_proxy_address)
        self.assertEqual(fallback_called["count"], 0)

    def test_system_backend_uses_configured_timeout(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from i2pchat.gui import main_qt
        except Exception as exc:  # pragma: no cover - optional PyQt6
            raise unittest.SkipTest(f"PyQt6 unavailable: {exc}")

        window = main_qt.ChatWindow.__new__(main_qt.ChatWindow)
        window._router_settings = RouterSettings(
            backend="system",
            system_sam_host="127.0.0.1",
            system_sam_port=17656,
            system_sam_timeout=12.5,
        )
        seen: list[float] = []

        async def _fake_wait(host: str, port: int, *, timeout: float = 0.0) -> None:
            seen.append(timeout)

        with mock.patch.object(main_qt, "save_router_settings", lambda s: None), \
                mock.patch.object(main_qt, "is_tcp_open", lambda h, p: True), \
                mock.patch.object(main_qt, "wait_for_sam_ready", _fake_wait):
            sam = asyncio.run(window._ensure_router_backend_ready())

        self.assertEqual(sam, ("127.0.0.1", 17656))
        self.assertEqual(seen, [12.5])


class WispAssetsAndPackagingTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_required_top_level_docs_exist(self) -> None:
        for name in (
            "README.md",
            "ARCHITECTURE.md",
            "I2P_INTEGRATION.md",
            "ROUTER_MANAGEMENT.md",
            "BUILD.md",
            "INSTALLATION.md",
            "TESTING.md",
            "SECURITY.md",
            "THIRD_PARTY_NOTICES.md",
            "CHANGELOG.md",
        ):
            path = self.ROOT / name
            self.assertTrue(path.is_file(), name)
            self.assertGreater(path.stat().st_size, 0, name)

    def test_wisp_brand_assets_exist_with_expected_headers(self) -> None:
        for rel, expected_size in (
            ("icon.png", (1024, 1024)),
            ("image.png", (1024, 1024)),
            ("assets/wisp_logo.png", (256, 256)),
        ):
            data = (self.ROOT / rel).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", rel)
            width = int.from_bytes(data[16:20], "big")
            height = int.from_bytes(data[20:24], "big")
            self.assertEqual((width, height), expected_size, rel)
        ico = (self.ROOT / "wisp.ico").read_bytes()
        self.assertEqual(ico[:4], b"\x00\x00\x01\x00", "wisp.ico")
        self.assertGreater(int.from_bytes(ico[4:6], "little"), 0, "wisp.ico")
        icns = (self.ROOT / "WISP.icns").read_bytes()
        self.assertEqual(icns[:4], b"icns", "WISP.icns")
        for old in ("i2pchat.ico", "I2PChat.icns", "I2PChat.spec", "I2PChat-tui.spec"):
            self.assertFalse((self.ROOT / old).exists(), old)

    def test_pyinstaller_specs_embed_wisp_assets_and_notices(self) -> None:
        required_data = (
            "VERSION",
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
            "AUTHORS",
            "CHANGELOG.md",
            "icon.png",
            "vendor/i2pd/i2pd.sha256",
            "vendor/i2pd/LICENSE",
        )
        for name in ("WISP.spec", "WISP-tui.spec"):
            text = (self.ROOT / name).read_text(encoding="utf-8")
            compile(text, name, "exec")
            for marker in required_data:
                self.assertIn(marker, text, f"{name}: {marker}")
            self.assertIn("'WISP", text, name)

    def test_vendor_i2pd_license_and_checksum_manifest_present(self) -> None:
        license_path = self.ROOT / "vendor" / "i2pd" / "LICENSE"
        self.assertTrue(license_path.is_file())
        license_text = license_path.read_text(encoding="utf-8")
        self.assertIn("PurpleI2P", license_text)
        self.assertIn("Redistribution and use in source and binary forms", license_text)
        manifest = (self.ROOT / "vendor" / "i2pd" / "i2pd.sha256").read_text(
            encoding="utf-8"
        )
        expected = "3bfac576443ea76586c2ab3d688cba98edaaacaaaabd72308c058249f10c493e  windows-x64/i2pd.exe"
        self.assertIn(expected, manifest)
        for platform_binary in (
            "darwin-arm64/i2pd",
            "darwin-x64/i2pd",
            "linux-aarch64/i2pd",
            "linux-x86_64/i2pd",
            "windows-x64/i2pd.exe",
        ):
            self.assertIn(platform_binary, manifest)
            self.assertTrue((self.ROOT / "vendor" / "i2pd" / platform_binary).is_file())


if __name__ == "__main__":
    unittest.main()
