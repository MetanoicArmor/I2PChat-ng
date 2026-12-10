package org.i2pchat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Forward10
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Replay10
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import org.i2pchat.android.ChatAudioPlaybackService
import org.i2pchat.android.InlineAudioPlayback
import org.i2pchat.android.R
import org.i2pchat.android.formatAudioDuration

/** Foreground mini-player over the conversation while a message audio clip is active. */
@Composable
fun ChatAudioDock(modifier: Modifier = Modifier) {
    val state by InlineAudioPlayback.state.collectAsStateWithLifecycle()
    if (!state.showDock) return

    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        tonalElevation = 6.dp,
        shadowElevation = 8.dp,
    ) {
        Column(
            Modifier
                .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.98f))
                .padding(horizontal = 8.dp, vertical = 6.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(
                    onClick = { InlineAudioPlayback.skip(-ChatAudioPlaybackService.SKIP_MS) },
                    modifier = Modifier.padding(0.dp),
                ) {
                    Icon(
                        Icons.Default.Replay10,
                        contentDescription = stringResource(R.string.audio_skip_back),
                    )
                }
                IconButton(onClick = {
                    if (state.playing) InlineAudioPlayback.pause() else InlineAudioPlayback.play()
                }) {
                    Icon(
                        if (state.playing) Icons.Default.Pause else Icons.Default.PlayArrow,
                        contentDescription = stringResource(
                            if (state.playing) R.string.cd_pause else R.string.cd_play,
                        ),
                    )
                }
                IconButton(
                    onClick = { InlineAudioPlayback.skip(ChatAudioPlaybackService.SKIP_MS) },
                ) {
                    Icon(
                        Icons.Default.Forward10,
                        contentDescription = stringResource(R.string.audio_skip_forward),
                    )
                }
                Column(
                    Modifier
                        .weight(1f)
                        .padding(horizontal = 4.dp),
                ) {
                    Text(
                        state.title,
                        style = MaterialTheme.typography.titleSmall,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        "${formatAudioDuration(state.positionMs)} / ${formatAudioDuration(state.durationMs)}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                IconButton(onClick = { InlineAudioPlayback.stopAndReset() }) {
                    Icon(
                        Icons.Default.Close,
                        contentDescription = stringResource(R.string.audio_close),
                    )
                }
            }
            val dur = state.durationMs
            LinearProgressIndicator(
                progress = {
                    if (dur > 0) (state.positionMs.toFloat() / dur).coerceIn(0f, 1f) else 0f
                },
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 2.dp)
                    .height(14.dp)
                    .pointerInput(dur) {
                        if (dur <= 0) return@pointerInput
                        awaitEachGesture {
                            val down = awaitFirstDown(
                                requireUnconsumed = false,
                                pass = PointerEventPass.Main,
                            )
                            fun seekToX(x: Float) {
                                val frac = (x / size.width.toFloat()).coerceIn(0f, 1f)
                                InlineAudioPlayback.seekTo((frac * dur).toInt())
                            }
                            seekToX(down.position.x)
                            down.consume()
                            while (true) {
                                val event = awaitPointerEvent(PointerEventPass.Main)
                                val change = event.changes.firstOrNull { it.id == down.id } ?: break
                                if (!change.pressed) break
                                seekToX(change.position.x)
                                change.consume()
                            }
                        }
                    },
                trackColor = MaterialTheme.colorScheme.surface,
            )
        }
    }
}