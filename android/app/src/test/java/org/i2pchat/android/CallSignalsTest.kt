package org.i2pchat.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CallSignalsTest {
    @Test
    fun inviteAcceptRoundTrip() {
        val invite = CallSignals.buildInvite("1-abc", true, "opus,jpeg", 300_000, "xyz.b32.i2p")
        val parsed = CallSignals.parse(invite)
        assertNotNull(parsed)
        assertEquals(CallSignals.INVITE, parsed!!.kind)
        assertTrue(parsed.wantVideo)
        assertEquals("xyz.b32.i2p", parsed.datagramB32)

        val accept = CallSignals.buildAccept("1-abc", "opus,jpeg", 250_000, "peerdest")
        val parsedA = CallSignals.parse(accept)!!
        assertEquals(CallSignals.ACCEPT, parsedA.kind)
        assertEquals(250_000, parsedA.maxBitrate)
    }

    @Test
    fun callIdAndDatagramTokenRejectInjection() {
        assertTrue(CallSignals.isCallId(CallSignals.newCallId()))
        assertTrue(CallSignals.newCallId() != CallSignals.newCallId())
        assertFalse(CallSignals.isCallId("bad\nid"))
        assertFalse(CallSignals.isCallId(""))

        val b32 = "a".repeat(52)
        assertTrue(CallSignals.isDatagramToken(b32))
        assertTrue(CallSignals.isDatagramToken("$b32.b32.i2p"))
        assertTrue(CallSignals.isDatagramToken("A".repeat(120)))
        assertFalse(CallSignals.isDatagramToken("bad\nSESSION"))
        assertFalse(CallSignals.isDatagramToken("xyz.b32.i2p"))
        assertTrue(CallSignals.isNamingName("$b32.b32.i2p"))
        assertFalse(CallSignals.isNamingName("bad\nname.b32.i2p"))
        assertTrue(CallSignals.samePeer(b32, "$b32.b32.i2p"))
        assertFalse(CallSignals.samePeer(b32, "b".repeat(52)))
    }

    @Test
    fun mediaFlags() {
        val body = CallSignals.buildMedia("cid", mic = false, cam = true, screen = false, spk = true)
        val parsed = CallSignals.parse(body)!!
        assertEquals(CallSignals.MEDIA, parsed.kind)
        assertFalse(parsed.mic)
        assertTrue(parsed.cam)
    }

    @Test
    fun framingRoundTrip() {
        val hash = CallSignals.callIdHash16("hello")
        assertEquals(16, hash.size)
        val pkt = CallMediaFraming.Packet(
            callHash = hash,
            seq = 7,
            tsMs = 123,
            type = CallMediaFraming.TYPE_PCM16,
            flags = 0,
            payload = byteArrayOf(1, 2, 3),
        )
        val decoded = CallMediaFraming.decode(pkt.encode())!!
        assertEquals(7, decoded.seq)
        assertEquals(CallMediaFraming.TYPE_PCM16, decoded.type)
        assertEquals(3, decoded.payload.size)
    }

    @Test
    fun fragmentChunks() {
        val parts = CallMediaFraming.fragment(ByteArray(10) { it.toByte() }, maxChunk = 4)
        assertEquals(3, parts.size)
        assertEquals(4, parts[0].size)
        assertEquals(2, parts[2].size)
    }

    @Test
    fun reassemblerRebuildsOutOfOrderFrame() {
        val data = ByteArray(9000) { (it % 251).toByte() }
        val chunks = CallMediaFraming.fragment(data)
        val hash = CallSignals.callIdHash16("x")
        val reassembler = CallMediaFraming.Reassembler()
        var out: ByteArray? = null
        for ((idx, chunk) in chunks.withIndex().reversed()) {
            val pkt = CallMediaFraming.Packet(
                hash, 5, 1, CallMediaFraming.TYPE_VIDEO_JPEG, 0, chunk, idx, chunks.size,
            )
            val decoded = CallMediaFraming.decode(pkt.encode())!!
            out = reassembler.feed(decoded) ?: out
        }
        assertTrue(out!!.contentEquals(data))
    }

    @Test
    fun reassemblerDropsExpiredFrames() {
        var now = 0L
        val reassembler = CallMediaFraming.Reassembler(timeoutMs = 1_500L, clock = { now })
        val hash = CallSignals.callIdHash16("x")
        val first = CallMediaFraming.Packet(hash, 1, 1, 3, 0, byteArrayOf(1), 0, 2)
        assertEquals(null, reassembler.feed(first))
        now = 5_000L
        val single = CallMediaFraming.Packet(hash, 2, 1, 3, 0, byteArrayOf(9), 0, 1)
        assertTrue(reassembler.feed(single)!!.contentEquals(byteArrayOf(9)))
        assertEquals(0, reassembler.pendingCount)
        assertEquals(1, reassembler.droppedFrames)
    }

    @Test
    fun mediaKeyTravelsAsTrailingField() {
        val key = "ab".repeat(32)
        val dest = "R".repeat(100)
        val invite = CallSignals.buildInvite("1-abc", true, "opus,vp8", 300_000, dest, key)
        assertEquals("CALL_INVITE|1-abc|video|opus,vp8|300000|$dest|k=$key", invite)
        val parsedInvite = CallSignals.parse(invite)!!
        assertEquals(key, parsedInvite.mediaKey)
        assertFalse(parsedInvite.mediaKeyMalformed)
        assertEquals(dest, parsedInvite.datagramB32)

        val accept = CallSignals.buildAccept("1-abc", "opus,jpeg", 250_000, dest, key)
        assertEquals("CALL_ACCEPT|1-abc|opus,jpeg|250000|$dest|k=$key", accept)
        val parsedAccept = CallSignals.parse(accept)!!
        assertEquals(key, parsedAccept.mediaKey)
        assertEquals(dest, parsedAccept.datagramB32)

        // Unknown trailing fields from a future version are skipped.
        assertEquals(key, CallSignals.parse("CALL_ACCEPT|1-abc|opus|320000|$dest|x=1|k=$key|y=2")!!.mediaKey)
    }

    @Test
    fun signalWithoutMediaKeyIsUnchanged() {
        val dest = "R".repeat(100)
        val invite = CallSignals.buildInvite("1-abc", false, "opus,jpeg", 320_000, dest)
        assertEquals("CALL_INVITE|1-abc|audio|opus,jpeg|320000|$dest", invite)
        val parsed = CallSignals.parse(invite)!!
        assertEquals("", parsed.mediaKey)
        assertFalse(parsed.mediaKeyMalformed)
        assertEquals("CALL_ACCEPT|1-abc|opus|1|$dest", CallSignals.buildAccept("1-abc", "opus", 1, dest))
    }

    @Test
    fun malformedMediaKeyIsFlaggedNotTreatedAsAbsent() {
        val dest = "R".repeat(100)
        for (bad in listOf("", "ab".repeat(31), "ab".repeat(33), "AB".repeat(32), "zz".repeat(32))) {
            val parsed = CallSignals.parse("CALL_INVITE|1-abc|audio|opus|320000|$dest|k=$bad")!!
            assertEquals("", parsed.mediaKey)
            assertTrue(bad, parsed.mediaKeyMalformed)
        }
    }
}
