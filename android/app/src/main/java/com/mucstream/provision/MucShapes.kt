package com.mucstream.provision

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.graphics.vector.PathParser
import kotlin.math.cos
import kotlin.math.min

/*
 * The MUCstreamer marks: red MUC over the brass line (bits, a burst of sound, fading to flat) and a red note.
 * The shapes are MUC brand assets (see NOTICE.md), not covered by the code's MIT License.
 * Coordinates are in the logo's own 94 x 41 box; y grows downwards.
 */

internal object MucShapes {
    const val MID = 29.41f
    const val LINE = 0.387f
    private const val BIT_X0 = 8.58f
    private const val BIT_W = 1.402f
    private const val BIT_AMP = 2.127f
    /** 1 = up. */
    private val BITS = intArrayOf(0, 1, 0, 1, 1, 0, 0, 1, 0, 1)
    const val BURST_X0 = 22.6f
    const val LINE_END = 73.5f
    private const val STEP = 0.2f
    /** Largest swing of the burst from MID at any phase. */
    const val BURST_PEAK = 6.8f

    /** The burst as amplitude and phase, sampled every STEP from BURST_X0: y = MID - AMP cos(PHASE). */
    private val AMP = floatArrayOf(
        0.048f, 0.147f, 0.266f, 0.395f, 0.525f, 0.645f, 0.751f, 0.85f, 0.948f, 1.047f,
        1.147f, 1.249f, 1.331f, 1.407f, 1.478f, 1.541f, 1.6f, 1.655f, 1.711f, 1.771f,
        1.834f, 1.903f, 1.976f, 2.05f, 2.122f, 2.192f, 2.277f, 2.374f, 2.473f, 2.577f,
        2.691f, 2.817f, 2.953f, 3.11f, 3.324f, 3.539f, 3.757f, 3.976f, 4.195f, 4.414f,
        4.631f, 4.865f, 5.103f, 5.344f, 5.589f, 5.836f, 6.081f, 6.329f, 6.495f, 6.588f,
        6.662f, 6.711f, 6.731f, 6.724f, 6.701f, 6.425f, 6.109f, 5.78f, 5.44f, 5.092f,
        4.742f, 4.392f, 4.099f, 3.832f, 3.574f, 3.33f, 3.099f, 2.879f, 2.672f, 2.511f,
        2.363f, 2.221f, 2.082f, 1.945f, 1.812f, 1.682f, 1.566f, 1.472f, 1.383f, 1.3f,
        1.222f, 1.151f, 1.088f, 1.033f, 0.998f, 0.979f, 0.967f, 0.96f, 0.959f, 0.962f,
        0.969f, 0.975f, 1.019f, 1.073f, 1.132f, 1.194f, 1.263f, 1.336f, 1.408f, 1.523f,
        1.655f, 1.79f, 1.929f, 2.072f, 2.219f, 2.369f, 2.546f, 2.763f, 2.98f, 3.202f,
        3.43f, 3.665f, 3.906f, 4.164f, 4.434f, 4.707f, 4.979f, 5.248f, 5.509f, 5.754f,
        5.954f, 6.082f, 6.181f, 6.249f, 6.285f, 6.286f, 6.246f, 6.136f, 5.873f, 5.582f,
        5.287f, 4.997f, 4.717f, 4.453f, 4.208f, 3.985f, 3.784f, 3.603f, 3.443f, 3.298f,
        3.167f, 3.044f, 2.928f, 2.816f, 2.707f, 2.603f, 2.503f, 2.409f, 2.323f, 2.249f,
        2.187f, 2.136f, 2.095f, 2.063f, 2.034f, 2.006f, 1.974f, 1.938f, 1.893f, 1.845f,
        1.755f, 1.627f, 1.505f, 1.389f, 1.281f, 1.183f, 1.094f, 1.014f, 0.942f, 0.874f,
        0.813f, 0.755f, 0.7f, 0.65f, 0.604f, 0.563f, 0.526f, 0.492f, 0.461f, 0.431f,
        0.402f, 0.373f, 0.345f, 0.32f, 0.296f, 0.276f, 0.26f, 0.246f, 0.233f, 0.219f,
        0.204f, 0.189f, 0.172f, 0.158f, 0.147f, 0.139f, 0.133f, 0.128f, 0.121f, 0.114f,
        0.104f, 0.093f, 0.083f, 0.077f, 0.076f, 0.074f, 0.073f, 0.069f, 0.063f, 0.055f,
        0.048f, 0.043f, 0.041f, 0.042f, 0.043f, 0.042f, 0.039f, 0.035f, 0.029f, 0.024f,
        0.021f, 0.023f, 0.024f, 0.025f, 0.025f, 0.023f, 0.019f, 0.014f, 0.011f, 0.011f,
        0.013f, 0.015f, 0.016f, 0.016f, 0.013f, 0.009f, 0.006f, 0.004f, 0.006f, 0.009f,
        0.01f, 0.011f, 0.009f, 0.007f, 0.004f, 0.001f, 0.002f, 0.004f, 0.005f, 0.005f,
        0.004f, 0.004f, 0.004f, 0.004f, 0.004f,
    )
    private val PHASE = floatArrayOf(
        -1.571f, -0.926f, -0.156f, 0.578f, 1.29f, 1.994f, 2.678f, 3.355f, 4.027f, 4.695f,
        5.355f, 6.01f, 6.657f, 7.286f, 7.905f, 8.518f, 9.127f, 9.733f, 10.337f, 10.937f,
        11.529f, 12.112f, 12.686f, 13.251f, 13.805f, 14.351f, 14.886f, 15.424f, 15.962f, 16.498f,
        17.029f, 17.554f, 18.071f, 18.569f, 19.07f, 19.567f, 20.06f, 20.546f, 21.027f, 21.503f,
        21.974f, 22.439f, 22.902f, 23.36f, 23.814f, 24.263f, 24.708f, 25.15f, 25.597f, 26.027f,
        26.448f, 26.863f, 27.276f, 27.688f, 28.108f, 28.537f, 28.943f, 29.343f, 29.74f, 30.133f,
        30.524f, 30.911f, 31.288f, 31.675f, 32.063f, 32.451f, 32.837f, 33.219f, 33.594f, 33.958f,
        34.33f, 34.701f, 35.069f, 35.434f, 35.796f, 36.153f, 36.5f, 36.853f, 37.209f, 37.569f,
        37.93f, 38.291f, 38.65f, 39.005f, 39.349f, 39.703f, 40.061f, 40.419f, 40.776f, 41.132f,
        41.482f, 41.819f, 42.15f, 42.497f, 42.85f, 43.205f, 43.56f, 43.913f, 44.259f, 44.59f,
        44.942f, 45.298f, 45.655f, 46.012f, 46.368f, 46.72f, 47.061f, 47.417f, 47.778f, 48.142f,
        48.507f, 48.873f, 49.238f, 49.601f, 49.968f, 50.336f, 50.704f, 51.074f, 51.445f, 51.819f,
        52.2f, 52.576f, 52.951f, 53.326f, 53.703f, 54.086f, 54.476f, 54.881f, 55.284f, 55.681f,
        56.077f, 56.474f, 56.875f, 57.28f, 57.688f, 58.102f, 58.518f, 58.939f, 59.361f, 59.786f,
        60.211f, 60.639f, 61.068f, 61.499f, 61.935f, 62.374f, 62.819f, 63.27f, 63.727f, 64.19f,
        64.658f, 65.13f, 65.604f, 66.078f, 66.553f, 67.029f, 67.506f, 67.986f, 68.471f, 68.967f,
        69.493f, 70.001f, 70.51f, 71.022f, 71.541f, 72.067f, 72.599f, 73.136f, 73.678f, 74.223f,
        74.773f, 75.327f, 75.888f, 76.453f, 77.028f, 77.608f, 78.194f, 78.783f, 79.375f, 79.968f,
        80.566f, 81.171f, 81.784f, 82.409f, 83.045f, 83.69f, 84.342f, 84.993f, 85.638f, 86.285f,
        86.936f, 87.592f, 88.267f, 88.963f, 89.682f, 90.403f, 91.119f, 91.824f, 92.516f, 93.208f,
        93.913f, 94.648f, 95.407f, 96.185f, 96.964f, 97.709f, 98.406f, 99.088f, 99.769f, 100.468f,
        101.223f, 102.028f, 102.84f, 103.608f, 104.317f, 104.998f, 105.635f, 106.283f, 106.978f, 107.813f,
        108.67f, 109.565f, 110.276f, 110.939f, 111.562f, 112.131f, 112.777f, 113.508f, 114.384f, 115.464f,
        116.324f, 116.983f, 117.549f, 118.06f, 118.559f, 119.182f, 119.961f, 121.186f, 122.431f, 123.139f,
        123.559f, 124.088f, 124.423f, 124.897f, 125.303f, 124.928f, 123.512f, 123.519f, 123.713f, 123.908f,
        124.093f, 124.093f, 124.093f, 124.093f, 124.093f,
    )

    fun bitX(k: Int) = BIT_X0 + k * BIT_W

    /** The burst's height above MID at x; [shift] moves the wave through its fixed envelope. */
    fun burst(x: Float, shift: Float): Float {
        val f = ((x - BURST_X0) / STEP).coerceIn(0f, (AMP.size - 1).toFloat())
        val i = min(f.toInt(), AMP.size - 2)
        val t = f - i
        val a = AMP[i] + (AMP[i + 1] - AMP[i]) * t
        val p = PHASE[i] + (PHASE[i + 1] - PHASE[i]) * t
        return a * cos(p - shift)
    }

    /**
     * The line from bit [firstBit] to [xEnd], with [map] taking logo coordinates to the canvas.
     * Starts at MID, steps through the bits, then the burst.
     */
    fun line(firstBit: Int, xEnd: Float, shift: Float, map: (Float, Float) -> Offset): Path = Path().apply {
        fun to(x: Float, y: Float) { val o = map(x, y); lineTo(o.x, o.y) }
        val start = map(bitX(firstBit), MID)
        moveTo(start.x, start.y)
        for (k in firstBit until BITS.size) {
            val y = if (BITS[k] == 1) MID - BIT_AMP else MID + BIT_AMP
            to(bitX(k), y); to(bitX(k + 1), y)
        }
        to(BURST_X0, MID)
        var x = BURST_X0
        while (x < xEnd) {
            x = min(x + 0.1f, xEnd)
            to(x, MID - burst(x, shift))
        }
    }

    private fun parse(d: String, evenOdd: Boolean = false) =
        PathParser().parsePathString(d).toPath().apply { if (evenOdd) fillType = PathFillType.EvenOdd }

    /** MUC in Archivo Black, as outlines; placed by [lettersAt]. */
    val letters by lazy {
        parse(
        "M41.43 54.43V49.79Q41.43 48.93 41.5 48.03Q41.56 47.12 41.64 46.5Q41.71 45.89 41.73 45.72H41.65L39.28 " +
        "54.43H36.05L33.65 45.74H33.58Q33.6 45.91 33.68 46.51Q33.77 47.12 33.84 48.03Q33.92 48.93 33.92 " +
        "49.79V54.43H30.12V41.57H35.95L37.9 48.99H37.97L39.9 41.57H45.52V54.43Z M55.56 54.65Q52.5 54.65 50.82 " +
        "53.27Q49.15 51.89 49.15 49.25V41.57H53.28V49.2Q53.28 50.28 53.86 50.93Q54.44 51.57 55.54 51.57Q56.64 51.57 " +
        "57.23 50.92Q57.82 50.26 57.82 49.2V41.57H61.95V49.25Q61.95 51.89 60.29 53.27Q58.63 54.65 55.56 54.65Z M78.16 " +
        "46.86H74.21Q74.21 45.74 73.63 45.08Q73.04 44.43 71.95 44.43Q70.7 44.43 70.11 45.21Q69.52 46 69.52 " +
        "47.4V48.6Q69.52 49.98 70.11 50.78Q70.7 51.57 71.92 51.57Q73.11 51.57 73.73 50.95Q74.35 50.34 74.35 " +
        "49.21H78.16Q78.16 51.85 76.54 53.25Q74.93 54.65 71.97 54.65Q68.68 54.65 66.99 52.97Q65.3 51.29 65.3 48Q65.3 " +
        "44.71 66.99 43.03Q68.68 41.35 71.97 41.35Q74.83 41.35 76.5 42.78Q78.16 44.21 78.16 46.86Z",
        )
    }

    /** Where [letters] go in the logo box: their own coordinates scaled 0.6112, then moved. */
    fun DrawScope.lettersAt(block: DrawScope.() -> Unit) = withTransform({
        translate(25.16f - 30.12f * 0.6112f, 5.5f - 41.35f * 0.6112f)
        scale(0.6112f, 0.6112f, pivot = Offset.Zero)
    }, block)

    private val generic by lazy {
        parse(
        "M71.8 15.47 L71.21 15.47 L71.21 24.27 L71.2 24.28 L71.08 24.2 L70.77 24.06 L70.32 23.95 L70.14 23.93 L69.68 " +
        "23.93 L69.26 23.99 L68.92 24.08 L68.58 24.21 L68.26 24.37 L67.98 24.55 L67.74 24.74 L67.5 24.98 L67.26 25.3 " +
        "L67.14 25.52 L65.81 25.52 L65.81 26.11 L66.97 26.11 L67.01 26.51 L67.06 26.68 L67.16 26.89 L67.24 27.01 L67.41 " +
        "27.2 L67.66 27.39 L67.98 27.55 L68.27 27.64 L68.55 27.69 L68.81 27.71 L69.15 27.7 L69.6 27.63 L70.04 27.5 " +
        "L70.5 27.29 L70.67 27.19 L71.06 26.9 L71.37 26.58 L71.55 26.33 L71.67 26.11 L73 26.11 L73 25.52 L71.84 25.52 " +
        "L71.82 25.23 L71.75 24.97 L71.8 24.96Z",
        evenOdd = true)
    }
    private val sharp by lazy {
        parse(
        "M67.82 15.47 L67.23 15.47 L67.23 24.27 L67.22 24.28 L67.1 24.2 L66.79 24.06 L66.34 23.95 L66.16 23.93 L65.7 " +
        "23.93 L65.28 23.99 L64.94 24.08 L64.6 24.21 L64.28 24.37 L64 24.55 L63.76 24.74 L63.52 24.98 L63.28 25.3 " +
        "L63.16 25.52 L61.83 25.52 L61.83 26.11 L62.99 26.11 L63.03 26.51 L63.08 26.68 L63.18 26.89 L63.26 27.01 L63.43 " +
        "27.2 L63.68 27.39 L64 27.55 L64.29 27.64 L64.57 27.69 L64.83 27.71 L65.17 27.7 L65.62 27.63 L66.06 27.5 L66.52 " +
        "27.29 L66.69 27.19 L67.08 26.9 L67.39 26.58 L67.57 26.33 L67.69 26.11 L69.02 26.11 L69.02 25.52 L67.86 25.52 " +
        "L67.84 25.23 L67.77 24.97 L67.82 24.96Z",
        evenOdd = true)
    }
    /** The sharp sign: overlapping bars, so filled non-zero. */
    private val sharpSign by lazy {
        parse(
        "M70.75 20.27 L71.25 20.27 L71.25 26.77 L70.75 26.77Z M72.4 19.77 L72.9 19.77 L72.9 26.27 L72.4 26.27Z M70 " +
        "22.55 L73.15 21.79 L73.15 22.59 L70 23.34Z M70 24.74 L73.15 23.99 L73.15 24.8 L70 25.55Z")
    }
    private val flat by lazy {
        parse(
        "M70.53 19.62 L70.53 27.21 L71.17 27.21 L71.18 27.41 L71.82 27.22 L72.37 27 L72.84 26.75 L73.26 26.44 L73.49 " +
        "26.2 L73.64 25.98 L73.74 25.7 L73.78 25.53 L73.8 25.39 L73.8 25.11 L73.77 24.94 L73.66 24.68 L73.58 24.57 " +
        "L73.45 24.44 L73.3 24.34 L73.17 24.28 L73 24.23 L72.77 24.2 L72.41 24.23 L72.16 24.3 L71.91 24.41 L71.68 24.55 " +
        "L71.51 24.68 L71.25 24.93 L71.18 25.02 L71.17 25.01 L71.17 19.62Z M72.25 25.23 L72.31 25.3 L72.33 25.36 L72.33 " +
        "25.47 L72.29 25.61 L72.16 25.81 L71.96 26.01 L71.74 26.18 L71.18 26.52 L71.17 25.72 L71.3 25.6 L71.64 25.36 " +
        "L71.92 25.23 L72.04 25.2 L72.17 25.2Z M67.82 15.47 L67.23 15.47 L67.23 24.27 L67.22 24.28 L67.1 24.2 L66.79 " +
        "24.06 L66.34 23.95 L66.16 23.93 L65.7 23.93 L65.28 23.99 L64.94 24.08 L64.6 24.21 L64.28 24.37 L64 24.55 " +
        "L63.76 24.74 L63.52 24.98 L63.28 25.3 L63.16 25.52 L61.83 25.52 L61.83 26.11 L62.99 26.11 L63.03 26.51 L63.08 " +
        "26.68 L63.18 26.89 L63.26 27.01 L63.43 27.2 L63.68 27.39 L64 27.55 L64.29 27.64 L64.57 27.69 L64.83 27.71 " +
        "L65.17 27.7 L65.62 27.63 L66.06 27.5 L66.52 27.29 L66.69 27.19 L67.08 26.9 L67.39 26.58 L67.57 26.33 L67.69 " +
        "26.11 L69.02 26.11 L69.02 25.52 L67.86 25.52 L67.84 25.23 L67.77 24.97 L67.82 24.96Z",
        evenOdd = true)
    }

    fun note(kind: MarkKind): List<Path> = when (kind) {
        MarkKind.Generic -> listOf(generic)
        MarkKind.Sharp -> listOf(sharp, sharpSign)
        MarkKind.Flat -> listOf(flat)
    }
}
