package com.mucstream.provision

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.max
import kotlin.math.min

/*
 * Drawing the MUCstreamer marks from the shapes in MucShapes.kt.
 */

/** Which model mark a streamer shows: the plain note, C-sharp (S/PDIF out) or C-flat (analog RCA out). */
enum class MarkKind { Generic, Sharp, Flat }

/** From GET /status "output": "spdif" or "analog"; anything else (older streamers) is the plain mark. */
internal fun markKind(output: String?) = when (output) {
    "spdif" -> MarkKind.Sharp
    "analog" -> MarkKind.Flat
    else -> MarkKind.Generic
}

private const val VIEW_X = 8.0f
private const val VIEW_Y = 5.0f
private const val VIEW_W = 66.3f
private const val VIEW_H = 31.6f

/** The wave's phase, turning while [moving]; 0 (the logo exactly) otherwise. */
@Composable
private fun wavePhase(moving: Boolean): Float = if (moving) {
    val t = rememberInfiniteTransition(label = "wave")
    t.animateFloat(0f, (2 * Math.PI).toFloat(),
        infiniteRepeatable(tween(2400, easing = LinearEasing)), label = "phase").value
} else 0f

/** The whole mark: MUC, the line and the note for [kind]. The burst moves while [moving]. */
@Composable
internal fun MucMark(kind: MarkKind, width: Dp, modifier: Modifier = Modifier, moving: Boolean = false, label: String = "MUC") {
    val shift = wavePhase(moving)
    Canvas(modifier.size(width = width, height = width * (VIEW_H / VIEW_W)).semantics { contentDescription = label }) {
        val s = size.width / VIEW_W
        withTransform({
            translate(-VIEW_X * s, -VIEW_Y * s)
            scale(s, s, pivot = Offset.Zero)
        }) {
            with(MucShapes) { lettersAt { drawPath(letters, LogoRed) } }
            MucShapes.note(kind).forEach { drawPath(it, LogoRed) }
        }
        val line = MucShapes.line(0, MucShapes.LINE_END, shift) { x, y -> Offset((x - VIEW_X) * s, (y - VIEW_Y) * s) }
        drawPath(line, Brass, style = Stroke(max(MucShapes.LINE * s, 1.dp.toPx()), cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}

private const val C_VIEW_X = 8.0f
private const val C_VIEW_W = 69.0f
/** One bit frame of the moving company mark; a loop is three. */
private const val FRAME_MS = 2400

/** The company mark (MUC over the line, small bits at its end), moving: see MucShapes.companyLine. */
@Composable
internal fun CompanyMark(width: Dp, modifier: Modifier = Modifier, label: String = "MUC") {
    val frames = rememberInfiniteTransition(label = "company").animateFloat(0f, 3f,
        infiniteRepeatable(tween(3 * FRAME_MS, easing = LinearEasing)), label = "frames").value
    Canvas(modifier.size(width = width, height = width * (VIEW_H / C_VIEW_W)).semantics { contentDescription = label }) {
        val s = size.width / C_VIEW_W
        withTransform({
            translate(-C_VIEW_X * s, -VIEW_Y * s)
            scale(s, s, pivot = Offset.Zero)
        }) {
            with(MucShapes) { lettersAt { drawPath(letters, LogoRed) } }
        }
        val line = MucShapes.companyLine(10 * frames, (2 * Math.PI * frames).toFloat()) { x, y ->
            Offset((x - C_VIEW_X) * s, (y - VIEW_Y) * s)
        }
        drawPath(line, Brass, style = Stroke(max(MucShapes.LINE * s, 1.dp.toPx()), cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}

// One box around all three notes (logo units), so plain, sharp and flat sit alike in a row.
private const val NOTE_X = 61.5f
private const val NOTE_Y = 15.2f
private const val NOTE_W = 12.6f
private const val NOTE_H = 12.8f

/**
 * A streamer's note alone (plain, C-sharp or C-flat) for list rows: logo red while the
 * streamer is reachable, dim when not.
 */
@Composable
internal fun NoteMark(kind: MarkKind, live: Boolean, modifier: Modifier = Modifier, height: Dp = 20.dp) {
    Canvas(modifier.size(width = height * (NOTE_W / NOTE_H), height = height).semantics {
        contentDescription = if (live) "Online" else "Offline"
    }) {
        val s = size.height / NOTE_H
        withTransform({
            translate(-NOTE_X * s, -NOTE_Y * s)
            scale(s, s, pivot = Offset.Zero)
        }) {
            MucShapes.note(kind).forEach { drawPath(it, if (live) LogoRed else LineStrong) }
        }
    }
}

private const val SHORT_FIRST_BIT = 7
private const val SHORT_END = 60f

/**
 * Online indicator: the mark's line, shortened to its last bits and the burst. The burst moves while
 * the streamer is reachable (or [moving]); a flat dim line when not.
 */
@Composable
internal fun LiveWave(
    live: Boolean, modifier: Modifier = Modifier,
    width: Dp = 28.dp, height: Dp = 12.dp,
    line: Dp = 1.4.dp, color: Color = Live, label: String? = null, moving: Boolean = live,
) {
    val shift = wavePhase(moving)
    Canvas(modifier.size(width = width, height = height).semantics {
        contentDescription = label ?: if (live) "Online" else "Offline"
    }) {
        val w = size.width; val h = size.height; val mid = h / 2
        val stroke = line.toPx()
        if (!live) {
            drawLine(LineStrong, Offset(stroke / 2, mid), Offset(w - stroke / 2, mid), strokeWidth = stroke, cap = StrokeCap.Round)
            return@Canvas
        }
        val x0 = MucShapes.bitX(SHORT_FIRST_BIT)
        val s = min((w - stroke) / (SHORT_END - x0), (h - stroke) / (2 * MucShapes.BURST_PEAK))
        val left = (w - (SHORT_END - x0) * s) / 2
        val path = MucShapes.line(SHORT_FIRST_BIT, SHORT_END, shift) { x, y -> Offset(left + (x - x0) * s, mid + (y - MucShapes.MID) * s) }
        drawPath(path, color, style = Stroke(stroke, cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}
