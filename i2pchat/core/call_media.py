"""Capture/encode helpers for call media (PCM/Opus audio + JPEG video)."""

from __future__ import annotations

import functools
import logging
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

from i2pchat.core.call_adapt import MAX_FRAME_BYTES, target_frame_bytes

logger = logging.getLogger(__name__)

# 48 kHz matches what the sound card already runs. 16 kHz forced Qt and
# CoreAudio to resample, and that resample is the hollow ringing.
SAMPLE_RATE = 48000
CHANNELS = 1
FRAME_MS = 20
SAMPLES_PER_FRAME = SAMPLE_RATE * FRAME_MS // 1000
_SILENCE_FRAME = b"\x00" * (SAMPLES_PER_FRAME * 2)


def pcm16_rms(pcm: bytes) -> float:
    """RMS of little-endian PCM16. Empty input is 0."""
    n = len(pcm) // 2
    if n <= 0:
        return 0.0
    acc = 0
    for i in range(0, n * 2, 2):
        s = int.from_bytes(pcm[i : i + 2], "little", signed=True)
        acc += s * s
    return (acc / n) ** 0.5


def attenuate_pcm16(pcm: bytes, gain: float) -> bytes:
    """Scale PCM16 by ``gain`` (0..1). Used to keep the mic from sending the speaker."""
    n = len(pcm) // 2
    if n <= 0 or gain >= 0.999:
        return pcm
    g = 0.0 if gain < 0 else float(gain)
    out = bytearray(n * 2)
    for i in range(n):
        s = int.from_bytes(pcm[2 * i : 2 * i + 2], "little", signed=True)
        v = int(s * g)
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        out[2 * i : 2 * i + 2] = int(v).to_bytes(2, "little", signed=True)
    return bytes(out)


class EchoGate:
    """Turn the mic down while the speaker is busy.

    Qt opens the mic and the speaker as two plain devices, so the peer's voice
    goes out the speaker, back into the mic and returns a fraction of a second
    later. That delayed copy is the ringing. This is a suppressor, not a
    canceller: real local speech that is much louder than the speaker still passes.
    """

    FAR_RMS = 350.0
    HANG_S = 0.30
    GAIN = 0.10
    DOUBLETALK = 3.0

    def __init__(self) -> None:
        self._far = 0.0
        self._until = 0.0

    def reset(self) -> None:
        self._far = 0.0
        self._until = 0.0

    def note_far(self, pcm: bytes, now: float) -> None:
        rms = pcm16_rms(pcm)
        self._far = self._far * 0.85 + rms * 0.15
        # Instant level arms the gate; the average is what doubletalk is compared to.
        if rms >= self.FAR_RMS or self._far >= self.FAR_RMS:
            self._until = now + self.HANG_S

    def apply(self, pcm: bytes, now: float) -> bytes:
        if now >= self._until:
            return pcm
        if self._far > 0 and pcm16_rms(pcm) > self._far * self.DOUBLETALK:
            return pcm
        return attenuate_pcm16(pcm, self.GAIN)


def _bundled_codec_dir() -> Optional[Path]:
    """Directory with vendor codec dylibs/so/dll next to the frozen app or repo."""
    plat = _codec_plat_subdir()
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        # macOS .app: MacOS/<exe>, deps in Contents/Frameworks (ex-_internal).
        candidates.append(exe.parent / "vendor" / "codecs" / plat)
        candidates.append(exe.parent / "vendor" / "codecs")
        frameworks = exe.parent.parent / "Frameworks"
        candidates.append(frameworks / "vendor" / "codecs" / plat)
        candidates.append(frameworks / "vendor" / "codecs")
        candidates.append(frameworks)
        candidates.append(exe.parent)
    here = Path(__file__).resolve()
    # i2pchat/core/call_media.py → repo root vendor/codecs/<plat>
    repo = here.parents[2]
    if plat:
        candidates.append(repo / "vendor" / "codecs" / plat)
    for c in candidates:
        if c.is_dir() and any(
            p.suffix in {".dylib", ".so", ".dll"} or p.name.startswith("libopus")
            for p in c.iterdir()
            if p.is_file() or p.is_symlink()
        ):
            return c
        # Accept empty platform dirs only as last resort when they contain libs above.
    for c in candidates:
        if c.is_dir():
            return c
    return None


def _codec_plat_subdir() -> str:
    if sys.platform == "darwin":
        import platform

        return "darwin-x64" if platform.machine() == "x86_64" else "darwin-arm64"
    if sys.platform == "win32":
        return "win-x64"
    import platform

    mach = platform.machine()
    if mach in ("aarch64", "arm64"):
        return "linux-aarch64"
    return "linux-x86_64"


def preload_bundled_opus() -> None:
    """Load libopus from vendor/codecs before opuslib imports it.

    ``opuslib`` resolves the shared library via ``ctypes.util.find_library('opus')``,
    so we both ``CDLL``-load the bundled file and patch ``find_library`` to return
    its absolute path.
    """
    root = _bundled_codec_dir()
    if root is None:
        return
    names = (
        "libopus.0.dylib",
        "libopus.dylib",
        "libopus.so.0",
        "libopus.so",
        "opus.dll",
        "libopus-0.dll",
    )
    import ctypes
    import ctypes.util

    chosen: Optional[Path] = None
    for name in names:
        path = root / name
        if path.is_file():
            chosen = path
            break
    if chosen is None:
        return
    try:
        ctypes.CDLL(str(chosen))
    except OSError:
        logger.debug("failed loading %s", chosen, exc_info=True)
        return
    os.environ.setdefault("OPUS_BUNDLE_PATH", str(chosen))
    _orig_find = ctypes.util.find_library

    def _find_library(name: str):  # type: ignore[no-untyped-def]
        if name in ("opus", "libopus"):
            return str(chosen)
        return _orig_find(name)

    ctypes.util.find_library = _find_library  # type: ignore[assignment]
    logger.info("loaded bundled opus: %s", chosen)

@functools.lru_cache(maxsize=1)
def opus_available() -> bool:
    """True when ``opuslib`` + libopus can create a decoder (what we advertise to peers)."""
    try:
        preload_bundled_opus()
        import opuslib  # type: ignore

        opuslib.Decoder(SAMPLE_RATE, CHANNELS)
        return True
    except Exception:
        return False


class AudioCodec:
    """Prefer Opus when ``opuslib`` + libopus are present; otherwise raw PCM16 LE.

    ``opuslib`` is intentionally not a hard dependency (it needs a native libopus
    that may be bundled under vendor/codecs), so PCM16 is the fallback transport.
    """

    # Opus PLC past a couple of frames turns into a tone. Fade that many, then
    # silence, and treat anything longer than one bundle as a pause.
    MAX_CONCEAL_FRAMES = 2
    MAX_GAP_FILL = 12
    # In-band FEC steals bits from the main signal and is what makes Opus sound watery.
    DEFAULT_LOSS_PERC = 0

    def __init__(self, bitrate_bps: int = 32_000) -> None:
        self.bitrate_bps = max(12_000, min(64_000, int(bitrate_bps)))
        self._enc = None
        self._dec = None
        self.opus = False
        self.loss_perc = self.DEFAULT_LOSS_PERC
        self._last_rx_seq: Optional[int] = None
        self.fec_recovered = 0
        self.concealed = 0
        self.late_dropped = 0
        preload_bundled_opus()
        try:
            import opuslib  # type: ignore

            self._enc = opuslib.Encoder(SAMPLE_RATE, CHANNELS, opuslib.APPLICATION_VOIP)
            self._dec = opuslib.Decoder(SAMPLE_RATE, CHANNELS)
            try:
                self._enc.bitrate = self.bitrate_bps
            except Exception:
                # Some libopus/opuslib builds reject the property setter; encode still works.
                logger.debug("opus bitrate ctl failed; using encoder default", exc_info=True)
            self._enc_ctl("complexity", 10)
            self._enable_fec()
            self.opus = True
        except Exception:
            logger.info("opuslib unavailable; call audio uses PCM16 fallback")

    def _enc_ctl(self, prop: str, value: int) -> bool:
        """Set an Opus encoder CTL.

        Goes through ``opuslib.api`` directly: the ``Encoder.inband_fec`` property
        setter in opuslib 3.0.1 drops the value, and assigning an unknown
        attribute would silently do nothing.
        """
        enc = self._enc
        if enc is None:
            return False
        try:
            from opuslib.api import ctl as _ctl  # type: ignore
            from opuslib.api import encoder as _api_enc  # type: ignore

            fn = getattr(_ctl, f"set_{prop}", None)
            state = getattr(enc, "encoder_state", None)
            if fn is not None and state is not None:
                _api_enc.encoder_ctl(state, fn, int(value))
                return True
        except Exception:
            logger.debug("opus %s ctl failed", prop, exc_info=True)
        return False

    def _enable_fec(self) -> None:
        # FEC only when we have actually measured loss. On a clean path it just thins the voice.
        use_fec = 1 if self.loss_perc > 0 else 0
        ok_fec = self._enc_ctl("inband_fec", use_fec)
        ok_loss = self._enc_ctl("packet_loss_perc", self.loss_perc)
        logger.info("opus FEC=%s loss_hint=%s%%", ok_fec, self.loss_perc if ok_loss else "n/a")

    def set_loss_hint(self, pct: int) -> None:
        """Tell the encoder how lossy the path is (more FEC redundancy when higher)."""
        pct = max(0, min(40, int(pct)))
        if pct == self.loss_perc:
            return
        self.loss_perc = pct
        if self._enc is not None and self.opus:
            self._enable_fec()

    def encode(self, pcm16: bytes, *, allow_opus: bool = True) -> Tuple[bytes, bool]:
        """Opus when available *and* the peer can decode it, else raw PCM16."""
        if allow_opus and self._enc is not None and self.opus:
            try:
                return self._enc.encode(pcm16, SAMPLES_PER_FRAME), True
            except Exception:
                logger.debug("opus encode failed", exc_info=True)
        return pcm16, False

    def decode(self, payload: bytes, *, opus: bool) -> bytes:
        if opus and self._dec is not None:
            try:
                return self._dec.decode(payload, SAMPLES_PER_FRAME)
            except Exception:
                logger.debug("opus decode failed", exc_info=True)
                return b""
        if opus:
            # Peer sent Opus but we have no decoder: raw bytes would play as noise.
            return b""
        return payload

    def _decode_extra(self, payload: bytes, *, fec: bool) -> bytes:
        """PLC (``payload`` empty) or in-band FEC recovery of the previous frame."""
        if self._dec is None:
            return b""
        try:
            return self._dec.decode(payload, SAMPLES_PER_FRAME, decode_fec=fec)
        except Exception:
            logger.debug("opus plc/fec decode failed", exc_info=True)
            return b""

    def reset_stream(self) -> None:
        self._last_rx_seq = None

    def decode_stream(
        self, payload: bytes, *, opus: bool, seq: int = 0, seq_tracked: bool = False
    ) -> list[bytes]:
        """Decode one received audio packet into PCM frames, concealing losses."""
        return self.decode_frames(
            [payload], opus=opus, seq=seq, seq_tracked=seq_tracked, gap_frames=1
        )

    def decode_frames(
        self,
        frames: list[bytes],
        *,
        opus: bool,
        seq: int = 0,
        seq_tracked: bool = False,
        gap_frames: int = 1,
    ) -> list[bytes]:
        """Decode one datagram that may carry several Opus frames.

        When ``seq_tracked`` a one-frame gap is recovered with in-band FEC.
        A longer gap fades with a couple of PLC frames and then silence: a
        long PLC tail rings. Late or duplicate packets are dropped, because
        the decoder state cannot go backwards. ``gap_frames`` is how many
        20 ms frames one missing sequence number stands for.
        """
        if not frames:
            return []
        if not (seq_tracked and opus and self.opus and self._dec is not None):
            out: list[bytes] = []
            for frame in frames:
                pcm = self.decode(frame, opus=opus)
                if pcm:
                    out.append(pcm)
            return out
        out = []
        last = self._last_rx_seq
        if last is not None:
            gap = (seq - last) & 0xFFFFFFFF
            if gap == 0 or gap >= 0x80000000:
                self.late_dropped += 1
                return []
            missing = (gap - 1) * max(1, gap_frames)
            if missing == 1:
                # In-band FEC recovers exactly the previous 20 ms frame.
                pcm = self._decode_extra(frames[0], fec=True)
                if pcm:
                    out.append(pcm)
                    self.fec_recovered += 1
                else:
                    pcm = self._decode_extra(b"", fec=False)
                    if pcm:
                        out.append(pcm)
                        self.concealed += 1
            elif 1 < missing <= self.MAX_GAP_FILL:
                # A long PLC tail is a ringing tone. Two faded frames, then
                # silence, keeps the timeline without that resonance.
                plc_n = min(missing, self.MAX_CONCEAL_FRAMES)
                for _ in range(plc_n):
                    pcm = self._decode_extra(b"", fec=False)
                    if pcm:
                        out.append(pcm)
                        self.concealed += 1
                out.extend([_SILENCE_FRAME] * (missing - plc_n))
        self._last_rx_seq = seq
        for frame in frames:
            pcm = self.decode(frame, opus=True)
            if pcm:
                out.append(pcm)
        return out


def jpeg_from_qimage(
    qimage,
    *,
    max_edge: int = 320,
    quality: int = 40,
    target_bytes: Optional[int] = None,
) -> bytes:
    """Encode a QImage to JPEG bytes (Qt must be available).

    When ``target_bytes`` is set, quality is walked so the payload stays near the
    video bitrate budget (and under ``MAX_FRAME_BYTES``).
    """
    from PyQt6 import QtCore, QtGui

    img = qimage
    if img is None or img.isNull():
        return b""
    w, h = img.width(), img.height()
    edge = max(w, h)
    if edge > max_edge and edge > 0:
        scale = max_edge / float(edge)
        img = img.scaled(
            max(1, int(w * scale)),
            max(1, int(h * scale)),
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )

    def _encode(q: int) -> bytes:
        buf = QtCore.QBuffer()
        buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "JPG", max(1, min(95, int(q))))
        return bytes(buf.data())

    if target_bytes is None:
        return _encode(quality)

    budget = max(400, min(MAX_FRAME_BYTES, int(target_bytes)))
    # Walk quality downward from a high start so we meet the budget.
    q = max(25, min(70, int(quality)))
    data = _encode(q)
    if len(data) <= budget:
        # Try a bit higher quality while still under budget.
        for trial in (q + 5, q + 10, q + 15):
            if trial > 70:
                break
            cand = _encode(trial)
            if len(cand) <= budget:
                data, q = cand, trial
            else:
                break
        return data
    for trial in range(q - 5, 24, -5):
        data = _encode(trial)
        if len(data) <= budget:
            return data
    # Still too big: shrink edge once and re-encode at quality 30.
    if img.width() > 160 or img.height() > 160:
        img = img.scaled(
            max(1, img.width() // 2),
            max(1, img.height() // 2),
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
        data = _encode(30)
    return data


def qimage_from_jpeg(data: bytes):
    """Decode a remote JPEG, or return None when it is too large to display safely."""
    from i2pchat.core.media_framing import MAX_RX_FRAME_BYTES
    from i2pchat.core.video_codec import video_dimensions_allowed

    if not data or len(data) > MAX_RX_FRAME_BYTES:
        return None
    from PyQt6 import QtCore, QtGui

    buf = QtCore.QBuffer()
    buf.setData(QtCore.QByteArray(data))
    if not buf.open(QtCore.QIODevice.OpenModeFlag.ReadOnly):
        return None
    reader = QtGui.QImageReader()
    reader.setDevice(buf)
    reader.setFormat(b"JPG")
    size = reader.size()
    if not video_dimensions_allowed(size.width(), size.height()):
        return None
    img = reader.read()
    return img if img is not None and not img.isNull() else None


def pcm16_silence(frames: int = SAMPLES_PER_FRAME) -> bytes:
    return b"\x00\x00" * frames


def mix_gain_pcm16(pcm: bytes, gain: float) -> bytes:
    if gain >= 0.99:
        return pcm
    out = bytearray()
    for i in range(0, len(pcm) - 1, 2):
        sample = int.from_bytes(pcm[i : i + 2], "little", signed=True)
        sample = max(-32768, min(32767, int(sample * gain)))
        out += sample.to_bytes(2, "little", signed=True)
    return bytes(out)
