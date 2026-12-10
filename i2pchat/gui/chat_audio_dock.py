"""Floating mini-player over the chat transcript (Qt)."""

from __future__ import annotations

from typing import Optional

from PyQt6 import QtCore, QtWidgets

from i2pchat.gui.chat_audio_playback import ChatAudioPlayback


def _format_ms(ms: int) -> str:
    total = max(0, int(ms)) // 1000
    m, s = divmod(total, 60)
    return f"{m}:{s:02d}"


class ChatAudioDockWidget(QtWidgets.QFrame):
    def __init__(
        self, playback: ChatAudioPlayback, parent: Optional[QtWidgets.QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ChatAudioDock")
        self._playback = playback
        self.setVisible(False)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        row = QtWidgets.QHBoxLayout()
        self._back_btn = QtWidgets.QToolButton(self)
        self._back_btn.setText("«10")
        self._back_btn.clicked.connect(self._playback.skip_back)
        self._play_btn = QtWidgets.QToolButton(self)
        self._play_btn.setText("▶")
        self._play_btn.clicked.connect(self._toggle_play)
        self._fwd_btn = QtWidgets.QToolButton(self)
        self._fwd_btn.setText("10»")
        self._fwd_btn.clicked.connect(self._playback.skip_forward)
        self._title = QtWidgets.QLabel(self)
        self._title.setWordWrap(False)
        self._close_btn = QtWidgets.QToolButton(self)
        self._close_btn.setText("×")
        self._close_btn.clicked.connect(self._playback.stop)
        row.addWidget(self._back_btn, 0)
        row.addWidget(self._play_btn, 0)
        row.addWidget(self._fwd_btn, 0)
        row.addWidget(self._title, 1)
        row.addWidget(self._close_btn, 0)
        lay.addLayout(row)
        self._time_label = QtWidgets.QLabel(self)
        lay.addWidget(self._time_label)
        self._slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, 1000)
        self._slider.sliderMoved.connect(self._on_slider)
        lay.addWidget(self._slider)
        self._playback.stateChanged.connect(self._refresh)

    def _toggle_play(self) -> None:
        if self._playback.playing:
            self._playback.pause()
        else:
            self._playback.play()

    def _on_slider(self, value: int) -> None:
        dur = self._playback.duration_ms
        if dur > 0:
            self._playback.seek_to(int(dur * (value / 1000.0)))

    def _refresh(self) -> None:
        show = self._playback.show_dock()
        self.setVisible(show)
        if not show:
            return
        self._title.setText(self._playback.title)
        self._play_btn.setText("⏸" if self._playback.playing else "▶")
        pos = self._playback.position_ms
        dur = self._playback.duration_ms
        self._time_label.setText(f"{_format_ms(pos)} / {_format_ms(dur)}")
        if dur > 0 and not self._slider.isSliderDown():
            self._slider.blockSignals(True)
            self._slider.setValue(int(1000 * pos / dur))
            self._slider.blockSignals(False)