package org.i2pchat.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

object NotificationHelper {
    const val ROUTER_CHANNEL = "i2pchat_router"
    const val CHAT_CHANNEL = "i2pchat_session"
    const val MESSAGE_CHANNEL = "i2pchat_messages"
    const val TRUST_CHANNEL = "i2pchat_trust"
    const val CALL_CHANNEL = "i2pchat_call"
    const val ROUTER_ID = 41
    const val CHAT_ID = 42
    const val CALL_ID = 43

    fun init(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(
                ROUTER_CHANNEL,
                context.getString(R.string.router_channel),
                NotificationManager.IMPORTANCE_LOW,
            ),
        )
        manager.createNotificationChannel(
            NotificationChannel(
                CHAT_CHANNEL,
                context.getString(R.string.chat_channel),
                NotificationManager.IMPORTANCE_LOW,
            ),
        )
        manager.createNotificationChannel(
            NotificationChannel(
                CALL_CHANNEL,
                context.getString(R.string.call_channel),
                NotificationManager.IMPORTANCE_LOW,
            ),
        )
        manager.createNotificationChannel(
            NotificationChannel(
                MESSAGE_CHANNEL,
                context.getString(R.string.messages_channel),
                NotificationManager.IMPORTANCE_HIGH,
            ),
        )
        manager.createNotificationChannel(
            NotificationChannel(
                TRUST_CHANNEL,
                context.getString(R.string.trust_channel),
                NotificationManager.IMPORTANCE_HIGH,
            ).apply {
                enableVibration(true)
            },
        )
    }

    fun routerNotification(context: Context, text: String): Notification {
        val open = PendingIntent.getActivity(
            context,
            0,
            openApp(context),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(context, ROUTER_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_notify)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(open)
            .build()
    }

    fun chatNotification(context: Context, text: String): Notification {
        val open = PendingIntent.getActivity(
            context,
            1,
            openApp(context),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(context, CHAT_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_notify)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(open)
            .build()
    }

    fun callNotification(context: Context, text: String): Notification {
        val open = PendingIntent.getActivity(
            context,
            2,
            openApp(context),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(context, CALL_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_notify)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(text)
            .setOngoing(true)
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setContentIntent(open)
            .build()
    }

    fun notifyTrustPrompt(context: Context, peer: String, kind: String = "firstSighting") {
        if (peer.isBlank()) return
        val title = context.getString(
            if (kind == "keyChanged") R.string.notify_trust_changed_title
            else R.string.notify_trust_title,
        )
        val body = context.getString(R.string.notify_trust, peer.take(18))
        val open = PendingIntent.getActivity(
            context,
            trustNotificationId(peer),
            openApp(context, peer),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(context, TRUST_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_notify)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open)
            .build()
        try {
            NotificationManagerCompat.from(context).notify(trustNotificationId(peer), notification)
        } catch (_: SecurityException) {
        }
    }

    /** Remove the trust prompt once the user accepts or rejects it. */
    fun cancelTrust(context: Context, peer: String) {
        if (peer.isBlank()) return
        try {
            NotificationManagerCompat.from(context).cancel(trustNotificationId(peer))
        } catch (_: SecurityException) {
        }
    }

    fun notifyMessage(context: Context, peer: String, preview: String) {
        val open = PendingIntent.getActivity(
            context,
            peer.hashCode(),
            openApp(context, peer),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(context, MESSAGE_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_notify)
            .setContentTitle(peer.take(18))
            .setContentText(preview)
            .setAutoCancel(true)
            .setContentIntent(open)
            .build()
        try {
            NotificationManagerCompat.from(context).notify(messageNotificationId(peer), notification)
        } catch (_: SecurityException) {
        }
    }

    /** Remove this conversation's message notification from the status bar. */
    fun cancelMessage(context: Context, conversationId: String) {
        if (conversationId.isBlank()) return
        try {
            NotificationManagerCompat.from(context).cancel(messageNotificationId(conversationId))
        } catch (_: SecurityException) {
        }
    }

    /** Reuse the running activity. A plain launch builds a second screen and drops the session. */
    private fun openApp(context: Context, peer: String? = null): Intent {
        return Intent(context, MainActivity::class.java).apply {
            if (!peer.isNullOrBlank()) putExtra("openPeer", peer)
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
    }
}
