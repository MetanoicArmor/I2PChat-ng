import struct
import unittest

from i2pchat.core.voice_message import VOICE_SAMPLE_RATE, VoicePcmAdapter


class VoicePcmAdapterTests(unittest.TestCase):
    def test_sixteen_khz_mono_passes_through(self) -> None:
        pcm = struct.pack("<4h", 0, 1000, -1000, 50)
        adapter = VoicePcmAdapter(VOICE_SAMPLE_RATE, 1, "int16")
        self.assertEqual(adapter.push(pcm), pcm)
        self.assertEqual(adapter.captured_bytes, len(pcm))

    def test_forty_eight_khz_downsamples_to_sixteen(self) -> None:
        frames = 480
        pcm = struct.pack("<" + "h" * frames, *([1000] * frames))
        adapter = VoicePcmAdapter(48_000, 1, "int16")
        out = adapter.push(pcm)
        samples = struct.unpack("<" + "h" * (len(out) // 2), out)
        self.assertEqual(len(samples), 160)
        self.assertTrue(all(sample > 900 for sample in samples))

    def test_stereo_is_averaged(self) -> None:
        pcm = struct.pack("<4h", 1000, -1000, 1000, -1000)
        adapter = VoicePcmAdapter(VOICE_SAMPLE_RATE, 2, "int16")
        out = adapter.push(pcm)
        samples = struct.unpack("<h", out)
        self.assertEqual(samples, (0,))


if __name__ == "__main__":
    unittest.main()
