"""Shared chat clip playback + mini dock state (Qt GUI)."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from PyQt6 import QtCore, QtMultimedia

logger = logging.getLogger(__name__)

_SKIP_MS = 10_000
_AUDIO_EXTS = {".ogg", ".opus", ".mp3", ".m4a", ".wav", ".flac", ".aac", ".oga"}


def is_chat_audio_path(path: str) -> bool:
    if not path:
        return False
    return Path(path).suffix.lower() in _AUDIO_EXTS


class ChatAudioPlayback(QtCore.QObject):
    """One active inline/chat audio session; survives QListView scroll."""

    stateChanged = QtCore.pyqtSignal()

    def __init__(self, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._player: Optional[QtMultimedia.QMediaPlayer] = None
        self._audio_out: Optional[QtMultimedia.QAudioOutput] = None
        self._pinned: Optional[Path] = None
        self._pin_dir: Optional[Path] = None
        self._path = ""
        self._title = ""
        self._session_key = ""
        self._playing = False
        self._loading = False
        self._failed = False
        self._duration_ms = 0
        self._position_ms = 0
        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(200)
        self._tick.timeout.connect(self._on_tick)
        self._ensure_player()

    def _ensure_player(self) -> bool:
        if self._player is not None:
            return True
        try:
            self._player = QtMultimedia.QMediaPlayer(self)
            self._audio_out = QtMultimedia.QAudioOutput(self)
            self._player.setAudioOutput(self._audio_out)
            self._player.playbackStateChanged.connect(self._on_playback_state)
            self._player.errorOccurred.connect(self._on_error)
            self._player.durationChanged.connect(self._on_duration)
            self._player.positionChanged.connect(self._on_position)
            return True
        except Exception:
            logger.debug("QMediaPlayer unavailable", exc_info=True)
            return False

    def show_dock(self) -> bool:
        # Voice notes draw their own play button inside the bubble.
        name = os.path.basename(self._path or "")
        if name.lower().startswith("voice-") and name.lower().endswith(
            (".ogg", ".opus", ".oga")
        ):
            return False
        return bool(self._session_key and (self._playing or self._loading or self._duration_ms > 0))

    @property
    def title(self) -> str:
        return self._title

    @property
    def position_ms(self) -> int:
        return self._position_ms

    @property
    def duration_ms(self) -> int:
        return self._duration_ms

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def loading(self) -> bool:
        return self._loading

    def matches(self, session_key: str) -> bool:
        return session_key and session_key == self._session_key

    def toggle(self, *, session_key: str, title: str, path: str) -> None:
        if not path or not is_chat_audio_path(path):
            return
        if not self._ensure_player():
            self._failed = True
            self.stateChanged.emit()
            return
        if self._session_key == session_key and self._playing:
            self.pause()
            return
        if self._session_key == session_key and not self._playing:
            self.play()
            return
        self._load(session_key=session_key, title=title, path=path)
        self.play()

    def play(self) -> None:
        if self._player is None:
            return
        self._player.play()
        self._playing = True
        self._tick.start()
        self.stateChanged.emit()

    def pause(self) -> None:
        if self._player is None:
            return
        self._player.pause()
        self._playing = False
        self._tick.stop()
        self.stateChanged.emit()

    def stop(self) -> None:
        if self._player is not None:
            self._player.stop()
        self._tick.stop()
        self._release_pin()
        self._path = ""
        self._title = ""
        self._session_key = ""
        self._playing = False
        self._loading = False
        self._duration_ms = 0
        self._position_ms = 0
        self.stateChanged.emit()

    def seek_to(self, ms: int) -> None:
        if self._player is None or self._duration_ms <= 0:
            return
        pos = max(0, min(int(ms), self._duration_ms))
        self._player.setPosition(pos)
        self._position_ms = pos
        self.stateChanged.emit()

    def skip(self, delta_ms: int) -> None:
        self.seek_to(self._position_ms + int(delta_ms))

    def skip_back(self) -> None:
        self.skip(-_SKIP_MS)

    def skip_forward(self) -> None:
        self.skip(_SKIP_MS)

    def consume_failure(self) -> bool:
        if not self._failed:
            return False
        self._failed = False
        return True

    def _load(self, *, session_key: str, title: str, path: str) -> None:
        self._loading = True
        self.stateChanged.emit()
        self._session_key = session_key
        play_path = self._pin(Path(path), session_key)
        self._path = play_path
        self._title = title or Path(path).name
        assert self._player is not None
        self._player.setSource(QtCore.QUrl.fromLocalFile(play_path))
        self._loading = False
        self.stateChanged.emit()

    def _pin(self, src: Path, session_key: str) -> str:
        del session_key
        if not src.is_file():
            return str(src)
        self._release_pin()
        pin_dir = Path(tempfile.mkdtemp(prefix="i2pchat-playback-"))
        try:
            os.chmod(pin_dir, 0o700)
            suffix = src.suffix.lower() if src.suffix.lower() in _AUDIO_EXTS else ".bin"
            dest = pin_dir / f"clip{suffix}"
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            try:
                with open(src, "rb") as inp, os.fdopen(fd, "wb") as out:
                    fd = -1
                    shutil.copyfileobj(inp, out)
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError:
            shutil.rmtree(pin_dir, ignore_errors=True)
            raise
        self._pin_dir = pin_dir
        self._pinned = dest
        return str(dest)

    def _release_pin(self) -> None:
        pin_dir = self._pin_dir
        self._pinned = None
        self._pin_dir = None
        if pin_dir is None:
            return
        shutil.rmtree(pin_dir, ignore_errors=True)

    def _on_playback_state(self, state: QtMultimedia.QMediaPlayer.PlaybackState) -> None:
        self._playing = state == QtMultimedia.QMediaPlayer.PlaybackState.PlayingState
        if state == QtMultimedia.QMediaPlayer.PlaybackState.StoppedState and self._position_ms >= max(
            0, self._duration_ms - 250
        ):
            self.stop()
        self.stateChanged.emit()

    def _on_error(self, *_args) -> None:
        self._failed = True
        self._loading = False
        self._playing = False
        self.stateChanged.emit()

    def _on_duration(self, ms: int) -> None:
        self._duration_ms = max(0, int(ms))
        self.stateChanged.emit()

    def _on_position(self, ms: int) -> None:
        self._position_ms = max(0, int(ms))
        self.stateChanged.emit()

    def _on_tick(self) -> None:
        if self._player is not None:
            self._position_ms = max(0, int(self._player.position()))
        self.stateChanged.emit()