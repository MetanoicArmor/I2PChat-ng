package org.i2pchat.android

import org.junit.Assert.assertEquals
import org.junit.Test

class ComposerInputTest {
    @Test
    fun enterEchoesALetterLeadingWord() {
        assertEquals("тест123\n", stripImeEnterWordEcho("тест123", "тест123\nтест123"))
        assertEquals(
            "тест1 тест2 тест3\n",
            stripImeEnterWordEcho("тест1 тест2 тест3", "тест1 тест2 тест3\nтест3"),
        )
        assertEquals(
            "123 тест123\n",
            stripImeEnterWordEcho("123 тест123", "123 тест123\nтест123"),
        )
        assertEquals("test123\n", stripImeEnterWordEcho("test123", "test123\ntest123"))
        assertEquals("!123 test\n", stripImeEnterWordEcho("!123 test", "!123 test\ntest"))
        assertEquals("!test123\n", stripImeEnterWordEcho("!test123", "!test123\ntest123"))
    }

    @Test
    fun enterKeepsADigitLeadingWord() {
        assertEquals("123тест\n", stripImeEnterWordEcho("123тест", "123тест\n"))
        assertEquals(
            "1тест 2тест 3тест\n",
            stripImeEnterWordEcho("1тест 2тест 3тест", "1тест 2тест 3тест\n"),
        )
        assertEquals("123 123тест\n", stripImeEnterWordEcho("123 123тест", "123 123тест\n"))
    }

    @Test
    fun ordinaryTypingIsUnchanged() {
        assertEquals("тест", stripImeEnterWordEcho("тес", "тест"))
        assertEquals("тест123\nт", stripImeEnterWordEcho("тест123\n", "тест123\nт"))
        assertEquals("ab\ncd", stripImeEnterWordEcho("ab cd", "ab\ncd"))
    }
}
