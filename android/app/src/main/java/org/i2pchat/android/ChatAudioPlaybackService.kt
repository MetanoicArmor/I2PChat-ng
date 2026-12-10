package org.i2pchat.android

import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.media.app.NotificationCompat.MediaStyle
import android.support.v4.media.session.MediaSessionCompat
import android.support.v4.media.session.PlaybackStateCompat
import android.support.v4.media.MediaMetadataCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/**
 * Foreground media notification while a chat audio clip is playing.
 * Transport controls stay in sync with [InlineAudioPlayback].
 */
class ChatAudioPlaybackService : Service() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var collectJob: Job? = null
    private lateinit var mediaSession: MediaSessionCompat

    override fun onCreate() {
        super.onCreate()
        mediaSession = MediaSessionCompat(this, TAG).apply {
            setCallback(sessionCallback)
            isActive = true
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                InlineAudioPlayback.stopAndReset()
                return START_NOT_STICKY
            }
            ACTION_TOGGLE -> {
                val st = InlineAudioPlayback.state.value
                if (st.playing) InlineAudioPlayback.pause() else InlineAudioPlayback.play()
            }
            ACTION_REWIND -> InlineAudioPlayback.skip(-SKIP_MS)
            ACTION_FORWARD -> InlineAudioPlayback.skip(SKIP_MS)
            Intent.ACTION_MEDIA_BUTTON -> {
                androidx.media.session.MediaButtonReceiver.handleIntent(mediaSession, intent)
            }
        }
        if (collectJob == null) {
            collectJob = serviceScope.launch {
                InlineAudioPlayback.state.collectLatest { state ->
                    if (!state.active) {
                        stopForeground(STOP_FOREGROUND_REMOVE)
                        stopSelf()
                    } else {
                        val notification = buildNotification(state)
                        startForeground(NotificationHelper.AUDIO_PLAYBACK_ID, notification)
                        updateSession(state)
                    }
                }
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        collectJob?.cancel()
        serviceScope.cancel()
        mediaSession.run {
            isActive = false
            release()
        }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private val sessionCallback = object : MediaSessionCompat.Callback() {
        override fun onPlay() {
            InlineAudioPlayback.play()
        }

        override fun onPause() {
            InlineAudioPlayback.pause()
        }

        override fun onSeekTo(pos: Long) {
            InlineAudioPlayback.seekTo(pos.toInt())
        }

        override fun onRewind() {
            InlineAudioPlayback.skip(-SKIP_MS)
        }

        override fun onFastForward() {
            InlineAudioPlayback.skip(SKIP_MS)
        }

        override fun onStop() {
            InlineAudioPlayback.stopAndReset()
        }
    }

    private fun buildNotification(state: InlineAudioUiState): android.app.Notification {
        val rewind = actionPendingIntent(ACTION_REWIND, 10)
        val toggle = actionPendingIntent(
            ACTION_TOGGLE,
            11,
        )
        val forward = actionPendingIntent(ACTION_FORWARD, 12)
        val close = actionPendingIntent(ACTION_STOP, 13)

        val playPauseIcon = if (state.playing) android.R.drawable.ic_media_pause
        else android.R.drawable.ic_media_play
        val playPauseLabel = getString(if (state.playing) R.string.cd_pause else R.string.cd_play)

        val open = PendingIntent.getActivity(
            this,
            14,
            Intent(this, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        return NotificationCompat.Builder(this, NotificationHelper.AUDIO_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_notify)
            .setContentTitle(state.title.ifBlank { getString(R.string.app_name) })
            .setContentText(
                getString(
                    R.string.audio_notification_progress,
                    formatAudioDuration(state.positionMs),
                    formatAudioDuration(state.durationMs),
                ),
            )
            .setContentIntent(open)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOnlyAlertOnce(true)
            .setOngoing(state.playing)
            .addAction(android.R.drawable.ic_media_rew, getString(R.string.audio_skip_back), rewind)
            .addAction(playPauseIcon, playPauseLabel, toggle)
            .addAction(android.R.drawable.ic_media_ff, getString(R.string.audio_skip_forward), forward)
            .addAction(
                android.R.drawable.ic_menu_close_clear_cancel,
                getString(R.string.audio_close),
                close,
            )
            .setStyle(
                MediaStyle()
                    .setMediaSession(mediaSession.sessionToken)
                    .setShowActionsInCompactView(0, 1, 2)
                    .setShowCancelButton(true)
                    .setCancelButtonIntent(close),
            )
            .build()
    }

    private fun updateSession(state: InlineAudioUiState) {
        val actions = (
            PlaybackStateCompat.ACTION_PLAY or
                PlaybackStateCompat.ACTION_PAUSE or
                PlaybackStateCompat.ACTION_SEEK_TO or
                PlaybackStateCompat.ACTION_REWIND or
                PlaybackStateCompat.ACTION_FAST_FORWARD or
                PlaybackStateCompat.ACTION_STOP
            )
        val playbackState = PlaybackStateCompat.Builder()
            .setActions(actions)
            .setState(
                if (state.playing) PlaybackStateCompat.STATE_PLAYING
                else PlaybackStateCompat.STATE_PAUSED,
                state.positionMs.toLong(),
                1f,
            )
            .build()
        val metadata = MediaMetadataCompat.Builder()
            .putString(MediaMetadataCompat.METADATA_KEY_TITLE, state.title)
            .putLong(MediaMetadataCompat.METADATA_KEY_DURATION, state.durationMs.toLong().coerceAtLeast(0))
            .build()
        mediaSession.setPlaybackState(playbackState)
        mediaSession.setMetadata(metadata)
    }

    private fun actionPendingIntent(action: String, requestCode: Int): PendingIntent {
        val intent = Intent(this, ChatAudioPlaybackService::class.java).setAction(action)
        return PendingIntent.getService(
            this,
            requestCode,
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    }

    companion object {
        private const val TAG = "ChatAudioPlayback"
        const val ACTION_STOP = "org.i2pchat.android.action.AUDIO_STOP"
        const val ACTION_TOGGLE = "org.i2pchat.android.action.AUDIO_TOGGLE"
        const val ACTION_REWIND = "org.i2pchat.android.action.AUDIO_REWIND"
        const val ACTION_FORWARD = "org.i2pchat.android.action.AUDIO_FORWARD"
        const val SKIP_MS = 10_000

        fun start(context: Context) {
            val app = context.applicationContext
            val intent = Intent(app, ChatAudioPlaybackService::class.java)
            runCatching { app.startForegroundService(intent) }
                .recoverCatching { app.startService(intent) }
        }

        fun stop(context: Context) {
            val app = context.applicationContext
            app.stopService(Intent(app, ChatAudioPlaybackService::class.java))
        }
    }
}