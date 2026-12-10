package org.i2pchat.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SwipeReplyGestureTest {
    private val slop = 8f

    @Test
    fun verticalScrollYields() {
        assertTrue(swipeYieldToVerticalScroll(2f, 40f, slop))
        assertFalse(swipeShouldDrag(2f, 40f, slop))
    }

    @Test
    fun shallowLeftSwipeDrags() {
        assertFalse(swipeYieldToVerticalScroll(-60f, 10f, slop))
        assertTrue(swipeShouldDrag(-60f, 10f, slop))
    }

    @Test
    fun steepLeftDiagonalDoesNotDrag() {
        assertTrue(swipeYieldToVerticalScroll(-30f, 40f, slop))
        assertFalse(swipeShouldDrag(-30f, 40f, slop))
    }

    @Test
    fun rightwardDoesNotDrag() {
        assertFalse(swipeShouldDrag(60f, 5f, slop))
    }
}