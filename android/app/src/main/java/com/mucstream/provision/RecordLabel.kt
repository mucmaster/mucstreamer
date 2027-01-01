package com.mucstream.provision

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import androidx.compose.foundation.background
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.random.Random

/*
 * The record that stands in for a cover on Now playing: the HDMI screen's 45 (mucstream_display.py:
 * record_disc, record_art, label_wave), drawn the same way. Its label is printed with the streamer's live
 * figures (GET /player/label, already laid out in lines and coloured), and the logo's line moves on it.
 * The web page's is www/record.js. tests/test_web_player.py checks that the numbers in all three agree.
 */

internal object Rec {
    /** The label's radius, of the record's; label units: its radius is 100. */
    const val LABEL = 0.6
    const val WORDMARK_Y = -74.0
    const val WAVE_Y = -47.0
    const val WAVE_W = 124.0
    val VINYL = rgb(14, 14, 15)
    const val MID = 470.5
    val BITS = intArrayOf(10, 286)
    const val BIT_W = 27.6
    const val BIT_AMP = 41.0
    const val STROKE = 8.0
    const val END = 1268
    const val JOIN = 30.0
    const val SWING = 0.06
    const val BIT_RATE = 2.0
    const val CARRIER_HZ = 1.2
    val ENV = intArrayOf(6, 25, 32, 38, 47, 61, 71, 90, 122, 128, 129, 129, 78, 77, 45, 30, 25, 19, 26, 48, 51, 91, 100,
        121, 121, 113, 96, 65, 56, 48, 40, 35, 25, 20, 14, 10, 6, 5, 3, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1)
    val HALVES = intArrayOf(306, 326, 345, 366, 388, 412, 436, 463, 490, 520, 552, 586, 622, 658, 693, 726, 757, 786, 816,
        844, 871, 896, 920)

    /** The label's colours. */
    class Look(val paper: Int, val ring: Int, val ink: Int, val faint: Int, val mark: Int)
    val PLAYING = Look(paper = rgb(122, 72, 52), ring = rgb(110, 64, 46), ink = rgb(238, 228, 212), faint = rgb(214, 190, 168),
        mark = rgb(238, 228, 212))
    /** Nothing to play: purple, MUCstreamer in the logo's red, the rest gold. */
    val IDLE = Look(paper = rgb(50, 16, 80), ring = rgb(64, 28, 98), ink = rgb(214, 174, 96), faint = rgb(178, 144, 84),
        mark = rgb(192, 24, 42))

    fun rgb(r: Int, g: Int, b: Int) = (0xFF shl 24) or (r shl 16) or (g shl 8) or b

    /** 8 bits a character, most significant first. */
    fun phraseBits(phrase: String): List<Boolean> = phrase.codePoints().toArray()
        .flatMap { c -> (7 downTo 0).map { ((if (c < 256) c else '?'.code) shr it) and 1 == 1 } }.ifEmpty { listOf(false, true) }

    private fun phase(x: Int): Double {
        val h = HALVES
        val n = h.size - 1
        if (x <= h[0]) return PI * (x - h[0]) / (h[1] - h[0])
        for (i in 0 until n) if (x <= h[i + 1]) return PI * (i + (x - h[i]).toDouble() / (h[i + 1] - h[i]))
        return PI * (n + (x - h[n]).toDouble() / (h[n] - h[n - 1]))
    }

    // The analogue part's points don't move sideways: their phase and height are worked out once.
    private val xs = (BITS[1] + 2..END step 3).toList().toIntArray()
    private val phases = DoubleArray(xs.size) { phase(xs[it]) }
    private val heights = DoubleArray(xs.size) {
        val k = (xs[it] - BITS[1]) / 20.0
        val i = min(k.toInt(), ENV.size - 2)
        ENV[i] + (ENV[i + 1] - ENV[i]) * min(1.0, k - i)
    }

    /** The logo's line at [t] seconds, in the logo's own pixels, a point at a time: the phrase's [bits]
     *  streaming right into the analogue part. */
    fun line(bits: List<Boolean>, t: Double, point: (x: Double, y: Double) -> Unit) {
        val b0 = BITS[0].toDouble()
        val b1 = BITS[1].toDouble()
        val sent = t * BIT_RATE
        val j0 = floor(sent).toLong()
        fun level(j: Long) = if (bits[Math.floorMod(j, bits.size.toLong()).toInt()]) -BIT_AMP else BIT_AMP
        var j = j0 + floor((b1 - b0) / BIT_W).toLong() + 1   // the leftmost bit that can show, then rightwards
        while (j >= j0) {
            val right = b1 - (j - sent) * BIT_W
            if (right > b0) {
                point(max(b0, right - BIT_W), MID + level(j))
                point(min(right, b1), MID + level(j))
            }
            j--
        }
        val u = min(1.0, (sent - j0) / BIT_RATE / SWING)
        val start = level(j0 - 1) + (level(j0) - level(j0 - 1)) * u * u * (3 - 2 * u)
        point(b1, MID + start)
        val ph = 2 * PI * CARRIER_HZ * t
        for (i in xs.indices) {
            val join = max(0.0, 1 - (xs[i] - b1) / JOIN)
            point(xs[i].toDouble(), MID + start * join * join - heights[i] * sin(phases[i] - ph))
        }
    }
}

/** Some text on the label, in [colour] (null: the line's own ink), with a [dot] before it if it has one. */
internal data class Piece(val text: String, val colour: Int? = null, val dot: Int? = null)

/** What the record's label says: GET /player/label. */
internal data class LabelLines(
    val left: List<List<Piece>>, val right: List<List<Piece>>, val title: String, val sub: String,
    val net: List<Piece>, val link: List<Piece>, val rim: List<Piece>,
) {
    /** What a screen reader says for it. */
    fun spoken(): String = (listOf("MUCstreamer", title) + (left + right + listOf(net, link, rim)).map { l -> l.joinToString("") { it.text } })
        .joinToString(", ")
}

/** What is credited when there is nothing to play; each streamer has its own, set on its web page. */
internal data class SongCredit(val title: String, val artist: String, val album: String) {
    val sub get() = listOf(artist, album).filter { it.isNotEmpty() }.joinToString(" · ")

    companion object {
        /** For a streamer too old to say, or out of reach. */
        val OURS = SongCredit("The Pathway to Joy", "MUCstreamer", "Between Songs")
    }
}

internal data class RecordFigures(val lines: LabelLines, val phrases: List<String>, val song: SongCredit? = null) {
    companion object {
        private fun colour(a: JSONArray, i: Int): Int? = if (a.isNull(i)) null
            else a.getString(i).removePrefix("#").toInt(16).let { (0xFF shl 24) or it }

        private fun line(a: JSONArray) = List(a.length()) { i -> a.getJSONArray(i).let { Piece(it.getString(0), colour(it, 1), colour(it, 2)) } }

        /** Null if it isn't a label. */
        fun parse(j: JSONObject): RecordFigures? = runCatching {
            val l = j.getJSONObject("lines")
            fun column(k: String) = l.getJSONArray(k).let { a -> List(a.length()) { line(a.getJSONArray(it)) } }
            val phrases = j.getJSONArray("phrases")
            RecordFigures(
                LabelLines(column("left"), column("right"), l.getString("title"), l.getString("sub"),
                    line(l.getJSONArray("net")), line(l.getJSONArray("link")), line(l.getJSONArray("rim"))),
                List(phrases.length()) { phrases.getString(it) },
                j.optJSONObject("song")?.let { SongCredit(it.optString("title"), it.optString("artist"), it.optString("album")) },
            )
        }.getOrNull()
    }
}

/** Draws the still parts of the record, a [side] pixels square, its label in the colours of [look]. */
internal class RecordPress(context: Context, private val look: Rec.Look) {
    private val black: Typeface = context.resources.getFont(R.font.archivo_black)
    private val inter400: Typeface = context.resources.getFont(R.font.inter_400)
    private val inter500: Typeface = context.resources.getFont(R.font.inter_500)
    private val inter600: Typeface = context.resources.getFont(R.font.inter_600)

    /** The record without its printing: vinyl, grooves, sheen, the label's paper, the hole. */
    fun disc(side: Int): Bitmap {
        val out = Bitmap.createBitmap(side, side, Bitmap.Config.ARGB_8888)
        val g = Canvas(out)
        val r0 = side.toFloat()        // laid out at twice the size, as the screen's
        val n = side * 2
        g.scale(0.5f, 0.5f)
        val fill = Paint(Paint.ANTI_ALIAS_FLAG)
        val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
        fun disc(r: Double, colour: Int) { fill.color = colour; g.drawCircle(r0, r0, r.toFloat(), fill) }
        fun ring(r: Double, colour: Int, w: Int) { line.color = colour; line.strokeWidth = w.toFloat(); g.drawCircle(r0, r0, r.toFloat(), line) }
        disc(r0.toDouble(), Rec.VINYL)
        val rnd = Random(4)
        val step = max(2, n / 360)
        var r = r0 * 0.98
        while (r > r0 * (Rec.LABEL + 0.02)) {   // the grooves, a little uneven
            val v = 24 + rnd.nextInt(-5, 7)
            ring(r, Rec.rgb(v, v, v + 1), 1)
            r -= step * if (rnd.nextInt(3) == 0) 1.5 else 1.0
        }
        for (f in doubleArrayOf(0.99, 0.9, Rec.LABEL + 0.015)) ring(r0 * f, Rec.rgb(34, 34, 36), max(1, n / 400))
        val all = RectF(0f, 0f, 2 * r0, 2 * r0)
        for ((centre, peak) in listOf(217 to 30, 37 to 20)) for (a in -40..40 step 2) {   // light on the grooves, two sides
            fill.color = ((peak * exp(-(a / 16.0) * (a / 16.0))).toInt() shl 24) or 0xFFFFFF
            g.drawArc(all, (centre + a).toFloat(), 2f, true, fill)
        }
        val lr = r0 * Rec.LABEL
        disc(lr, look.paper)
        ring(lr * 0.64, look.ring, max(1, n / 500))   // the pressing ring
        disc(lr * 0.075, Rec.rgb(0, 0, 0))
        return out
    }

    /** A copy of [disc] with its label printed with [lines] (without them, only our mark). */
    fun print(disc: Bitmap, lines: LabelLines?): Bitmap {
        val out = disc.copy(Bitmap.Config.ARGB_8888, true)
        val g = Canvas(out)
        val c = disc.width / 2f
        val u = (c * Rec.LABEL / 100).toFloat()
        val p = Paint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG)
        fun font(face: Typeface, size: Double) { p.typeface = face; p.textSize = (size * u).toFloat() }
        fun middle() = p.fontMetrics.let { -(it.ascent + it.descent) / 2 }
        /** Pieces centred on (x, y) label units; a dot goes before its piece. */
        fun put(pieces: List<Piece>, x: Double, y: Double, ink: Int = look.ink) {
            val gap = 7 * u
            val cy = c + (y * u).toFloat()
            var px = c + (x * u).toFloat() - pieces.sumOf { (p.measureText(it.text) + if (it.dot != null) gap else 0f).toDouble() }.toFloat() / 2
            for (s in pieces) {
                if (s.dot != null) {
                    p.color = s.dot
                    g.drawCircle(px + 2.6f * u, cy, 2.6f * u, p)
                    px += gap
                }
                p.color = s.colour ?: ink
                g.drawText(s.text, px, cy + middle(), p)
                px += p.measureText(s.text)
            }
        }
        font(black, 11.0)
        put(listOf(Piece("MUCstreamer", look.mark)), 0.0, Rec.WORDMARK_Y)
        if (lines == null) return out
        font(inter500, 8.0)
        for ((column, x) in listOf(lines.left to -60.0, lines.right to 60.0)) column.forEachIndexed { i, l -> put(l, x, 24 - (column.size - 1 - i) * 10.5) }
        font(inter600, 12.0)
        put(listOf(Piece(lines.title)), 0.0, 34.0)
        font(inter400, 7.4)
        put(listOf(Piece(lines.sub)), 0.0, 46.0, look.faint)
        font(inter600, 8.6)
        put(lines.net, 0.0, 57.0)
        font(inter400, 6.6)
        put(lines.link, 0.0, 67.0, look.faint)
        // the small print round the bottom of the rim, reading left to right
        font(inter400, 5.2)
        val rr = 93.5 * u
        val glyphs = lines.rim.flatMap { s -> s.text.map { ch -> Triple(ch.toString(), s.colour ?: look.faint, p.measureText(ch.toString())) } }
        var a = PI / 2 + glyphs.sumOf { it.third.toDouble() } / rr / 2
        for ((ch, colour, w) in glyphs) {
            val mid = a - w / 2 / rr
            g.save()
            g.translate((c + rr * cos(mid)).toFloat(), (c + rr * sin(mid)).toFloat())
            g.rotate(Math.toDegrees(mid - PI / 2).toFloat())
            p.color = colour
            g.drawText(ch, -w / 2, middle(), p)
            g.restore()
            a -= w / rr
        }
        return out
    }
}

/** Where the record gets its label; asked every couple of seconds while the record shows and [asking]. [track] picks the phrase its bits spell.
 *  [idle]: there is nothing to play, so the purple one. */
internal class RecordSource(val track: Long, val asking: Boolean, val idle: Boolean = false, val figures: suspend () -> RecordFigures?)

private const val LABEL_EVERY = 2_000L

/** The record in the cover's place, its label brought up to date while it shows. */
@Composable
internal fun RecordArt(source: RecordSource, modifier: Modifier = Modifier) = key(source.idle) { Record(source, modifier) }

@Composable
private fun Record(source: RecordSource, modifier: Modifier) {
    val look = if (source.idle) Rec.IDLE else Rec.PLAYING
    val context = LocalContext.current
    val press = remember { RecordPress(context, look) }
    var figures by remember { mutableStateOf<RecordFigures?>(null) }
    var side by remember { mutableIntStateOf(0) }
    var disc by remember { mutableStateOf<Bitmap?>(null) }
    var printed by remember { mutableStateOf<ImageBitmap?>(null) }
    var t by remember { mutableDoubleStateOf(0.0) }
    val latest by rememberUpdatedState(source)

    LaunchedEffect(source.asking) {
        while (source.asking) {
            val first = figures == null
            latest.figures()?.let { figures = it }
            // The network's figures come a second after the first look.
            delay(if (first) 1_200L else LABEL_EVERY)
        }
    }
    LaunchedEffect(side) { if (side > 0) disc = withContext(Dispatchers.Default) { press.disc(side) } }
    val lines = figures?.lines
    LaunchedEffect(disc, lines) { disc?.let { d -> printed = withContext(Dispatchers.Default) { press.print(d, lines) }.asImageBitmap() } }
    LaunchedEffect(Unit) { while (true) withFrameNanos { t = it / 1e9 } }

    val phrases = figures?.phrases.orEmpty().ifEmpty { listOf("music") }
    val phrase = phrases[Math.floorMod(source.track, phrases.size.toLong()).toInt()]
    val bits = remember(phrase) { Rec.phraseBits(phrase) }
    val path = remember { Path() }
    Canvas(modifier.fillMaxSize().clip(Shape).background(Color.Black).onSizeChanged { side = min(it.width, it.height) }
        .semantics { contentDescription = lines?.spoken() ?: "MUCstreamer" }) {
        val image = printed ?: return@Canvas
        drawImage(image)
        val c = image.width / 2.0
        val u = c * Rec.LABEL / 100
        val f = Rec.WAVE_W * u / (Rec.END - Rec.BITS[0])
        path.rewind()
        Rec.line(bits, t) { x, y ->
            val px = (c - Rec.WAVE_W * u / 2 + (x - Rec.BITS[0]) * f).toFloat()
            val py = (c + Rec.WAVE_Y * u + (y - Rec.MID) * f).toFloat()
            if (path.isEmpty) path.moveTo(px, py) else path.lineTo(px, py)
        }
        drawPath(path, Color(look.ink), style = Stroke(max(1.0, Rec.STROKE * f).toFloat(), join = StrokeJoin.Round))
    }
}
