package org.i2pchat.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class MessageRowKeysTest {
    @Test
    fun duplicateWireIdsStayDistinct() {
        val first = MessageUi(kind = "in", text = "hello", ts = "t1", messageId = "1")
        val second = MessageUi(kind = "out", text = "hi", ts = "t2", messageId = "1")
        val keys = messageRowKeys(listOf(first, second))
        assertEquals(2, keys.size)
        assertNotEquals(keys[0], keys[1])
    }

    @Test
    fun identicalRowsGetASuffix() {
        val row = MessageUi(kind = "out", text = "same", ts = "t", messageId = "1")
        val keys = messageRowKeys(listOf(row, row))
        assertNotEquals(keys[0], keys[1])
        assertEquals(keys[0] + "#2", keys[1])
    }
}
