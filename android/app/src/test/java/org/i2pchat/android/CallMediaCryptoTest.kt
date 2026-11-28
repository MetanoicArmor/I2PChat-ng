package org.i2pchat.android

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import javax.crypto.Cipher
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * The app seals media with libsodium through JNI, which a JVM unit test cannot
 * load. The JDK's own ChaCha20-Poly1305 stands in: it is the same RFC 8439
 * construction, so the known-answer vector shared with
 * tests/test_call_media_crypto.py also proves the two agree byte for byte.
 */
private object JdkAead : CallMediaCrypto.Aead {
    private fun cipher(mode: Int, key: ByteArray, nonce: ByteArray, aad: ByteArray): Cipher {
        val c = Cipher.getInstance("ChaCha20-Poly1305")
        c.init(mode, SecretKeySpec(key, "ChaCha20"), IvParameterSpec(nonce))
        c.updateAAD(aad)
        return c
    }

    override fun seal(key: ByteArray, nonce: ByteArray, aad: ByteArray, plain: ByteArray): ByteArray? =
        runCatching { cipher(Cipher.ENCRYPT_MODE, key, nonce, aad).doFinal(plain) }.getOrNull()

    override fun open(key: ByteArray, nonce: ByteArray, aad: ByteArray, sealed: ByteArray): ByteArray? =
        runCatching { cipher(Cipher.DECRYPT_MODE, key, nonce, aad).doFinal(sealed) }.getOrNull()
}

class CallMediaCryptoTest {
    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    private fun unhex(text: String) = ByteArray(text.length / 2) { text.substring(it * 2, it * 2 + 2).toInt(16).toByte() }

    private val katCallId = "kat-call-1"
    private val katInviterKey = ByteArray(32) { it.toByte() }
    private val katAccepterKey = ByteArray(32) { (it + 32).toByte() }
    private val katDatagram =
        "493243330000000000000001d4300b8aa408e5abde3d77846c30011d6ee126c236edeb2c" +
            "c0a01b8830889d959966a4ec9a655618c4"

    private fun katPacket() = CallMediaFraming.Packet(
        callHash = CallSignals.callIdHash16(katCallId),
        seq = 7,
        tsMs = 0x01020304,
        type = CallMediaFraming.TYPE_OPUS,
        flags = 0,
        payload = "i2pchat media".toByteArray(Charsets.US_ASCII),
    )

    private fun pair(callId: String = "cid-1"): Pair<CallMediaCrypto.MediaCipher, CallMediaCrypto.MediaCipher> {
        val inviterKey = ByteArray(32) { 0x11 }
        val accepterKey = ByteArray(32) { 0x22 }
        return CallMediaCrypto.MediaCipher.forCall(callId, inviterKey, accepterKey, isInviter = true, aead = JdkAead) to
            CallMediaCrypto.MediaCipher.forCall(callId, inviterKey, accepterKey, isInviter = false, aead = JdkAead)
    }

    private fun packet(callId: String = "cid-1", seq: Int = 1, payload: ByteArray = ByteArray(40) { 1 }) =
        CallMediaFraming.Packet(
            callHash = CallSignals.callIdHash16(callId),
            seq = seq,
            tsMs = 1000 + seq,
            type = CallMediaFraming.TYPE_PCM16,
            flags = 0,
            payload = payload,
        )

    private fun assertSamePacket(expected: CallMediaFraming.Packet, actual: CallMediaFraming.Packet?) {
        assertNotNull(actual)
        assertArrayEquals(expected.callHash, actual!!.callHash)
        assertEquals(expected.seq, actual.seq)
        assertEquals(expected.tsMs, actual.tsMs)
        assertEquals(expected.type, actual.type)
        assertEquals(expected.flags, actual.flags)
        assertEquals(expected.fragIdx, actual.fragIdx)
        assertEquals(expected.fragTotal, actual.fragTotal)
        assertArrayEquals(expected.payload, actual.payload)
    }

    @Test
    fun knownAnswerMatchesDesktop() {
        val (toAccepter, toInviter) = CallMediaCrypto.deriveKeys(katCallId, katInviterKey, katAccepterKey)
        assertEquals("1e65ab5c7181e9d07eef7431ad33852607627c40495efdb21ffd13aeea600d66", hex(toAccepter))
        assertEquals("a74c082f2028ce8957eb8ef6fda5999aa0514dc8c8f01ecfda3bfe59d0ba0461", hex(toInviter))
        val inviter = CallMediaCrypto.MediaCipher.forCall(
            katCallId, katInviterKey, katAccepterKey, isInviter = true, aead = JdkAead,
        )
        assertEquals(katDatagram, hex(inviter.seal(katPacket())!!))
    }

    @Test
    fun knownAnswerOpensOnTheAccepter() {
        val accepter = CallMediaCrypto.MediaCipher.forCall(
            katCallId, katInviterKey, katAccepterKey, isInviter = false, aead = JdkAead,
        )
        assertSamePacket(katPacket(), accepter.open(unhex(katDatagram)))
    }

    @Test
    fun roundTripBothDirections() {
        val (inviter, accepter) = pair()
        assertSamePacket(packet(seq = 1), accepter.open(inviter.seal(packet(seq = 1))!!))
        assertSamePacket(packet(seq = 2), inviter.open(accepter.seal(packet(seq = 2))!!))
    }

    @Test
    fun largestPacketRoundTrips() {
        val (inviter, accepter) = pair()
        val pkt = packet(payload = ByteArray(CallMediaFraming.MAX_PAYLOAD) { 0x5a })
        assertSamePacket(pkt, accepter.open(inviter.seal(pkt)!!))
    }

    @Test
    fun payloadIsNotVisibleOnTheWire() {
        val (inviter, _) = pair()
        val payload = "plainly audible speech ".repeat(4).toByteArray(Charsets.US_ASCII)
        val sealed = inviter.seal(packet(payload = payload))!!
        assertArrayEquals(CallMediaCrypto.MAGIC, sealed.copyOf(4))
        assertFalse(String(sealed, Charsets.ISO_8859_1).contains("plainly audible"))
        assertNull(CallMediaFraming.decode(sealed))
    }

    @Test
    fun anyFlippedBitIsRejectedAndLeavesTheWindowAlone() {
        val (inviter, accepter) = pair()
        val sealed = inviter.seal(packet())!!
        for (i in sealed.indices) {
            val forged = sealed.copyOf()
            forged[i] = (forged[i].toInt() xor 1).toByte()
            assertNull("byte $i", accepter.open(forged))
        }
        assertSamePacket(packet(), accepter.open(sealed))
    }

    @Test
    fun truncatedAndOversizedAreRejected() {
        val (inviter, accepter) = pair()
        val sealed = inviter.seal(packet())!!
        for (cut in listOf(0, 4, 12, 27, sealed.size - 1)) assertNull(accepter.open(sealed.copyOf(cut)))
        assertNull(accepter.open(sealed + ByteArray(8192)))
    }

    @Test
    fun replayIsRejected() {
        val (inviter, accepter) = pair()
        val sealed = inviter.seal(packet())!!
        assertNotNull(accepter.open(sealed))
        assertNull(accepter.open(sealed))
    }

    @Test
    fun ownPacketReflectedBackIsRejected() {
        val (inviter, _) = pair()
        assertNull(inviter.open(inviter.seal(packet())!!))
    }

    @Test
    fun packetOfAnotherCallIsRejected() {
        val (inviter, _) = pair("cid-1")
        val (_, otherAccepter) = pair("cid-2")
        assertNull(otherAccepter.open(inviter.seal(packet("cid-1"))!!))
    }

    @Test
    fun reorderedPacketsAreAllAcceptedOnce() {
        val (inviter, accepter) = pair()
        val sealed = (1..40).map { inviter.seal(packet(seq = it))!! }
        for (raw in sealed.reversed()) assertNotNull(accepter.open(raw))
        for (raw in sealed) assertNull(accepter.open(raw))
    }

    @Test
    fun countersAreUniqueAcrossThreads() {
        val (inviter, _) = pair()
        val counters = java.util.concurrent.ConcurrentHashMap.newKeySet<Long>()
        val threads = (1..4).map {
            Thread {
                repeat(500) {
                    val sealed = inviter.seal(packet())!!
                    counters.add(java.nio.ByteBuffer.wrap(sealed, 4, 8).long)
                }
            }
        }
        threads.forEach { it.start() }
        threads.forEach { it.join() }
        assertEquals(2000, counters.size)
    }

    @Test
    fun replayWindowBasics() {
        val w = CallMediaCrypto.ReplayWindow()
        assertFalse(w.accept(0))
        assertFalse(w.accept(-1))
        assertTrue(w.accept(1))
        assertTrue(w.accept(2))
        assertFalse(w.accept(2))
        assertFalse(w.accept(1))
    }

    @Test
    fun replayWindowLatePacketAndEdge() {
        val w = CallMediaCrypto.ReplayWindow(size = 8)
        assertTrue(w.accept(10))
        assertTrue(w.accept(3)) // offset 7: last slot of the window
        assertFalse(w.accept(3))
        assertFalse(w.accept(2)) // offset 8: too old
    }

    @Test
    fun replayWindowJumpForgetsOldCounters() {
        val w = CallMediaCrypto.ReplayWindow(size = 8)
        assertTrue(w.accept(1))
        assertTrue(w.accept(100))
        assertFalse(w.accept(1))
        assertFalse(w.accept(92))
        assertTrue(w.accept(93))
        assertFalse(w.accept(100))
    }

    @Test
    fun replayWindowSlotsAreReusedCleanly() {
        // 3 and 11 share a slot in a window of 8; moving the top past 3 must free it.
        val w = CallMediaCrypto.ReplayWindow(size = 8)
        assertTrue(w.accept(3))
        assertTrue(w.accept(12))
        assertTrue(w.accept(11))
        assertFalse(w.accept(11))
        assertTrue(w.accept(5))
        assertFalse(w.accept(4))
    }

    @Test
    fun keyHexRoundTrip() {
        val key = CallMediaCrypto.newKey()
        assertEquals(32, key.size)
        val text = CallMediaCrypto.keyToHex(key)
        assertTrue(CallSignals.isMediaKey(text))
        assertArrayEquals(key, CallMediaCrypto.keyFromHex(text))
        assertNull(CallMediaCrypto.keyFromHex(""))
        assertNull(CallMediaCrypto.keyFromHex(text.uppercase().replace('0', 'A')))
        assertNull(CallMediaCrypto.keyFromHex(text.dropLast(2)))
        assertFalse(CallMediaCrypto.newKey().contentEquals(key))
    }

    @Test
    fun bodyFramingMatchesPlainPacket() {
        val pkt = packet(payload = ByteArray(100) { it.toByte() })
        val plain = pkt.encode()
        assertEquals(CallMediaFraming.HEADER_SIZE + 100, plain.size)
        assertArrayEquals(pkt.encodeBody(), plain.copyOfRange(20, plain.size))
        assertSamePacket(pkt, CallMediaFraming.decode(plain))
        assertSamePacket(pkt, CallMediaFraming.decodeBody(pkt.callHash, pkt.encodeBody()))
        assertNull(CallMediaFraming.decodeBody(pkt.callHash, ByteArray(11)))
    }
}
