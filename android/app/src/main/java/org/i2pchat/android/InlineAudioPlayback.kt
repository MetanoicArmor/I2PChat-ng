package org.i2pchat.android

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.util.Locale

/** Stable id for one inline audio attachment in a message bubble. */
data class InlineAudioKey(
    val messageId: String = "",
    val path: String = "",
    val sealedId: String = "",
) {
    fun cacheId(): String = when {
        messageId.isNotBlank() -> "m:$messageId"
        path.isNotBlank() -> "p:$path"
        sealedId.isNotBlank() -> "s:$sealedId"
        else -> ""
    }
}

data class InlineAudioUiState(
    val active: Boolean = false,
    val key: InlineAudioKey? = null,
    val title: String = "",
    val playing: Boolean = false,
    val loading: Boolean = false,
    val positionMs: Int = 0,
    val durationMs: Int = 0,
    val failed: Boolean = false,
) {
    val showDock: Boolean get() = active && key != null
}

/**
 * Single shared inline-audio session for chat bubbles, the in-chat dock, and the
 * media notification. At most one clip plays at a time.
 */
object InlineAudioPlayback {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val _state = MutableStateFlow(InlineAudioUiState())
    val state: StateFlow<InlineAudioUiState> = _state.asStateFlow()

    private var appContext: Context? = null
    private var player: MediaPlayer? = null
    private var tickJob: Job? = null
  /** Copy pinned while playing so ephemeral view-cache deletes cannot stop [MediaPlayer]. */
    @Volatile private var pinnedFile: File? = null

    fun isPinnedPlaybackFile(file: File): Boolean {
        val pinned = pinnedFile ?: return false
        val mine = runCatching { file.canonicalFile }.getOrNull() ?: return false
        val keep = runCatching { pinned.canonicalFile }.getOrNull() ?: return false
        return mine == keep
    }

    fun init(context: Context) {
        appContext = context.applicationContext
    }

    fun matches(key: InlineAudioKey): Boolean =
        _state.value.key?.cacheId() == key.cacheId() && key.cacheId().isNotBlank()

    fun toggle(
        key: InlineAudioKey,
        title: String,
        path: String,
        sealedId: String,
        onNeedResolve: ((String) -> Unit) -> Unit,
    ) {
        if (matches(key) && player != null) {
            if (_state.value.playing) pause() else resume()
            return
        }
        open(key, title, path, sealedId, onNeedResolve)
    }

    fun play() {
        val mp = player ?: return
        if (_state.value.playing) return
        runCatching {
            if (!mp.isPlaying) mp.start()
        }.onFailure { fail() }.onSuccess {
            _state.update { it.copy(playing = true) }
            startTicks()
            ensureForeground()
        }
    }

    fun pause() {
        player?.let { runCatching { if (it.isPlaying) it.pause() } }
        tickJob?.cancel()
        tickJob = null
        _state.update { it.copy(playing = false, positionMs = readPosition()) }
    }

    fun resume() {
        val mp = player ?: return
        runCatching {
            if (!mp.isPlaying) mp.start()
        }.onFailure { fail() }.onSuccess {
            _state.update { it.copy(playing = true) }
            startTicks()
            ensureForeground()
        }
    }

    fun seekTo(ms: Int) {
        val dur = _state.value.durationMs
        val pos = ms.coerceIn(0, dur.coerceAtLeast(0))
        runCatching { player?.seekTo(pos) }
        _state.update { it.copy(positionMs = pos) }
    }

    fun skip(deltaMs: Int) {
        seekTo(_state.value.positionMs + deltaMs)
    }

    /** Stops playback, tears down the notification, and resets bubble progress. */
    fun stopAndReset() {
        tickJob?.cancel()
        tickJob = null
        player?.let { runCatching { it.release() } }
        player = null
        pinnedFile?.let { runCatching { it.delete() } }
        pinnedFile = null
        _state.value = InlineAudioUiState()
        ChatAudioPlaybackService.stop(appContext ?: return)
    }

    fun consumeFailure(): Boolean {
        val failed = _state.value.failed
        if (failed) _state.update { it.copy(failed = false) }
        return failed
    }

    private fun open(
        key: InlineAudioKey,
        title: String,
        path: String,
        sealedId: String,
        onNeedResolve: ((String) -> Unit) -> Unit,
    ) {
        releasePlayerOnly()
        _state.value = InlineAudioUiState(
            active = true,
            key = key,
            title = title,
            loading = true,
        )
        when {
            path.isNotBlank() -> prepareFile(key, title, path)
            sealedId.isNotBlank() -> {
                onNeedResolve { plain ->
                    if (plain.isBlank()) fail() else prepareFile(key, title, plain)
                }
            }
            else -> fail()
        }
    }

    private fun prepareFile(key: InlineAudioKey, title: String, file: String) {
        val playPath = pinForPlayback(key, file)
        val mp = MediaPlayer()
        player = mp
        runCatching {
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build(),
            )
            mp.setDataSource(playPath)
            mp.setOnPreparedListener {
                _state.value = InlineAudioUiState(
                    active = true,
                    key = key,
                    title = title,
                    playing = true,
                    loading = false,
                    durationMs = it.duration,
                    positionMs = 0,
                )
                runCatching { it.start() }.onFailure { fail() }
                startTicks()
                ensureForeground()
            }
            mp.setOnCompletionListener {
                tickJob?.cancel()
                tickJob = null
                runCatching { it.seekTo(0) }
                _state.update { s ->
                    s.copy(playing = false, positionMs = 0)
                }
            }
            mp.setOnErrorListener { _, _, _ -> fail(); true }
            mp.prepareAsync()
        }.onFailure { fail() }
    }

    private fun fail() {
        tickJob?.cancel()
        tickJob = null
        player?.let { runCatching { it.release() } }
        player = null
        _state.update {
            it.copy(
                active = false,
                playing = false,
                loading = false,
                failed = true,
                positionMs = 0,
            )
        }
        ChatAudioPlaybackService.stop(appContext ?: return)
    }

    private fun releasePlayerOnly() {
        tickJob?.cancel()
        tickJob = null
        player?.let { runCatching { it.release() } }
        player = null
        pinnedFile?.let { runCatching { it.delete() } }
        pinnedFile = null
    }

    private fun pinForPlayback(key: InlineAudioKey, sourcePath: String): String {
        val ctx = appContext ?: return sourcePath
        val src = File(sourcePath)
        if (!src.isFile) return sourcePath
        val pinDir = File(ctx.cacheDir, "incoming/playback").apply { mkdirs() }
        val ext = src.name.substringAfterLast('.', missingDelimiterValue = "")
        val suffix = if (ext.isNotBlank()) ".$ext" else ".bin"
        val dest = File(pinDir, "clip_${key.cacheId().hashCode()}$suffix")
        if (src.canonicalPath != dest.canonicalPath) {
            src.copyTo(dest, overwrite = true)
        }
        pinnedFile = dest
        return dest.absolutePath
    }

    private fun readPosition(): Int =
        player?.let { runCatching { it.currentPosition }.getOrDefault(0) } ?: 0

    private fun startTicks() {
        tickJob?.cancel()
        tickJob = scope.launch {
            while (isActive) {
                if (_state.value.playing) {
                    _state.update { it.copy(positionMs = readPosition()) }
                }
                delay(250)
            }
        }
    }

    private fun ensureForeground() {
        val ctx = appContext ?: return
        ChatAudioPlaybackService.start(ctx)
    }
}

fun formatAudioDuration(ms: Int): String {
    val total = (ms / 1000).coerceAtLeast(0)
    return String.format(Locale.US, "%d:%02d", total / 60, total % 60)
}