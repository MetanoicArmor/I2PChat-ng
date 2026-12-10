package org.i2pchat.android

object NativeEngine {
    val available: Boolean = try {
        System.loadLibrary("i2pchat_jni")
        true
    } catch (_: Throwable) {
        false
    }

    interface Listener {
        /** JSON `{code, level, arg, text}`; replaces [onSystem] for service messages. */
        fun onNotice(json: String)
        fun onSystem(message: String)
        fun onError(message: String)
        fun onHistory(peer: String, json: String)
        fun onDelivery(json: String)
        fun onPeerState(peer: String, state: String, reason: String)
        fun onTransportState(state: String, reason: String)
        fun onTransfer(peer: String, json: String)
        fun onFileReceived(peer: String, path: String)
        /**
         * A received file written as ciphertext. Arrives before the
         * `[file] <id> <name>` history line. `path` is unreadable without the
         * session key, which `nativeStop` destroys.
         */
        fun onSealedFile(peer: String, id: String, displayName: String, path: String)
        fun onImageReceived(peer: String, path: String)
        /**
         * A received picture when the engine was started with `imagesInMemory`:
         * the bytes instead of a file. Arrives before the `[image] <name>`
         * history entry, and nothing was written to storage for it.
         */
        fun onImageData(peer: String, name: String, data: ByteArray)
        fun onImageText(peer: String, text: String)
        fun onContactsChanged()
        fun onGroupMessage(groupId: String)
        fun onLocalAddress(addr: String)
        /**
         * A peer presented an unknown or changed key. The handshake has
         * already been refused; answer with [nativeTrustRespond] and the
         * engine pins the key and dials the peer again on accept.
         */
        fun onTrustPrompt(kind: String, peer: String, newKey: String, oldKey: String)
        /**
         * A peer offers a file. Bytes are spooled to a `.pending` file in the
         * app-private downloads directory until [nativeFileRespond] answers;
         * nothing is named, acknowledged or shown before that.
         */
        fun onFileOffer(peer: String, name: String, size: Long)
        /** Peer asked us to (re)send our avatar over the live channel. */
        fun onAvatarRequest(peer: String)
        /** Audio/video call signaling (`CALL_INVITE|…`, etc.). */
        fun onCallSignal(peer: String, payload: String)
        fun onStarted()
        fun onStartFailed(message: String)
    }

    @JvmStatic external fun nativeInitKeyring()
    @JvmStatic external fun nativeSetListener(listener: Listener?)
    @JvmStatic external fun nativeListProfiles(appRoot: String): String
    /** JSON `{ok, address}` or `{ok:false, code}` (`needs_password`, `wrong_password`, …). */
    @JvmStatic external fun nativeProfileAddress(appRoot: String, profile: String, password: String): String
    @JvmStatic external fun nativeRenameProfile(appRoot: String, from: String, to: String): String
    @JvmStatic external fun nativeDeleteProfile(appRoot: String, profile: String): String
    @JvmStatic external fun nativePrepareRouter(
        dataDir: String,
        host: String,
        samPort: Int,
        httpProxy: Int,
        socksProxy: Int,
        controlHttp: Int,
    ): String
    @JvmStatic external fun nativeStart(
        appRoot: String,
        profile: String,
        samHost: String,
        samPort: Int,
        maxMessages: Int,
        maxAgeDays: Int,
        tunnelLength: Int,
        filesDir: String,
        imagesDir: String,
        profilePassword: String,
        imagesInMemory: Boolean,
    ): String
    @JvmStatic external fun nativeStop()
    /** Writes the plaintext of a sealed download to `dest`. False after the chat has stopped. */
    @JvmStatic external fun nativeDecryptSealed(src: String, dest: String): Boolean
    @JvmStatic external fun nativeTrustRespond(peer: String, keyHex: String, accept: Boolean)
    /** Returns false when the offer is no longer pending (peer dropped, newer offer). */
    @JvmStatic external fun nativeFileRespond(peer: String, accept: Boolean): Boolean
    /** Saves a direct chat in the contact book. Returns the canonical address, or empty if it is not a destination. */
    @JvmStatic external fun nativeRememberPeer(peer: String): String
    @JvmStatic external fun nativeConnectPeer(peer: String): Boolean
    @JvmStatic external fun nativeDisconnectPeer(peer: String)
    @JvmStatic external fun nativeSendText(peer: String, text: String): String
    /** BlindBox immediately, without the reconnect wait. */
    @JvmStatic external fun nativeSendOfflineText(peer: String, text: String): String
    @JvmStatic external fun nativeSendFile(peer: String, path: String, image: Boolean): Boolean

    @JvmStatic external fun nativeLastOutboundFileMsgId(peer: String): String
    /** Authenticated `__SIGNAL__:` payload to a live peer (e.g. `AVATAR_REQUEST`). */
    @JvmStatic external fun nativeSendSignal(peer: String, signal: String): Boolean
    @JvmStatic external fun nativePollBlindbox(): Int
    @JvmStatic external fun nativeSnapshot(): String
    @JvmStatic external fun nativeHistory(peer: String): String
    @JvmStatic external fun nativeGroupHistory(groupId: String): String
    @JvmStatic external fun nativeSetPeerProfile(addr: String, name: String, note: String)
    @JvmStatic external fun nativeSetPeerRetentionDays(addr: String, days: Int)
    /** Pin or unpin a direct chat or group; [pinOrder] ranks among pinned rows. */
    @JvmStatic external fun nativeSetConversationPin(
        id: String,
        group: Boolean,
        pinned: Boolean,
        pinOrder: Int,
    )
    /** Mute or unmute system notifications for a direct chat or group. */
    @JvmStatic external fun nativeSetConversationNotificationsMuted(
        id: String,
        group: Boolean,
        muted: Boolean,
    )
    @JvmStatic external fun nativeRemovePeer(addr: String)
    @JvmStatic external fun nativeForgetPin(addr: String)
    @JvmStatic external fun nativeClearHistory(addr: String)
    /** Removes one row from a direct chat's history, in memory and on disk. False when no row matched. */
    @JvmStatic external fun nativeDeleteMessage(
        peer: String,
        messageId: String,
        kind: String,
        ts: String,
        text: String,
    ): Boolean
    @JvmStatic external fun nativeCreateGroup(title: String, membersJson: String): String
    @JvmStatic external fun nativeUpdateGroup(id: String, title: String, membersJson: String): String
    @JvmStatic external fun nativeDeleteGroup(id: String): Boolean
    @JvmStatic external fun nativeJoinGroup(token: String): String
    @JvmStatic external fun nativeSendGroupText(id: String, text: String)
    @JvmStatic external fun nativeEncodeInvite(id: String): String
    @JvmStatic external fun nativeGroupTopology(id: String): String
    @JvmStatic external fun nativeBackup(
        op: String,
        appRoot: String,
        profile: String,
        path: String,
        passphrase: String,
        includeHistory: Boolean,
    ): String
    @JvmStatic external fun nativeComposeDrafts(save: Boolean, json: String): String
    @JvmStatic external fun nativeSaveReplicas(json: String)
    @JvmStatic external fun nativeSetRetention(maxMessages: Int, maxAgeDays: Int)
    /** Empty string removes the password. Returns an error message, or empty on success. */
    @JvmStatic external fun nativeSetProfilePassword(password: String): String
    /** ChaCha20-Poly1305 (RFC 8439): ciphertext || tag, or null for a wrong key or nonce size. */
    @JvmStatic external fun nativeAeadSeal(
        key: ByteArray,
        nonce: ByteArray,
        aad: ByteArray,
        plain: ByteArray,
    ): ByteArray?
    /** Plaintext, or null when the input does not authenticate. */
    @JvmStatic external fun nativeAeadOpen(
        key: ByteArray,
        nonce: ByteArray,
        aad: ByteArray,
        sealed: ByteArray,
    ): ByteArray?
}
