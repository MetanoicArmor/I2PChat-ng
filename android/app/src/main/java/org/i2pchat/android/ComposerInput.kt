package org.i2pchat.android

/**
 * Some IMEs (Gboard) recommit the composing word when Enter inserts a newline.
 * The composing span is a dictionary token, so it starts with a letter; a token
 * that starts with a digit is not composing and is left alone. The echo arrives
 * as one edit: the previous text plus `"\n"` plus that last word.
 */
fun stripImeEnterWordEcho(before: String, after: String): String {
    if (after.length <= before.length || !after.startsWith(before)) return after
    val inserted = after.substring(before.length)
    if (!inserted.startsWith("\n") || inserted.count { it == '\n' } != 1) return after
    val echoed = inserted.substring(1)
    if (echoed.isEmpty()) return after
    val lastToken = before.takeLastWhile { !it.isWhitespace() }
    // Gboard's composing span is the trailing letter-leading token. A stuck
    // prefix like "!" stays on the first line; only "test123" is repeated.
    val word = imeComposingWord(lastToken)
    if (word.isNotEmpty() && echoed == word) return before + "\n"
    return after
}

/** Trailing run of letters and digits that itself starts with a letter. */
internal fun imeComposingWord(token: String): String {
    var i = token.length
    while (i > 0 && token[i - 1].isLetterOrDigit()) i--
    val suffix = token.substring(i)
    if (suffix.isEmpty() || !suffix.first().isLetter()) return ""
    return suffix
}
