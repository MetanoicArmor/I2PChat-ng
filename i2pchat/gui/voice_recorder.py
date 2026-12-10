"""Qt microphone capture into Opus-in-Ogg for chat voice messages."""

from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path
from typing import Optional

from PyQt6 import QtCore, QtMultimedia

from i2pchat.core.voice_message import (
    OggOpusWriter,
    OpusVoiceEncoder,
    VOICE_MAX_DURATION_SEC,
    VOICE_SAMPLE_RATE,
    opus_voice_encoder_available,
    suggest_voice_filename,
)

logger = logging.getLogger(__name__)


class QtVoiceMessageRecorder(QtCore.QObject):
    """Polls [QAudioSource] into an Ogg Opus file."""

    finished = QtCore.pyqtSignal(str)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._active = False
        self._started_mono = 0.0
        self._path: Optional[Path] = None
        self._writer: Optional[OggOpusWriter] = None
        self._encoder: Optional[OpusVoiceEncoder] = None
        self._audio_in: Optional[QtMultimedia.QAudioSource] = None
        self._audio_io: Optional[QtCore.QIODevice] = None
        self._pcm_buf = bytearray()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._poll)

    @property
    def active(self) -> bool:
        return self._active

    def elapsed_sec(self) -> float:
        if not self._active:
            return 0.0
        return max(0.0, time.monotonic() - self._started_mono)

    @staticmethod
    def is_supported() -> bool:
        return opus_voice_encoder_available()

    def _audio_format(self) -> QtMultimedia.QAudioFormat:
        fmt = QtMultimedia.QAudioFormat()
        fmt.setSampleRate(VOICE_SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QtMultimedia.QAudioFormat.SampleFormat.Int16)
        return fmt

    def start(self) -> None:
        if self._active:
            return
        if not self.is_supported():
            self.failed.emit("Opus encoder is not available on this system")
            return
        dest_dir = Path(tempfile.mkdtemp(prefix="i2pchat-voice-"))
        self._path = dest_dir / suggest_voice_filename()
        try:
            self._encoder = OpusVoiceEncoder()
            self._writer = OggOpusWriter(self._path)
        except Exception as exc:
            logger.exception("voice writer setup failed")
            self.failed.emit(str(exc))
            return
        in_dev = QtMultimedia.QMediaDevices.defaultAudioInput()
        if in_dev.isNull():
            self._cleanup(delete_file=True)
            self.failed.emit("No microphone device")
            return
        fmt = self._audio_format()
        try:
            self._audio_in = QtMultimedia.QAudioSource(in_dev, fmt, self)
            self._audio_io = self._audio_in.start()
        except Exception as exc:
            logger.exception("voice input failed")
            self._cleanup(delete_file=True)
            self.failed.emit(str(exc))
            return
        self._pcm_buf.clear()
        self._started_mono = time.monotonic()
        self._active = True
        self._timer.start()

    def stop(self, *, cancel: bool = False) -> None:
        if not self._active:
            return
        self._timer.stop()
        self._drain_pcm(flush=True)
        path = self._path
        self._cleanup(delete_file=cancel)
        self._active = False
        if cancel or path is None:
            return
        if path.is_file() and path.stat().st_size > 0:
            self.finished.emit(str(path))
        else:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            self.failed.emit("Recording was empty")

    def _cleanup(self, *, delete_file: bool) -> None:
        if self._audio_in is not None:
            try:
                self._audio_in.stop()
            except Exception:
                pass
        self._audio_in = None
        self._audio_io = None
        if self._writer is not None:
            try:
                self._writer.close()
            except Exception:
                pass
        self._writer = None
        self._encoder = None
        if delete_file and self._path is not None:
            try:
                self._path.unlink(missing_ok=True)
                self._path.parent.rmdir()
            except OSError:
                pass
        self._path = None

    def _poll(self) -> None:
        if not self._active:
            return
        if self.elapsed_sec() >= VOICE_MAX_DURATION_SEC:
            self.stop(cancel=False)
            return
        if self._audio_io is None:
            return
        data = bytes(self._audio_io.readAll())
        if data:
            self._pcm_buf.extend(data)
        self._drain_pcm(flush=False)

    def _drain_pcm(self, *, flush: bool) -> None:
        enc = self._encoder
        writer = self._writer
        if enc is None or writer is None:
            return
        frame_bytes = enc.frame_bytes
        while len(self._pcm_buf) >= frame_bytes:
            chunk = bytes(self._pcm_buf[:frame_bytes])
            del self._pcm_buf[:frame_bytes]
            try:
                packet = enc.encode_pcm16(chunk)
                writer.write_opus_packet(packet)
            except Exception:
                logger.debug("voice encode failed", exc_info=True)
                return
        if flush and self._pcm_buf and len(self._pcm_buf) < frame_bytes:
            pad = bytes(frame_bytes - len(self._pcm_buf))
            chunk = bytes(self._pcm_buf) + pad
            self._pcm_buf.clear()
            try:
                packet = enc.encode_pcm16(chunk)
                writer.write_opus_packet(packet)
            except Exception:
                logger.debug("voice encode flush failed", exc_info=True)