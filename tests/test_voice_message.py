from pathlib import Path

from i2pchat.core.voice_message import (
    OggOpusWriter,
    VOICE_SAMPLES_PER_FRAME,
    ogg_opus_duration_ms,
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
    # Third page is the audio packet. Granule is 48 kHz samples: 20 ms → 960.
    pages = []
    offset = 0
    while offset + 27 <= len(data) and data[offset : offset + 4] == b"OggS":
        granule = int.from_bytes(data[offset + 6 : offset + 14], "little")
        nseg = data[offset + 26]
        body = sum(data[offset + 27 : offset + 27 + nseg])
        pages.append(granule)
        offset += 27 + nseg + body
    assert pages[2] == 960
    assert ogg_opus_duration_ms(str(path)) == 20