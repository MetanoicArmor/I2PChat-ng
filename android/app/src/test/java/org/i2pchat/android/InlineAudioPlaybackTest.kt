package org.i2pchat.android

import org.junit.Assert.assertEquals
import org.junit.Test

class InlineAudioPlaybackTest {
    @Test
    fun formatAudioDuration_zeroPadsSeconds() {
        assertEquals("0:05", formatAudioDuration(5_000))
        assertEquals("2:03", formatAudioDuration(123_000))
    }
}