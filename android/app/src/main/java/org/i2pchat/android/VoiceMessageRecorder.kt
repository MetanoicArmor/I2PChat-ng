package org.i2pchat.android

import android.content.Context
import android.media.MediaRecorder
import android.os.Build
import android.util.Log
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/** Voice notes as Opus-in-Ogg (16 kHz mono, low bitrate) for chat file transfer. */
object VoiceMessageRecorder {
    const val SAMPLE_RATE_HZ = 48_000
    const val BIT_RATE_BPS = 24_000
    const val MAX_DURATION_MS = 180_000
    /** Reject accidental taps and encoder headers with almost no audio. */
    const val MIN_OUTPUT_BYTES = 800L
    /** Below this, MediaRecorder heard only the noise floor. */
    const val MIN_PEAK_AMPLITUDE = 400

    private const val TAG = "VoiceMessage"

    fun isSupported(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q

    fun createOutputFile(context: Context): File {
        val root = File(context.cacheDir, "voice-out").apply { mkdirs() }
        val dir = File(root, System.nanoTime().toString()).apply { mkdirs() }
        val stamp = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date())
        return File(dir, "voice-$stamp.ogg")
    }

    class Session(
        private val context: Context,
        private val output: File,
    ) {
        private var recorder: MediaRecorder? = null
        private val released = AtomicBoolean(false)
        private var peakAmplitude = 0

        val path: File get() = output

        /** Loudest sample since the last call. MediaRecorder resets the value each read. */
        fun pollAmplitude(): Int {
            val level = runCatching { recorder?.maxAmplitude ?: 0 }.getOrDefault(0)
            if (level > peakAmplitude) peakAmplitude = level
            return peakAmplitude
        }

        fun start(): Boolean {
            if (released.get()) return false
            output.parentFile?.mkdirs()
            val rec = newRecorder(context) ?: return false
            return runCatching {
                rec.setAudioSource(MediaRecorder.AudioSource.MIC)
                rec.setOutputFormat(MediaRecorder.OutputFormat.OGG)
                rec.setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
                rec.setAudioSamplingRate(SAMPLE_RATE_HZ)
                rec.setAudioEncodingBitRate(BIT_RATE_BPS)
                rec.setAudioChannels(1)
                rec.setMaxDuration(MAX_DURATION_MS)
                rec.setOutputFile(output.absolutePath)
                rec.setOnInfoListener { _, what, _ ->
                    if (what == MediaRecorder.MEDIA_RECORDER_INFO_MAX_DURATION_REACHED) {
                        Log.d(TAG, "max voice duration reached")
                    }
                }
                rec.prepare()
                rec.start()
                recorder = rec
                true
            }.onFailure {
                Log.w(TAG, "voice record start failed", it)
                runCatching { rec.release() }
            }.getOrDefault(false)
        }

        /** Stop and return the file when it has content; null on failure or cancel. */
        fun stop(): File? {
            val rec = recorder ?: return null
            recorder = null
            return runCatching {
                rec.stop()
                rec.release()
                if (output.isFile && output.length() >= MIN_OUTPUT_BYTES && peakAmplitude >= MIN_PEAK_AMPLITUDE) output else {
                    output.delete()
                    null
                }
            }.onFailure {
                Log.w(TAG, "voice record stop failed", it)
                runCatching { rec.release() }
                output.delete()
            }.getOrNull()
        }

        fun cancel() {
            recorder?.let { rec ->
                recorder = null
                runCatching { rec.reset() }
                runCatching { rec.release() }
            }
            output.delete()
            output.parentFile?.deleteRecursively()
            released.set(true)
        }
    }

    @Suppress("DEPRECATION")
    private fun newRecorder(context: Context): MediaRecorder? = runCatching {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            MediaRecorder(context)
        } else {
            MediaRecorder()
        }
    }.getOrNull()
}