package org.i2pchat.android

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.tan

/** Reply-on-swipe activates only when movement is within this angle of horizontal. */
const val SWIPE_REPLY_MAX_ANGLE_DEG = 20f

val SWIPE_REPLY_MAX_TAN: Float = tan(SWIPE_REPLY_MAX_ANGLE_DEG * PI.toFloat() / 180f)

/** Prefer list scroll over reply swipe when vertical movement dominates. */
fun swipeYieldToVerticalScroll(
    totalX: Float,
    totalY: Float,
    slop: Float,
    maxTan: Float = SWIPE_REPLY_MAX_TAN,
): Boolean {
    val ax = abs(totalX)
    val ay = abs(totalY)
    if (ay <= slop) return false
    return ax <= slop || ay > ax * maxTan
}

/** True when the finger has moved left far enough and stayed within [maxTan] of horizontal. */
fun swipeShouldDrag(
    totalX: Float,
    totalY: Float,
    slop: Float,
    maxTan: Float = SWIPE_REPLY_MAX_TAN,
): Boolean {
    if (totalX >= 0f) return false
    val ax = abs(totalX)
    val ay = abs(totalY)
    if (ax <= slop) return false
    return ay <= ax * maxTan
}