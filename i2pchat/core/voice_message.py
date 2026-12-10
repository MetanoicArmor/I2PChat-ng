"""Voice messages: Opus-in-Ogg at 16 kHz for chat file transfer."""

from __future__ import annotations

import logging
import os
import random
import struct
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

VOICE_SAMPLE_RATE = 16_000
VOICE_CHANNELS = 1
VOICE_FRAME_MS = 20
VOICE_SAMPLES_PER_FRAME = VOICE_SAMPLE_RATE * VOICE_FRAME_MS // 1000
VOICE_BITRATE_BPS = 24_000
VOICE_MAX_DURATION_SEC = 180.0
VOICE_MIN_OUTPUT_BYTES = 800


class VoicePcmAdapter:
    """Turn a microphone chunk into 16 kHz mono little-endian PCM for Opus."""

    def __init__(self, sample_rate: int, channels: int, sample_format: str) -> None:
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        fmt = (sample_format or "").strip().lower()
        if fmt not in {"int16", "int32", "uint8", "float"}:
            raise ValueError(f"unsupported pcm format: {sample_format}")
        if self.sample_rate < 8000 or self.channels < 1:
            raise ValueError("unsupported pcm layout")
        self.sample_format = fmt
        self._pending = bytearray()
        self._src: list[float] = []
        self._pos = 0.0
        self.captured_bytes = 0

    @property
    def bytes_per_sample(self) -> int:
        return {"uint8": 1, "int16": 2, "int32": 4, "float": 4}[self.sample_format]

    @property
    def passthrough(self) -> bool:
        return (
            self.sample_rate == VOICE_SAMPLE_RATE
            and self.channels == 1
            and self.sample_format == "int16"
            and sys.byteorder == "little"
        )

    def push(self, data: bytes) -> bytes:
        if not data:
            return b""
        self.captured_bytes += len(data)
        if self.passthrough:
            return data
        self._pending.extend(data)
        frame = self.bytes_per_sample * self.channels
        count = len(self._pending) // frame
        if count <= 0:
            return b""
        raw = bytes(self._pending[: count * frame])
        del self._pending[: count * frame]
        self._src.extend(self._mono_floats(raw, count))
        return self._resample()

    def _mono_floats(self, raw: bytes, frames: int) -> list[float]:
        out: list[float] = []
        channels = self.channels
        endian = "<" if sys.byteorder == "little" else ">"
        if self.sample_format == "int16":
            values = struct.unpack(endian + "h" * (frames * channels), raw)
            scale = 32768.0
        elif self.sample_format == "int32":
            values = struct.unpack(endian + "i" * (frames * channels), raw)
            scale = 2147483648.0
        elif self.sample_format == "float":
            values = struct.unpack(endian + "f" * (frames * channels), raw)
            scale = 1.0
        else:
            values = raw
            scale = 128.0
        for index in range(frames):
            total = 0.0
            base = index * channels
            for channel in range(channels):
                sample = values[base + channel]
                if self.sample_format == "uint8":
                    sample = int(sample) - 128
                total += float(sample) / scale
            out.append(total / channels)
        return out

    def _resample(self) -> bytes:
        step = self.sample_rate / float(VOICE_SAMPLE_RATE)
        pos = self._pos
        packed: list[int] = []
        last = len(self._src) - 1
        while int(pos) + 1 <= last:
            index = int(pos)
            frac = pos - index
            sample = self._src[index] * (1.0 - frac) + self._src[index + 1] * frac
            if sample > 1.0:
                sample = 1.0
            elif sample < -1.0:
                sample = -1.0
            packed.append(int(sample * 32767.0))
            pos += step
        drop = int(pos)
        if drop > 0:
            del self._src[:drop]
            pos -= drop
        self._pos = pos
        if not packed:
            return b""
        return struct.pack("<" + "h" * len(packed), *packed)


def is_voice_note_name(name: str) -> bool:
    low = os.path.basename(name or "").lower()
    return low.startswith("voice-") and low.endswith((".ogg", ".opus", ".oga"))


_OGG_DURATION_MS: dict[str, int] = {}


def ogg_opus_duration_ms(path: str) -> int:
    """Duration from the last Ogg granule (48 kHz samples), cached by path and size."""
    try:
        st = os.stat(path)
    except OSError:
        return 0
    key = f"{path}:{st.st_size}:{st.st_mtime_ns}"
    cached = _OGG_DURATION_MS.get(key)
    if cached is not None:
        return cached
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return 0
    granule = 0
    offset = 0
    while offset + 27 <= len(data) and data[offset : offset + 4] == b"OggS":
        granule = int.from_bytes(data[offset + 6 : offset + 14], "little")
        nseg = data[offset + 26]
        body = sum(data[offset + 27 : offset + 27 + nseg])
        offset += 27 + nseg + body
        if offset > len(data):
            break
    ms = int(granule * 1000 / 48_000) if granule else 0
    _OGG_DURATION_MS[key] = ms
    return ms


def suggest_voice_filename() -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return f"voice-{stamp}.ogg"


@dataclass(frozen=True)
class VoiceMessageSettings:
    sample_rate: int = VOICE_SAMPLE_RATE
    channels: int = VOICE_CHANNELS
    frame_ms: int = VOICE_FRAME_MS
    bitrate_bps: int = VOICE_BITRATE_BPS
    max_duration_sec: float = VOICE_MAX_DURATION_SEC


_CRC_TABLE: Optional[list[int]] = None


def _crc_table() -> list[int]:
    global _CRC_TABLE
    if _CRC_TABLE is not None:
        return _CRC_TABLE
    table: list[int] = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            if r & 0x80000000:
                r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                r = (r << 1) & 0xFFFFFFFF
        table.append(r)
    _CRC_TABLE = table
    return table


def _ogg_crc(data: bytes) -> int:
    crc = 0
    table = _crc_table()
    for b in data:
        crc = ((crc << 8) ^ table[((crc >> 24) & 0xFF) ^ b]) & 0xFFFFFFFF
    return crc


def _lacing(packet: bytes) -> tuple[bytes, bytes]:
    """Segment table + body for one Ogg logical packet."""
    segments: list[int] = []
    rest = memoryview(packet)
    while len(rest) > 0:
        n = min(255, len(rest))
        segments.append(n)
        rest = rest[n:]
        if len(rest) > 0 and n == 255:
            continue
        break
    return bytes(segments), packet


class OggOpusWriter:
    """Minimal RFC 7845 Ogg Opus writer (one packet per page)."""

    def __init__(
        self,
        path: Path | str,
        *,
        settings: VoiceMessageSettings = VoiceMessageSettings(),
        vendor: str = "I2PChat",
    ) -> None:
        self._settings = settings
        self._path = Path(path)
        self._serial = random.randint(0, 2**32 - 1)
        self._seqno = 0
        self._granule = 0
        self._closed = False
        self._f = self._path.open("wb")
        self._write_page(self._opus_head(), header_type=0x02)  # bos
        self._write_page(self._opus_tags(vendor), header_type=0x00)

    def write_opus_packet(self, packet: bytes, *, samples: int = VOICE_SAMPLES_PER_FRAME) -> None:
        if self._closed:
            raise RuntimeError("writer closed")
        # RFC 7845: granule position is always samples at 48 kHz, even when
        # the encoder input rate is 16 kHz. Counting input samples makes
        # players report about one third of the real duration.
        rate = max(1, int(self._settings.sample_rate))
        self._granule += max(0, int(samples)) * 48_000 // rate
        self._write_page(packet, header_type=0x00)

    def close(self) -> None:
        if self._closed:
            return
        self._write_page(b"", header_type=0x04)  # eos
        self._f.close()
        self._closed = True

    def __enter__(self) -> OggOpusWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _opus_head(self) -> bytes:
        sr = self._settings.sample_rate
        ch = self._settings.channels
        return b"OpusHead" + struct.pack("<BBHIhB", 1, ch, 0, sr, 0, 0)

    def _opus_tags(self, vendor: str) -> bytes:
        v = vendor.encode("utf-8")
        body = b"OpusTags" + struct.pack("<I", len(v)) + v + struct.pack("<I", 0)
        return body

    def _write_page(self, packet: bytes, *, header_type: int) -> None:
        seg_table, body = _lacing(packet)
        header = bytearray(27 + len(seg_table))
        header[0:4] = b"OggS"
        header[4] = 0
        header[5] = header_type & 0xFF
        struct.pack_into("<Q", header, 6, self._granule & 0xFFFFFFFFFFFFFFFF)
        struct.pack_into("<I", header, 14, self._serial & 0xFFFFFFFF)
        struct.pack_into("<I", header, 18, self._seqno & 0xFFFFFFFF)
        struct.pack_into("<I", header, 22, 0)
        header[26] = len(seg_table) & 0xFF
        header[27:] = seg_table
        page = bytes(header) + body
        crc = _ogg_crc(page)
        struct.pack_into("<I", header, 22, crc)
        page = bytes(header) + body
        self._f.write(page)
        self._seqno += 1


def opus_voice_encoder_available() -> bool:
    try:
        from i2pchat.core.call_media import preload_bundled_opus

        preload_bundled_opus()
        import opuslib  # type: ignore

        enc = opuslib.Encoder(VOICE_SAMPLE_RATE, VOICE_CHANNELS, opuslib.APPLICATION_AUDIO)
        enc.encode(b"\x00" * (VOICE_SAMPLES_PER_FRAME * 2), VOICE_SAMPLES_PER_FRAME)
        return True
    except Exception:
        return False


class OpusVoiceEncoder:
    """16 kHz mono Opus frames for voice messages."""

    def __init__(
        self,
        *,
        settings: VoiceMessageSettings = VoiceMessageSettings(),
    ) -> None:
        from i2pchat.core.call_media import preload_bundled_opus

        preload_bundled_opus()
        import opuslib  # type: ignore

        self._samples = settings.sample_rate * settings.frame_ms // 1000
        self._frame_bytes = self._samples * 2 * settings.channels
        self._enc = opuslib.Encoder(
            settings.sample_rate, settings.channels, opuslib.APPLICATION_AUDIO
        )
        try:
            self._enc.bitrate = settings.bitrate_bps
        except Exception:
            logger.debug("opus voice bitrate ctl failed", exc_info=True)

    def encode_pcm16(self, pcm: bytes) -> bytes:
        return self._enc.encode(pcm, self._samples)

    @property
    def frame_bytes(self) -> int:
        return self._frame_bytes