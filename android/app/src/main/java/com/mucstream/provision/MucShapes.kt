package com.mucstream.provision

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.graphics.vector.PathParser
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.max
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

    /** The burst's height above MID at x: [shift] moves the wave through its fixed envelope, [pitch] below 1 widens its crests. */
    private fun sample(amp: FloatArray, phase: FloatArray, x: Float, shift: Float, pitch: Float = 1f): Float {
        val f = ((x - BURST_X0) / STEP).coerceIn(0f, (amp.size - 1).toFloat())
        val i = min(f.toInt(), amp.size - 2)
        val t = f - i
        val a = amp[i] + (amp[i + 1] - amp[i]) * t
        val p = phase[i] + (phase[i + 1] - phase[i]) * t
        return a * cos(p * pitch - shift)
    }

    // ---- The company mark: the same line, ending in small bits instead of a note. On the app's first
    // screen it moves: bits enter both bit runs from the left, one 10-bit frame at a time, and the sound
    // turns once a frame. A loop is 30 bits; at its start the mark is exactly the logo.

    private const val END_X0 = 62.5f
    private const val END_AMP = 0.75f
    const val COMPANY_END = END_X0 + 10 * BIT_W
    private val FRONT_STREAM = intArrayOf(0, 1, 0, 1, 1, 0, 0, 1, 0, 1, 0, 1, 1, 0, 0, 0, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1)
    private val END_STREAM = intArrayOf(0, 1, 1, 0, 0, 0, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 1, 0, 0, 1, 0, 1)
    /** The company burst, as AMP and PHASE above. */
    private val C_AMP = floatArrayOf(
        0.047f, 0.145f, 0.266f, 0.396f, 0.527f, 0.646f, 0.751f, 0.850f, 0.947f, 1.044f,
        1.145f, 1.248f, 1.331f, 1.409f, 1.479f, 1.542f, 1.600f, 1.655f, 1.710f, 1.768f,
        1.832f, 1.902f, 1.977f, 2.050f, 2.123f, 2.193f, 2.278f, 2.374f, 2.472f, 2.576f,
        2.689f, 2.815f, 2.952f, 3.109f, 3.324f, 3.540f, 3.758f, 3.977f, 4.196f, 4.414f,
        4.631f, 4.864f, 5.101f, 5.341f, 5.586f, 5.833f, 6.080f, 6.329f, 6.495f, 6.589f,
        6.663f, 6.711f, 6.732f, 6.725f, 6.701f, 6.424f, 6.107f, 5.778f, 5.437f, 5.090f,
        4.740f, 4.391f, 4.099f, 3.833f, 3.576f, 3.331f, 3.101f, 2.881f, 2.675f, 2.512f,
        2.364f, 2.221f, 2.080f, 1.943f, 1.809f, 1.680f, 1.563f, 1.470f, 1.382f, 1.300f,
        1.223f, 1.153f, 1.091f, 1.036f, 1.001f, 0.982f, 0.969f, 0.962f, 0.959f, 0.961f,
        0.967f, 0.973f, 1.016f, 1.069f, 1.128f, 1.192f, 1.261f, 1.335f, 1.409f, 1.525f,
        1.657f, 1.793f, 1.932f, 2.075f, 2.222f, 2.370f, 2.546f, 2.762f, 2.977f, 3.198f,
        3.425f, 3.660f, 3.902f, 4.161f, 4.433f, 4.707f, 4.981f, 5.251f, 5.513f, 5.757f,
        5.960f, 6.086f, 6.184f, 6.250f, 6.283f, 6.282f, 6.239f, 6.129f, 5.865f, 5.577f,
        5.284f, 4.997f, 4.720f, 4.458f, 4.215f, 3.993f, 3.791f, 3.609f, 3.446f, 3.297f,
        3.162f, 3.035f, 2.917f, 2.804f, 2.698f, 2.597f, 2.502f, 2.415f, 2.335f, 2.265f,
        2.203f, 2.149f, 2.102f, 2.061f, 2.022f, 1.983f, 1.946f, 1.910f, 1.874f, 1.841f,
        1.809f, 1.780f, 1.754f, 1.730f, 1.707f, 1.640f, 1.547f, 1.453f, 1.355f, 1.254f,
        1.153f, 1.056f, 0.967f, 0.888f, 0.822f, 0.770f, 0.727f, 0.690f, 0.654f, 0.615f,
        0.573f, 0.527f, 0.481f, 0.437f, 0.398f, 0.362f, 0.330f, 0.298f, 0.264f, 0.225f,
        0.182f, 0.137f, 0.094f, 0.056f, 0.031f, 0.020f, 0.020f, 0.018f, 0.015f, 0.013f
    )
    private val C_PHASE = floatArrayOf(
        -1.571f, -0.918f, -0.149f, 0.582f, 1.291f, 1.993f, 2.677f, 3.353f, 4.026f, 4.695f,
        5.356f, 6.012f, 6.658f, 7.286f, 7.905f, 8.518f, 9.126f, 9.732f, 10.336f, 10.937f,
        11.529f, 12.113f, 12.687f, 13.251f, 13.805f, 14.351f, 14.885f, 15.424f, 15.961f, 16.497f,
        17.029f, 17.555f, 18.071f, 18.571f, 19.070f, 19.568f, 20.060f, 20.546f, 21.027f, 21.503f,
        21.973f, 22.438f, 22.901f, 23.360f, 23.814f, 24.263f, 24.708f, 25.150f, 25.597f, 26.027f,
        26.448f, 26.863f, 27.276f, 27.687f, 28.108f, 28.536f, 28.943f, 29.343f, 29.740f, 30.134f,
        30.525f, 30.911f, 31.289f, 31.675f, 32.063f, 32.451f, 32.837f, 33.219f, 33.593f, 33.958f,
        34.329f, 34.699f, 35.068f, 35.433f, 35.796f, 36.153f, 36.501f, 36.854f, 37.211f, 37.571f,
        37.931f, 38.293f, 38.652f, 39.005f, 39.349f, 39.702f, 40.059f, 40.416f, 40.773f, 41.128f,
        41.480f, 41.818f, 42.149f, 42.497f, 42.851f, 43.207f, 43.563f, 43.916f, 44.261f, 44.592f,
        44.943f, 45.298f, 45.655f, 46.011f, 46.366f, 46.719f, 47.059f, 47.415f, 47.777f, 48.141f,
        48.507f, 48.873f, 49.238f, 49.602f, 49.969f, 50.337f, 50.705f, 51.074f, 51.445f, 51.819f,
        52.200f, 52.575f, 52.950f, 53.325f, 53.702f, 54.085f, 54.475f, 54.881f, 55.285f, 55.682f,
        56.078f, 56.476f, 56.877f, 57.281f, 57.689f, 58.102f, 58.518f, 58.937f, 59.359f, 59.782f,
        60.208f, 60.636f, 61.067f, 61.500f, 61.937f, 62.378f, 62.824f, 63.275f, 63.731f, 64.191f,
        64.656f, 65.124f, 65.595f, 66.068f, 66.544f, 67.023f, 67.505f, 67.992f, 68.484f, 68.982f,
        69.485f, 69.993f, 70.507f, 71.027f, 71.557f, 72.107f, 72.634f, 73.157f, 73.682f, 74.212f,
        74.750f, 75.300f, 75.864f, 76.441f, 77.029f, 77.623f, 78.216f, 78.805f, 79.390f, 79.972f,
        80.556f, 81.149f, 81.757f, 82.386f, 83.039f, 83.707f, 84.377f, 85.033f, 85.671f, 86.292f,
        86.897f, 87.505f, 88.134f, 88.835f, 89.758f, 90.947f, 91.919f, 92.451f, 92.677f, 92.677f
    )

    /** A run of [count] bits, each [w] wide, from [xa], [b] bits along [stream] (b grows: the bits move right). */
    private fun bits(xa: Float, amp: Float, stream: IntArray, b: Float, w: Float = BIT_W, count: Int = 10, to: (Float, Float) -> Unit) {
        fun level(i: Int) = if (stream[Math.floorMod(i, stream.size)] == 1) MID - amp else MID + amp
        var i = floor(-b).toInt()
        var y = level(i)
        to(xa, y)
        var next = xa + (i + 1 + b) * w
        val xb = xa + count * w
        while (next < xb - 1e-4f) {
            to(next, y); i++; y = level(i); to(next, y)
            next += w
        }
        to(xb, y)
    }

    /** The company line at [b] bits into the loop (0 until 30), the burst turned by [shift]. */
    fun companyLine(b: Float, shift: Float, map: (Float, Float) -> Offset): Path = Path().apply {
        fun to(x: Float, y: Float) { val o = map(x, y); lineTo(o.x, o.y) }
        val start = map(BIT_X0, MID)
        moveTo(start.x, start.y)
        bits(BIT_X0, BIT_AMP, FRONT_STREAM, b) { x, y -> to(x, y) }
        to(BURST_X0, MID)
        var x = BURST_X0
        while (x < END_X0) {
            x = min(x + 0.1f, END_X0)
            to(x, MID - sample(C_AMP, C_PHASE, x, shift))
        }
        to(END_X0, MID)
        bits(END_X0, END_AMP, END_STREAM, b) { x, y -> to(x, y) }
    }

    /** The logo's line, with [map] taking logo coordinates to the canvas. Starts at MID, steps through the bits, then the burst. */
    fun line(map: (Float, Float) -> Offset): Path = Path().apply {
        fun to(x: Float, y: Float) { val o = map(x, y); lineTo(o.x, o.y) }
        val start = map(BIT_X0, MID)
        moveTo(start.x, start.y)
        BITS.forEachIndexed { k, bit ->
            val y = if (bit == 1) MID - BIT_AMP else MID + BIT_AMP
            to(BIT_X0 + k * BIT_W, y); to(BIT_X0 + (k + 1) * BIT_W, y)
        }
        to(BURST_X0, MID)
        var x = BURST_X0
        while (x < LINE_END) {
            x = min(x + 0.1f, LINE_END)
            to(x, MID - sample(AMP, PHASE, x, 0f))
        }
    }

    // ---- The mark in motion, for small sizes: bits stream right into the burst, whose ripple runs on at about their
    // speed. The logo's own bits and crests are finer than a stroke there, so these are fewer and larger.

    private const val FLOW_BITS = 4
    private const val FLOW_BIT_W = (BURST_X0 - BIT_X0) / FLOW_BITS
    private const val FLOW_BIT_AMP = 3.4f
    private const val FLOW_RATE = 4f      // bits a second
    private const val FLOW_PITCH = 0.5f   // the crests, twice as wide
    private const val FLOW_HZ = 2f        // the ripple
    private const val FLOW_JOIN = 3f      // how far into the burst a bit's level reaches
    private const val FLOW_SWING = 0.06f  // seconds from one bit's level to the next, there
    /** A loop: the whole stream of bits, and a whole number of the ripple's turns. */
    const val FLOW_SECONDS = 30 / FLOW_RATE

    /** The moving line at [t] seconds into the loop. */
    fun flowingLine(t: Float, map: (Float, Float) -> Offset): Path = Path().apply {
        fun to(x: Float, y: Float) { val o = map(x, y); if (isEmpty) moveTo(o.x, o.y) else lineTo(o.x, o.y) }
        fun level(i: Int) = if (FRONT_STREAM[Math.floorMod(i, FRONT_STREAM.size)] == 1) -FLOW_BIT_AMP else FLOW_BIT_AMP
        val b = t * FLOW_RATE
        bits(BIT_X0, FLOW_BIT_AMP, FRONT_STREAM, b, FLOW_BIT_W, FLOW_BITS) { x, y -> to(x, y) }
        // The burst starts at the level of the bit going in.
        val last = ceil(FLOW_BITS - b).toInt() - 1
        val u = min(1f, (last + 1 - (FLOW_BITS - b)) / FLOW_RATE / FLOW_SWING)
        val start = level(last + 1) + (level(last) - level(last + 1)) * u * u * (3 - 2 * u)
        val shift = (2 * Math.PI * FLOW_HZ * t).toFloat()
        var x = BURST_X0
        while (x < LINE_END) {
            val join = max(0f, 1 - (x - BURST_X0) / FLOW_JOIN)
            to(x, MID + start * join * join - sample(AMP, PHASE, x, shift, FLOW_PITCH))
            x += 0.1f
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
