"""
Ensure real Pillow is in sys.modules before unittest-style tests that stub PIL.

Several tests use ``if "PIL" not in sys.modules:`` to inject a minimal fake for
environments without Pillow. In a full pytest run that made ``PIL`` a stub
without ``Image.new``, breaking image validation tests that need the real library.
"""

from __future__ import annotations

from pathlib import Path

import pytest

try:
    import PIL.Image  # noqa: F401
except ImportError:
    pass


_GUI_TEST_MARKERS = (
    "test_gui",
    "test_compose_shortcuts",
    "test_popup_geometry_profile_combo",
)


def _is_gui_test_path(path: Path) -> bool:
    name = path.name
    return any(name.startswith(m) or m in name for m in _GUI_TEST_MARKERS)


@pytest.fixture(autouse=True)
def _dispose_abandoned_chat_windows(request: pytest.FixtureRequest):
    """Release QApplication hooks from ChatWindow instances after each GUI test.

    Creating ChatWindow installs an app event filter and connects
    applicationStateChanged. Tests skip closeEvent (async shutdown), so without
    this cleanup the next window's setStyleSheet can SIGSEGV on Linux CI.
    """
    path = Path(str(getattr(request.node, "path", "") or request.node.fspath))
    if not _is_gui_test_path(path):
        yield
        return

    try:
        from PyQt6.QtWidgets import QApplication
        from i2pchat.gui.main_qt import ChatWindow
    except Exception:
        yield
        return

    live: list[object] = []
    orig_init = ChatWindow.__init__

    def tracking_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        live.append(self)

    ChatWindow.__init__ = tracking_init  # type: ignore[method-assign]
    try:
        yield
    finally:
        ChatWindow.__init__ = orig_init  # type: ignore[method-assign]
        app = QApplication.instance()
        for window in live:
            try:
                release = getattr(window, "release_application_hooks", None)
                if callable(release):
                    release()
                hide = getattr(window, "hide", None)
                if callable(hide):
                    hide()
                set_parent = getattr(window, "setParent", None)
                if callable(set_parent):
                    set_parent(None)
                delete_later = getattr(window, "deleteLater", None)
                if callable(delete_later):
                    delete_later()
            except RuntimeError:
                pass
        if app is not None:
            app.processEvents()
