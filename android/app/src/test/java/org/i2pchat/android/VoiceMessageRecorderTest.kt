package org.i2pchat.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceMessageRecorderTest {
    @Test
    fun voiceFileNameHasOggExtension() {
        val name = "voice-20260101-120000.ogg"
        assertEquals(MediaKind.Audio, mediaKindForName(name))
    }

    @Test
    fun constantsAreSane() {
        assertTrue(VoiceMessageRecorder.BIT_RATE_BPS in 12_000..32_000)
        assertTrue(VoiceMessageRecorder.MAX_DURATION_MS >= 60_000)
    }
}