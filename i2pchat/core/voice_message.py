"""Voice messages: Opus-in-Ogg at 16 kHz for chat file transfer."""

from __future__ import annotations

import logging
import random
import struct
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
        self._granule += max(0, int(samples))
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