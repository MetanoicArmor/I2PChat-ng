"""Opt-in smoke test against the real bundled i2pd binary.

This test is skipped unless ``WISP_RUN_REAL_I2PD_SMOKE=1``. It launches the
vendored router through :class:`BundledI2pdManager` in an isolated temporary
WISP app-data directory, verifies the pinned checksum and SAM readiness, then
stops the managed process and checks cleanup. It proves local process
lifecycle and SAM HELLO only, not I2P tunnel or peer connectivity.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from i2pchat.router.bundled_i2pd import (
    BundledI2pdManager,
    resolve_bundled_i2pd_binary,
    verify_bundled_i2pd_integrity,
)
from i2pchat.router.runtime import probe_sam_hello
from i2pchat.router.settings import RouterSettings


_RUN_REAL_SMOKE = os.environ.get("WISP_RUN_REAL_I2PD_SMOKE", "").strip() == "1"


@unittest.skipUnless(
    _RUN_REAL_SMOKE,
    "set WISP_RUN_REAL_I2PD_SMOKE=1 to launch the real bundled i2pd router",
)
class RealBundledI2pdSmokeTests(unittest.TestCase):
    def test_bundled_router_start_sam_ready_and_cleanup(self) -> None:
        binary = resolve_bundled_i2pd_binary()
        if not binary:
            self.skipTest("bundled i2pd binary is not present for this platform")
        self.assertTrue(Path(binary).is_file(), binary)
        # Must not raise: the repository ships vendor/i2pd/i2pd.sha256 and
        # every staged binary has a pinned digest there.
        verify_bundled_i2pd_integrity(binary)

        old_disable = os.environ.pop("I2PCHAT_DISABLE_BUNDLED_I2PD", None)

        async def _run(data_root: str) -> None:
            manager = BundledI2pdManager(RouterSettings())
            try:
                sam = await manager.start()
                self.assertTrue(manager.is_running())
                self.assertEqual(manager.sam_address(), sam)
                await probe_sam_hello(sam[0], sam[1], timeout=5.0)

                runtime_data = Path(manager.data_dir()).resolve()
                self.assertTrue(
                    str(runtime_data).startswith(str(Path(data_root).resolve())),
                    runtime_data,
                )
                self.assertTrue(Path(manager.log_path()).is_file())

                # A second start() must reuse the live managed router.
                self.assertEqual(await manager.start(), sam)
            finally:
                await manager.stop()

            self.assertFalse(manager.is_running())
            self.assertIsNone(manager._managed_pid)
            runtime_root = Path(data_root) / "router"
            self.assertFalse((runtime_root / "managed-process.json").exists())
            self.assertFalse((runtime_root / "i2pd.pid").exists())

        with tempfile.TemporaryDirectory(prefix="wisp-real-i2pd-") as td:
            try:
                with mock.patch.dict(os.environ, {"WISP_APP_DATA_DIR": td}, clear=False):
                    asyncio.run(_run(td))
            finally:
                if old_disable is not None:
                    os.environ["I2PCHAT_DISABLE_BUNDLED_I2PD"] = old_disable


if __name__ == "__main__":
    unittest.main()
