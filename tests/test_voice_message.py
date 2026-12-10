from pathlib import Path

from i2pchat.core.voice_message import (
    OggOpusWriter,
    VOICE_SAMPLES_PER_FRAME,
    suggest_voice_filename,
)


def test_suggest_voice_filename_ogg():
    assert suggest_voice_filename().endswith(".ogg")
    assert suggest_voice_filename().startswith("voice-")


def test_ogg_opus_writer_minimal(tmp_path: Path):
    path = tmp_path / "t.ogg"
    with OggOpusWriter(path) as w:
        w.write_opus_packet(b"\xff" * 8, samples=VOICE_SAMPLES_PER_FRAME)
    data = path.read_bytes()
    assert data.startswith(b"OggS")
    assert b"OpusHead" in data