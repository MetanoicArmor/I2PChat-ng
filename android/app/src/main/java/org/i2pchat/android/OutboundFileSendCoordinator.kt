package org.i2pchat.android

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

enum class FileQueueState {
    Pending,
    Sending,
    AwaitingAck,
    DeliveredFlash,
    Failed,
    Cancelled,
}

data class OutboundFileQueueItem(
    val id: String = UUID.randomUUID().toString(),
    val localPath: String,
    val displayName: String,
    val sizeBytes: Long,
    val image: Boolean,
    val state: FileQueueState = FileQueueState.Pending,
    val error: String = "",
    val messageId: String = "",
    val transferredBytes: Long = 0L,
)

data class FileSendQueueUi(
    val peer: String = "",
    val expanded: Boolean = false,
    val items: List<OutboundFileQueueItem> = emptyList(),
    val activeTransferred: Long = 0L,
    val activeSize: Long = 0L,
) {
    val activePercent: Int
        get() = when {
            activeSize <= 0L -> 0
            activeTransferred >= activeSize -> 100
            else -> ((activeTransferred * 100L) / activeSize).toInt().coerceIn(0, 100)
        }
    val active: OutboundFileQueueItem?
        get() = items.firstOrNull {
            it.state == FileQueueState.Sending ||
                it.state == FileQueueState.AwaitingAck ||
                it.state == FileQueueState.DeliveredFlash
        }

    val pendingAfterActive: Int
        get() {
            val activeIx = items.indexOfFirst {
                it.state == FileQueueState.Sending ||
                    it.state == FileQueueState.AwaitingAck ||
                    it.state == FileQueueState.DeliveredFlash
            }
            if (activeIx < 0) {
                return items.count { it.state == FileQueueState.Pending }
            }
            return items.drop(activeIx + 1).count { it.state == FileQueueState.Pending }
        }

    val visible: Boolean
        get() = items.any {
            it.state == FileQueueState.Pending ||
                it.state == FileQueueState.Sending ||
                it.state == FileQueueState.AwaitingAck ||
                it.state == FileQueueState.DeliveredFlash ||
                it.state == FileQueueState.Failed
        }
}

/**
 * Per-peer sequential outbound file queue: sort each user pick by size, append to tail, gate on FILE_ACK.
 */
class OutboundFileSendCoordinator(
    private val scope: CoroutineScope,
    private val callbacks: Callbacks,
) {
    interface Callbacks {
        fun onQueueChanged(peer: String, ui: FileSendQueueUi)
        suspend fun ensureLive(peer: String)
        suspend fun sendFile(peer: String, path: String, image: Boolean): Boolean
        suspend fun abortOutgoing(peer: String)
        fun findFileMessageId(peer: String, absolutePath: String, image: Boolean): String?
        fun lastOutboundFileMsgId(peer: String): String
        fun releaseStaged(peer: String, absolutePath: String, image: Boolean)
    }

    private data class PeerQueue(
        val items: MutableList<OutboundFileQueueItem> = mutableListOf(),
        var worker: Job? = null,
        var expanded: Boolean = false,
    )

    private val peers = ConcurrentHashMap<String, PeerQueue>()
    private val ackWaiters = ConcurrentHashMap<String, CompletableDeferred<Boolean>>()
    private val nameAckWaiters = ConcurrentHashMap<String, CompletableDeferred<Boolean>>()
    private val earlyAckMsgIds = ConcurrentHashMap.newKeySet<String>()
    private val mutex = Mutex()

    fun queueUi(peer: String): FileSendQueueUi {
        val pq = peers[peer] ?: return FileSendQueueUi(peer = peer)
        val active = pq.items.firstOrNull {
            it.state == FileQueueState.Sending ||
                it.state == FileQueueState.AwaitingAck ||
                it.state == FileQueueState.DeliveredFlash
        }
        val total = active?.sizeBytes ?: 0L
        val xfer = active?.transferredBytes ?: 0L
        return FileSendQueueUi(
            peer = peer,
            expanded = pq.expanded,
            items = pq.items.toList(),
            activeTransferred = xfer,
            activeSize = total,
        )
    }

    fun setExpanded(peer: String, expanded: Boolean) {
        val pq = peers.getOrPut(peer) { PeerQueue() }
        pq.expanded = expanded
        publish(peer)
    }

    fun enqueue(peer: String, batch: List<OutboundFileQueueItem>) {
        if (batch.isEmpty()) return
        val sorted = batch.sortedWith(compareBy({ it.sizeBytes }, { it.displayName.lowercase() }))
        val pq = peers.getOrPut(peer) { PeerQueue() }
        pq.items.addAll(sorted)
        publish(peer)
        startWorker(peer)
    }

    fun cancelPending(peer: String, itemId: String) {
        val pq = peers[peer] ?: return
        val ix = pq.items.indexOfFirst { it.id == itemId && it.state == FileQueueState.Pending }
        if (ix < 0) return
        val old = pq.items[ix]
        pq.items[ix] = old.copy(state = FileQueueState.Cancelled)
        callbacks.releaseStaged(peer, old.localPath, old.image)
        prune(peer)
        publish(peer)
    }

    fun reorderPending(peer: String, orderedIds: List<String>) {
        val pq = peers[peer] ?: return
        val pending = pq.items.filter { it.state == FileQueueState.Pending }
        if (pending.isEmpty() || orderedIds.size != pending.size) return
        val byId = pending.associateBy { it.id }
        if (orderedIds.toSet() != byId.keys) return
        val ordered = orderedIds.mapNotNull { byId[it] }
        if (ordered.size != pending.size) return
        val rebuilt = mutableListOf<OutboundFileQueueItem>()
        var pi = 0
        for (it in pq.items) {
            if (it.state == FileQueueState.Pending) {
                rebuilt.add(ordered[pi++])
            } else {
                rebuilt.add(it)
            }
        }
        pq.items.clear()
        pq.items.addAll(rebuilt)
        publish(peer)
    }

    fun retryFailed(peer: String, itemId: String) {
        val pq = peers[peer] ?: return
        val ix = pq.items.indexOfFirst { it.id == itemId && it.state == FileQueueState.Failed }
        if (ix < 0) return
        val old = pq.items[ix]
        pq.items[ix] = old.copy(
            state = FileQueueState.Pending,
            error = "",
            transferredBytes = 0L,
            messageId = "",
        )
        publish(peer)
        startWorker(peer)
    }

    fun dismissFailed(peer: String, itemId: String) {
        val pq = peers[peer] ?: return
        val ix = pq.items.indexOfFirst { it.id == itemId && it.state == FileQueueState.Failed }
        if (ix < 0) return
        val old = pq.items[ix]
        pq.items[ix] = old.copy(state = FileQueueState.Cancelled)
        prune(peer)
        publish(peer)
    }

    fun movePending(peer: String, itemId: String, delta: Int) {
        val pq = peers[peer] ?: return
        val pending = pq.items.filter { it.state == FileQueueState.Pending }.toMutableList()
        val from = pending.indexOfFirst { it.id == itemId }
        if (from < 0) return
        val to = (from + delta).coerceIn(0, pending.lastIndex)
        if (to == from) return
        val moved = pending.removeAt(from)
        pending.add(to, moved)
        val rebuilt = mutableListOf<OutboundFileQueueItem>()
        var pi = 0
        for (it in pq.items) {
            if (it.state == FileQueueState.Pending) {
                rebuilt.add(pending[pi++])
            } else {
                rebuilt.add(it)
            }
        }
        pq.items.clear()
        pq.items.addAll(rebuilt)
        publish(peer)
    }

    fun abortActive(peer: String) {
        scope.launch(Dispatchers.IO) {
            callbacks.abortOutgoing(peer)
            mutex.withLock {
                val pq = peers[peer] ?: return@withLock
                val ix = pq.items.indexOfFirst {
                    it.state == FileQueueState.Sending || it.state == FileQueueState.AwaitingAck
                }
                if (ix >= 0) {
                    val cur = pq.items[ix]
                    pq.items[ix] = cur.copy(state = FileQueueState.Failed, error = "cancelled")
                    callbacks.releaseStaged(peer, cur.localPath, cur.image)
                }
                publish(peer)
            }
        }
    }

    fun onTransferProgress(peer: String, name: String, transferred: Long, size: Long, incoming: Boolean) {
        if (incoming) return
        val pq = peers[peer] ?: return
        val ix = pq.items.indexOfFirst {
            it.state == FileQueueState.Sending || it.state == FileQueueState.AwaitingAck ||
                it.state == FileQueueState.DeliveredFlash
        }
        if (ix < 0) return
        val cur = pq.items[ix]
        if (!namesMatch(name, cur.displayName)) return
        val xfer = transferred.coerceAtLeast(0L)
        val total = if (size > 0L) size else cur.sizeBytes
        pq.items[ix] = cur.copy(transferredBytes = xfer.coerceAtMost(total))
        publish(peer)
    }

    private fun namesMatch(transferName: String, displayName: String): Boolean {
        if (transferName.isBlank() || displayName.isBlank()) return false
        if (transferName == displayName) return true
        return File(transferName).name == displayName ||
            transferName.endsWith(displayName) ||
            displayName.endsWith(File(transferName).name)
    }

    fun onDelivery(json: String) {
        val o = runCatching { JSONObject(json) }.getOrNull() ?: return
        val state = o.optString("state", "")
        if (!state.equals("delivered", ignoreCase = true)) return
        val msgId = o.optString("msgId", "")
        if (msgId.isNotBlank()) {
            val waiter = ackWaiters.remove(msgId)
            if (waiter != null) {
                waiter.complete(true)
            } else {
                earlyAckMsgIds.add(msgId)
            }
        }
    }

    fun onFileDeliveredByName(displayName: String) {
        val base = File(displayName).name
        if (base.isBlank()) return
        nameAckWaiters.remove(base)?.complete(true)
        nameAckWaiters.remove(displayName)?.complete(true)
    }

    private suspend fun resolveFileMessageId(
        peer: String,
        path: String,
        image: Boolean,
    ): String {
        repeat(40) {
            val nativeId = callbacks.lastOutboundFileMsgId(peer).trim()
            if (nativeId.isNotBlank()) return nativeId
            val fromHistory = callbacks.findFileMessageId(peer, path, image)?.trim().orEmpty()
            if (fromHistory.isNotBlank()) return fromHistory
            delay(25)
        }
        return callbacks.lastOutboundFileMsgId(peer).trim().ifBlank {
            callbacks.findFileMessageId(peer, path, image)?.trim().orEmpty()
        }
    }

    private fun publish(peer: String) {
        callbacks.onQueueChanged(peer, queueUi(peer))
    }

    private fun startWorker(peer: String) {
        val pq = peers.getOrPut(peer) { PeerQueue() }
        if (pq.worker?.isActive == true) return
        pq.worker = scope.launch(Dispatchers.IO) {
            runLoop(peer)
        }
    }

    private suspend fun runLoop(peer: String) {
        while (true) {
            val next = mutex.withLock {
                val pq = peers[peer] ?: return
                pq.items.firstOrNull { it.state == FileQueueState.Pending }
            } ?: return

            val sendingIx = mutex.withLock {
                val pq = peers[peer] ?: return
                val ix = pq.items.indexOfFirst { it.id == next.id }
                if (ix < 0) return
                pq.items[ix] = next.copy(state = FileQueueState.Sending, transferredBytes = 0L)
                publish(peer)
                ix
            }

            callbacks.ensureLive(peer)
            val path = next.localPath
            val ok = callbacks.sendFile(peer, path, next.image)
            if (!ok) {
                mutex.withLock {
                    val pq = peers[peer] ?: return
                    pq.items[sendingIx] = next.copy(state = FileQueueState.Failed, error = "send failed")
                    callbacks.releaseStaged(peer, next.localPath, next.image)
                    publish(peer)
                }
                continue
            }

            val msgId = resolveFileMessageId(peer, path, next.image)
            mutex.withLock {
                val pq = peers[peer] ?: return
                val xfer = pq.items[sendingIx].transferredBytes.coerceIn(0L, next.sizeBytes)
                pq.items[sendingIx] = next.copy(
                    state = FileQueueState.AwaitingAck,
                    messageId = msgId,
                    transferredBytes = xfer,
                )
                publish(peer)
            }

            val acked = when {
                msgId.isNotBlank() && earlyAckMsgIds.remove(msgId) -> true
                msgId.isNotBlank() -> {
                    val deferred = CompletableDeferred<Boolean>()
                    ackWaiters[msgId] = deferred
                    withTimeoutOrNull(ACK_WAIT_MS) { deferred.await() } == true
                }
                else -> {
                    val base = next.displayName
                    val deferred = CompletableDeferred<Boolean>()
                    nameAckWaiters[base] = deferred
                    withTimeoutOrNull(ACK_WAIT_MS) { deferred.await() } == true
                }
            }

            mutex.withLock {
                val pq = peers[peer] ?: return
                if (!acked) {
                    pq.items[sendingIx] = next.copy(
                        state = FileQueueState.Failed,
                        error = "ack timeout",
                        messageId = msgId,
                    )
                    callbacks.releaseStaged(peer, next.localPath, next.image)
                    publish(peer)
                    return
                }
                pq.items[sendingIx] = next.copy(
                    state = FileQueueState.DeliveredFlash,
                    messageId = msgId,
                )
                publish(peer)
            }
            delay(DELIVERED_FLASH_MS)
            mutex.withLock {
                val pq = peers[peer] ?: return
                pq.items[sendingIx] = next.copy(state = FileQueueState.Cancelled)
                callbacks.releaseStaged(peer, next.localPath, next.image)
                prune(peer)
                publish(peer)
            }
        }
    }

    private fun prune(peer: String) {
        val pq = peers[peer] ?: return
        pq.items.removeAll { it.state == FileQueueState.Cancelled }
        if (pq.items.isEmpty()) {
            peers.remove(peer)
        }
    }

    companion object {
        private const val ACK_WAIT_MS = 30L * 60L * 1000L
        private const val DELIVERED_FLASH_MS = 1500L
    }
}