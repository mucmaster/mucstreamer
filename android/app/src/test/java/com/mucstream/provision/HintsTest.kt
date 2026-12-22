package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Test

class HintsTest {
    /** The same inks as hint() in mucstream_display.py. */
    @Test fun coloursMatchTheHdmiScreen() {
        assertEquals(listOf(Triple(187, 214, 188), Triple(234, 214, 148), Triple(236, 179, 136), Triple(221, 106, 112)),
            (0..3).map(Hints::rgb))
    }

    @Test fun figuresTurnAtTheirSteps() {
        assertEquals(listOf(0, 1, 2, 3), listOf(64.9, 65.0, 75.0, 80.0).map(Hints::temperature))
        assertEquals(listOf(0, 1, 2, 3), listOf(-67, -68, -76, -83).map(Hints::signal))
        assertEquals(listOf(0, 1, 2, 3), listOf(0, 1, 3, 10).map(Hints::disconnects))
        assertEquals(listOf(0, 1, 2, 3), listOf(4.1, 4.0, 2.0, 1.0).map(Hints::headroom))
        assertEquals(listOf(0, 1, 2, 3), listOf(4.0, 3.9, 1.9, 0.9).map(Hints::diskFree))
        assertEquals(listOf(0, 1, 2, 3), listOf(4, 5, 10, 20).map(Hints::drops))
        assertEquals(listOf(0, 3), listOf(false, true).map(Hints::power))
    }
}
