package com.mucstream.provision

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.max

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

/** Seconds into the loop of MucShapes.flowingLine: running while [moving], held where it is otherwise. */
@Composable
private fun flowTime(moving: Boolean): Float {
    var t by remember { mutableFloatStateOf(0f) }
    LaunchedEffect(moving) {
        if (!moving || coroutineContext[MotionDurationScale]?.scaleFactor == 0f) return@LaunchedEffect   // or the phone's animations are off
        var last = withFrameNanos { it }
        while (true) withFrameNanos { now ->
            t = (t + (now - last) / 1e9f) % MucShapes.FLOW_SECONDS
            last = now
        }
    }
    return t
}

/** The whole mark: MUC, the line and the note for [kind]. [moving] null: the logo exactly. Otherwise, for small
 *  sizes, the simpler line of MucShapes.flowingLine: its bits stream into the wave while true, and stand still while false. */
@Composable
internal fun MucMark(kind: MarkKind, width: Dp, modifier: Modifier = Modifier, moving: Boolean? = null, label: String = "MUC") {
    val t = moving?.let { flowTime(it) }
    Canvas(modifier.size(width = width, height = width * (VIEW_H / VIEW_W)).semantics { contentDescription = label }) {
        val s = size.width / VIEW_W
        withTransform({
            translate(-VIEW_X * s, -VIEW_Y * s)
            scale(s, s, pivot = Offset.Zero)
        }) {
            with(MucShapes) { lettersAt { drawPath(letters, LogoRed) } }
            MucShapes.note(kind).forEach { drawPath(it, LogoRed) }
        }
        val at = { x: Float, y: Float -> Offset((x - VIEW_X) * s, (y - VIEW_Y) * s) }
        val line = if (t == null) MucShapes.line(at) else MucShapes.flowingLine(t, at)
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
