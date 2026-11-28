package org.i2pchat.android

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.BitSet
import java.util.concurrent.atomic.AtomicLong
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * End-to-end encryption of call media, datagram format `I2C3`.
 * Mirrors i2pchat/core/call_crypto.py; the two must stay byte-compatible.
 *
 * Key agreement: each side adds 32 random bytes to its call signal as a trailing
 * `k=<hex>` field, the inviter in CALL_INVITE and the accepter in CALL_ACCEPT.
 * A peer that sends no key is an older client; the call then uses plain `I2C2`.
 *
 *     salt = SHA-256("I2PCHAT-CALL1-SALT|" + callId)
 *     prk  = HKDF-Extract(salt, inviterKey || accepterKey)
 *     keyInviterToAccepter = HKDF-Expand(prk, "I2PCHAT-CALL1|media|i2a", 32)
 *     keyAccepterToInviter = HKDF-Expand(prk, "I2PCHAT-CALL1|media|a2i", 32)
 *
 * Datagram:
 *
 *     "I2C3" counter(8, BE) ChaCha20-Poly1305(key, nonce, aad, body)
 *
 *     nonce = 00 00 00 00 || counter
 *     aad   = "I2C3" || callHash(16)
 *     body  = seq(4) tsMs(4) type(1) flags(1) fragIdx(1) fragTotal(1) payload
 *
 * `counter` starts at 1 and grows by one per datagram in each direction. The
 * receiver keeps a sliding window over it and drops repeats.
 */
object CallMediaCrypto {
    val MAGIC = byteArrayOf('I'.code.toByte(), '2'.code.toByte(), 'C'.code.toByte(), '3'.code.toByte())
    const val KEY_SIZE = 32
    const val TAG_SIZE = 16
    const val NONCE_SIZE = 12
    private const val COUNTER_SIZE = 8
    const val OVERHEAD = 4 + COUNTER_SIZE + TAG_SIZE
    const val MAX_SIZE = OVERHEAD + CallMediaFraming.BODY_HEADER_SIZE + CallMediaFraming.MAX_PACKET_PAYLOAD

    /**
     * Media runs over several tunnels with different latency, so packets overtake
     * each other by far more than the 64 a TCP-like window would allow.
     */
    const val REPLAY_WINDOW = 1024

    private val saltLabel = "I2PCHAT-CALL1-SALT|".toByteArray(Charsets.US_ASCII)
    private val infoInviterToAccepter = "I2PCHAT-CALL1|media|i2a".toByteArray(Charsets.US_ASCII)
    private val infoAccepterToInviter = "I2PCHAT-CALL1|media|a2i".toByteArray(Charsets.US_ASCII)
    private val secureRandom = SecureRandom()

    /** ChaCha20-Poly1305 (RFC 8439). Both calls return null instead of throwing. */
    interface Aead {
        /** ciphertext || tag */
        fun seal(key: ByteArray, nonce: ByteArray, aad: ByteArray, plain: ByteArray): ByteArray?

        /** Plaintext, or null when [sealed] does not authenticate. */
        fun open(key: ByteArray, nonce: ByteArray, aad: ByteArray, sealed: ByteArray): ByteArray?
    }

    /**
     * libsodium through JNI. javax.crypto gained ChaCha20-Poly1305 only in API 28
     * and the app supports API 26.
     */
    object NativeAead : Aead {
        override fun seal(key: ByteArray, nonce: ByteArray, aad: ByteArray, plain: ByteArray): ByteArray? =
            runCatching { NativeEngine.nativeAeadSeal(key, nonce, aad, plain) }.getOrNull()

        override fun open(key: ByteArray, nonce: ByteArray, aad: ByteArray, sealed: ByteArray): ByteArray? =
            runCatching { NativeEngine.nativeAeadOpen(key, nonce, aad, sealed) }.getOrNull()
    }

    /** True when the native library can seal and open a packet. Checked once. */
    val available: Boolean by lazy {
        if (!NativeEngine.available) return@lazy false
        val key = ByteArray(KEY_SIZE)
        val nonce = ByteArray(NONCE_SIZE)
        val probe = byteArrayOf(1, 2, 3)
        val sealed = NativeAead.seal(key, nonce, MAGIC, probe)
        sealed != null &&
            sealed.size == probe.size + TAG_SIZE &&
            NativeAead.open(key, nonce, MAGIC, sealed)?.contentEquals(probe) == true
    }

    fun newKey(): ByteArray = ByteArray(KEY_SIZE).also { secureRandom.nextBytes(it) }

    fun keyToHex(key: ByteArray): String = key.joinToString("") { "%02x".format(it) }

    /** Null unless [hex] is exactly the form [CallSignals.isMediaKey] accepts. */
    fun keyFromHex(hex: String): ByteArray? {
        if (!CallSignals.isMediaKey(hex)) return null
        return ByteArray(KEY_SIZE) { hex.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }

    private fun hmacSha256(key: ByteArray, data: ByteArray): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return mac.doFinal(data)
    }

    /** HKDF-Expand for one 32-byte block, which is all a media key needs. */
    private fun hkdfExpand32(prk: ByteArray, info: ByteArray): ByteArray = hmacSha256(prk, info + byteArrayOf(1))

    /** Keys for one call: first inviter -> accepter, second accepter -> inviter. */
    fun deriveKeys(callId: String, inviterKey: ByteArray, accepterKey: ByteArray): Pair<ByteArray, ByteArray> {
        require(inviterKey.size == KEY_SIZE && accepterKey.size == KEY_SIZE) { "call media key must be 32 bytes" }
        val salt = MessageDigest.getInstance("SHA-256")
            .digest(saltLabel + callId.toByteArray(Charsets.UTF_8))
        val prk = hmacSha256(salt, inviterKey + accepterKey)
        return hkdfExpand32(prk, infoInviterToAccepter) to hkdfExpand32(prk, infoAccepterToInviter)
    }

    /**
     * Remembers the last [size] packet counters and refuses a repeated one.
     * Counters are compared as signed: a sender would need 2^63 packets to get
     * past that, so anything negative is simply not fresh.
     */
    class ReplayWindow(private val size: Int = REPLAY_WINDOW) {
        private val seen = BitSet(size) // slot `counter % size`
        private var top = 0L // highest counter accepted; the first packet carries 1

        fun fresh(counter: Long): Boolean {
            if (counter <= 0L) return false
            if (counter > top) return true
            if (top - counter >= size) return false
            return !seen.get((counter % size).toInt())
        }

        /** Records [counter]. False when it is a repeat or older than the window. */
        fun accept(counter: Long): Boolean {
            if (!fresh(counter)) return false
            if (counter > top) {
                if (counter - top >= size) {
                    seen.clear()
                } else {
                    // Slots between the old top and the new one still hold
                    // counters that just left the window.
                    var skipped = top + 1
                    while (skipped < counter) {
                        seen.clear((skipped % size).toInt())
                        skipped += 1
                    }
                }
                top = counter
            }
            seen.set((counter % size).toInt())
            return true
        }
    }

    /** Seals outgoing and opens incoming media datagrams of one call. */
    class MediaCipher(
        private val sendKey: ByteArray,
        private val recvKey: ByteArray,
        private val callHash: ByteArray,
        private val aead: Aead = NativeAead,
    ) {
        init {
            require(sendKey.size == KEY_SIZE && recvKey.size == KEY_SIZE) { "call media key must be 32 bytes" }
            require(callHash.size == 16) { "callHash must be 16 bytes" }
        }

        private val aad = MAGIC + callHash

        // Audio, video and keyframe requests are sent from different threads; a
        // counter handed out twice would reuse a nonce.
        private val sendCounter = AtomicLong(0)
        private val window = ReplayWindow()

        private fun nonce(counter: Long): ByteArray =
            ByteBuffer.allocate(NONCE_SIZE).order(ByteOrder.BIG_ENDIAN).putInt(0).putLong(counter).array()

        /** Null only when the cipher itself failed; the caller must not send the packet in the clear. */
        fun seal(pkt: CallMediaFraming.Packet): ByteArray? {
            val counter = sendCounter.incrementAndGet()
            val sealed = aead.seal(sendKey, nonce(counter), aad, pkt.encodeBody()) ?: return null
            return ByteBuffer.allocate(MAGIC.size + COUNTER_SIZE + sealed.size).order(ByteOrder.BIG_ENDIAN)
                .put(MAGIC).putLong(counter).put(sealed).array()
        }

        /** Decrypts one datagram. Null for anything that is not a fresh, authentic packet. */
        @Synchronized
        fun open(data: ByteArray): CallMediaFraming.Packet? {
            if (data.size < OVERHEAD + CallMediaFraming.BODY_HEADER_SIZE || data.size > MAX_SIZE) return null
            for (i in MAGIC.indices) if (data[i] != MAGIC[i]) return null
            val counter = ByteBuffer.wrap(data, MAGIC.size, COUNTER_SIZE).order(ByteOrder.BIG_ENDIAN).long
            if (!window.fresh(counter)) return null
            val sealed = data.copyOfRange(MAGIC.size + COUNTER_SIZE, data.size)
            val body = aead.open(recvKey, nonce(counter), aad, sealed) ?: return null
            val pkt = CallMediaFraming.decodeBody(callHash, body) ?: return null
            // Only an authenticated packet may move the window: a forged counter
            // would otherwise push real packets out of it.
            if (!window.accept(counter)) return null
            return pkt
        }

        companion object {
            fun forCall(
                callId: String,
                inviterKey: ByteArray,
                accepterKey: ByteArray,
                isInviter: Boolean,
                aead: Aead = NativeAead,
            ): MediaCipher {
                val (toAccepter, toInviter) = deriveKeys(callId, inviterKey, accepterKey)
                val hash = CallSignals.callIdHash16(callId)
                return if (isInviter) {
                    MediaCipher(sendKey = toAccepter, recvKey = toInviter, callHash = hash, aead = aead)
                } else {
                    MediaCipher(sendKey = toInviter, recvKey = toAccepter, callHash = hash, aead = aead)
                }
            }
        }
    }
}
