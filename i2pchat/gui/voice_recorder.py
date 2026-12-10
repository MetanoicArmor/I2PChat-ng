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
    VoicePcmAdapter,
    VOICE_MAX_DURATION_SEC,
    VOICE_MIN_OUTPUT_BYTES,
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
        self._adapter: Optional[VoicePcmAdapter] = None
        self._packets = 0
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

    def _supported_format(self, device: QtMultimedia.QAudioDevice) -> QtMultimedia.QAudioFormat:
        preferred = device.preferredFormat()
        int16 = QtMultimedia.QAudioFormat.SampleFormat.Int16
        # Native rate first. isFormatSupported(16 kHz) can be true while the
        # device still delivers no samples, so the timer counts and Stop
        # leaves an empty note.
        candidates = []
        rate = int(preferred.sampleRate() or 0)
        channels = int(preferred.channelCount() or 0)
        if rate >= 8000:
            mono = QtMultimedia.QAudioFormat()
            mono.setSampleRate(rate)
            mono.setChannelCount(1)
            mono.setSampleFormat(int16)
            candidates.append(mono)
            if channels > 1:
                native = QtMultimedia.QAudioFormat()
                native.setSampleRate(rate)
                native.setChannelCount(channels)
                native.setSampleFormat(int16)
                candidates.append(native)
            if preferred.sampleFormat() != QtMultimedia.QAudioFormat.SampleFormat.Unknown:
                candidates.append(preferred)
        candidates.append(self._audio_format())
        for fmt in candidates:
            if (
                fmt.sampleRate() >= 8000
                and fmt.channelCount() >= 1
                and device.isFormatSupported(fmt)
            ):
                return fmt
        return candidates[0]

    @staticmethod
    def _sample_format_name(fmt: QtMultimedia.QAudioFormat) -> str:
        sample = fmt.sampleFormat()
        names = {
            QtMultimedia.QAudioFormat.SampleFormat.UInt8: "uint8",
            QtMultimedia.QAudioFormat.SampleFormat.Int16: "int16",
            QtMultimedia.QAudioFormat.SampleFormat.Int32: "int32",
            QtMultimedia.QAudioFormat.SampleFormat.Float: "float",
        }
        return names.get(sample, "")

    def _input_started(self) -> bool:
        if self._audio_in is None:
            return False
        try:
            err = self._audio_in.error()
        except Exception:
            return True
        quiet = {
            QtMultimedia.QAudio.Error.NoError,
            QtMultimedia.QAudio.Error.UnderrunError,
        }
        return err in quiet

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
        fmt = self._supported_format(in_dev)
        try:
            self._adapter = VoicePcmAdapter(
                fmt.sampleRate(),
                fmt.channelCount(),
                self._sample_format_name(fmt),
            )
        except ValueError as exc:
            self._cleanup(delete_file=True)
            self.failed.emit(str(exc))
            return
        try:
            self._audio_in = QtMultimedia.QAudioSource(in_dev, fmt, self)
            self._audio_io = self._audio_in.start()
        except Exception as exc:
            logger.exception("voice input failed")
            self._cleanup(delete_file=True)
            self.failed.emit(str(exc))
            return
        if self._audio_io is None or not self._input_started():
            logger.warning(
                "voice input did not start (rate=%s ch=%s fmt=%s error=%s)",
                fmt.sampleRate(),
                fmt.channelCount(),
                self._sample_format_name(fmt),
                self._audio_in.error() if self._audio_in is not None else "none",
            )
            self._cleanup(delete_file=True)
            self.failed.emit("Microphone did not start")
            return
        self._pcm_buf.clear()
        self._packets = 0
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
        if (
            path.is_file()
            and self._packets > 0
            and path.stat().st_size >= VOICE_MIN_OUTPUT_BYTES
        ):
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
        self._adapter = None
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
        if data and self._adapter is not None:
            try:
                data = self._adapter.push(data)
            except Exception:
                logger.debug("voice resample failed", exc_info=True)
                data = b""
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
                self._packets += 1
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
                self._packets += 1
            except Exception:
                logger.debug("voice encode flush failed", exc_info=True)