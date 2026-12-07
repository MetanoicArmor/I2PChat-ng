package org.i2pchat.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

class MessageMenuTest {
    @Test
    fun replyIsFirstAndDeliveryCopiesAreAbsent() {
        val actions = messageMenuActions(
            MessageMenuContext(
                hasText = true,
                canReply = true,
                canRetry = true,
                canDelete = true,
            ),
        )
        assertEquals(MessageMenuAction.Reply, actions.first())
        assertEquals(
            listOf(
                MessageMenuAction.Reply,
                MessageMenuAction.CopyText,
                MessageMenuAction.Retry,
                MessageMenuAction.Delete,
            ),
            actions,
        )
    }

    @Test
    fun fileMessageDropsPathFolderAndTextCopies() {
        val actions = messageMenuActions(
            MessageMenuContext(
                hasPath = true,
                hasFolder = true,
                hasText = true,
                hasFile = true,
                canReply = true,
                canSaveFile = true,
                canDelete = true,
            ),
        )
        assertEquals(MessageMenuAction.Reply, actions.first())
        assertFalse(actions.contains(MessageMenuAction.CopyText))
        assertEquals(
            listOf(
                MessageMenuAction.Reply,
                MessageMenuAction.Open,
                MessageMenuAction.SaveFile,
                MessageMenuAction.OpenFolder,
                MessageMenuAction.Delete,
            ),
            actions,
        )
    }
}
