package com.mucstream.provision

import androidx.compose.ui.graphics.Color
import kotlin.math.round

/**
 * A light hint of colour on a figure, as on the HDMI screen (HINTS and HINT_STEPS in
 * mucstream_display.py; change them together): mostly green, rarely yellow, orange when nearly
 * alarming, red when it needs attention. Levels are 0 (green) to 3 (red).
 *
 * The steps are where a figure turns yellow, orange and red. They are judgement calls, except
 * temperature: Raspberry Pi firmware starts throttling at 80 °C.
 */
internal object Hints {
    /** How much of each colour is mixed into the ink (red stronger, as a call). */
    private val MIX = listOf(
        Triple(127, 191, 142) to 0.45, Triple(232, 197, 71) to 0.50,
        Triple(236, 136, 64) to 0.55, Triple(214, 52, 64) to 0.70,
    )
    private val INK = Triple(236, 232, 225)

    /** The red, green and blue (0 to 255) of [level]'s ink. */
    fun rgb(level: Int): Triple<Int, Int, Int> {
        val (c, share) = MIX[level]
        fun mix(ink: Int, to: Int) = round(ink + (to - ink) * share).toInt()   // halves to even, as Python does
        return Triple(mix(INK.first, c.first), mix(INK.second, c.second), mix(INK.third, c.third))
    }

    fun colour(level: Int): Color = rgb(level).let { (r, g, b) -> Color(r, g, b) }

    private fun rising(x: Double, vararg steps: Int) = steps.count { x >= it }
    private fun falling(x: Double, vararg steps: Int) = steps.count { x < it }

    // As on the HDMI screen.
    fun temperature(celsius: Double) = rising(celsius, 65, 75, 80)
    fun power(undervoltage: Boolean) = if (undervoltage) 3 else 0
    fun signal(dBm: Int) = falling(dBm.toDouble(), -67, -75, -82)
    fun disconnects(n: Int) = rising(n.toDouble(), 1, 3, 10)
    /** [times]: what the link can carry over what the music needs; judged as the music's share of the link in percent. */
    fun headroom(times: Double) = rising(100 / times, 25, 50, 75)

    // Not on the HDMI screen.
    fun diskFree(gb: Double) = falling(gb, 4, 2, 1)
    /** Packets dropped in a second. A few are normal on Wi-Fi. */
    fun drops(perSecond: Int) = rising(perSecond.toDouble(), 5, 10, 20)
}
