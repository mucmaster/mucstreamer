package com.mucstream.provision

import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** One screen of the setup tour: a screenshot from docs/assets/app (copied into the APK by the build, see
 *  build.gradle.kts), what it shows, and where the next tap lands, in fractions of the picture (or none). */
internal data class TourStep(val src: String, val text: String, val tapX: Float? = null, val tapY: Float? = null)

// The "Set up" part of the App page's walkthrough (docs/mucstreamer/control.html), with the same pictures and words.
internal val SETUP_TOUR = listOf(
    TourStep("assets/app/01-start.webp", "Start screen. MUCstreamers on your network show up by themselves. Tap Search to find a new one.", 0.50f, 0.92f),
    TourStep("assets/app/02-search.webp", "A new MUCstreamer waits in Bluetooth setup. Tap it.", 0.50f, 0.413f),
    TourStep("assets/app/03-bt-connect.webp", "The phone links to it over Bluetooth."),
    TourStep("assets/app/04-wifi.webp", "A new streamer calls itself mucstreamer. Tap Identify: its green light blinks, so you know it is the right one. Then name it…", 0.825f, 0.202f),
    TourStep("assets/app/05-wifi-filled.webp", "…this one becomes quintet. Choose your Wi-Fi network, type its password, then tap Connect streamer.", 0.50f, 0.919f),
    TourStep("assets/app/06-connected.webp", "The streamer takes its new name and joins your network, paired with this phone.", 0.50f, 0.92f),
    TourStep("assets/app/07-my-streamers.webp", "quintet is now one of My streamers. Its mark is red while it is online. Tap it to play.", 0.50f, 0.316f),
)

/** The setup tour: the screens play by themselves (as on the App page), or step with ‹ ›. */
@Composable
internal fun SetupTourScreen(onClose: () -> Unit) {
    BackHandler { onClose() }
    val ctx = LocalContext.current
    // Android's "Remove animations" turns autoplay off, like prefers-reduced-motion on the page.
    val motion = remember {
        Settings.Global.getFloat(ctx.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) != 0f
    }
    var i by rememberSaveable { mutableIntStateOf(0) }
    var playing by rememberSaveable { mutableStateOf(motion) }
    val tap = remember { Animatable(0f) }
    val step = SETUP_TOUR[i]

    LaunchedEffect(i, playing) {
        tap.snapTo(0f)
        if (!playing) return@LaunchedEffect
        val hasTap = step.tapX != null
        val stay = if (i == SETUP_TOUR.lastIndex) 6000L else if (hasTap) 4200L else 3200L
        if (hasTap) {
            delay(stay - 1100)
            launch { tap.animateTo(1f, tween(1000)) }
            delay(1100)
        } else delay(stay)
        i = (i + 1) % SETUP_TOUR.size
    }

    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 16.dp, bottom = 24.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose, modifier = Modifier.semantics { contentDescription = "Back" }) {
                Chevron(color = Ink, back = true)
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth().padding(vertical = 12.dp), contentAlignment = Alignment.Center) {
            // A phone: a dark bezel round the screenshot, as on the App page.
            BoxWithConstraints(
                Modifier.aspectRatio(SCREENSHOT_RATIO, matchHeightConstraintsFirst = true)
                    .border(5.dp, Color(0xFF232327), RoundedCornerShape(24.dp))
                    .padding(5.dp).clip(RoundedCornerShape(19.dp)).background(Ground),
            ) {
                val wPx = with(LocalDensity.current) { maxWidth.roundToPx() }
                Crossfade(targetState = step.src, animationSpec = tween(if (motion) 600 else 0), label = "tour") { src ->
                    rememberGuideBitmap(src, wPx)?.let {
                        Image(it, contentDescription = null, contentScale = ContentScale.FillBounds, modifier = Modifier.fillMaxSize())
                    }
                }
                // The tap: a ring that lands on what the next screen came from (the page's .tap animation).
                if (step.tapX != null && step.tapY != null) {
                    val ring = maxWidth * 0.136f
                    val t = tap.value
                    val scale = when {
                        t < 0.30f -> 1.6f - 0.6f * (t / 0.30f)
                        t < 0.55f -> 1f - 0.2f * ((t - 0.30f) / 0.25f)
                        else -> 0.8f + 0.4f * ((t - 0.55f) / 0.45f)
                    }
                    val alpha = if (t == 0f) 0f else if (t < 0.30f) t / 0.30f else if (t < 0.55f) 1f else 1f - (t - 0.55f) / 0.45f
                    Box(
                        Modifier.offset(maxWidth * step.tapX - ring / 2, maxHeight * step.tapY - ring / 2).size(ring)
                            .graphicsLayer { scaleX = scale; scaleY = scale; this.alpha = alpha }
                            .background(Ink.copy(alpha = 0.35f), CircleShape).border(2.dp, Ink.copy(alpha = 0.8f), CircleShape),
                    )
                }
            }
        }
        Text(step.text, style = Body.copy(lineHeight = 22.sp), minLines = 3, textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth())
        Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.Center) {
            Text("‹", style = Body.copy(fontSize = 24.sp, color = Muted), modifier = Modifier
                .semantics { contentDescription = "Previous screen" }
                .clickable { i = (i - 1 + SETUP_TOUR.size) % SETUP_TOUR.size }.padding(horizontal = 18.dp, vertical = 6.dp))
            Text("${i + 1} / ${SETUP_TOUR.size}", style = Caps)
            Text("›", style = Body.copy(fontSize = 24.sp, color = Muted), modifier = Modifier
                .semantics { contentDescription = "Next screen" }
                .clickable { i = (i + 1) % SETUP_TOUR.size }.padding(horizontal = 18.dp, vertical = 6.dp))
        }
        Text(if (playing) "PAUSE" else "PLAY", style = Caps, modifier = Modifier.align(Alignment.CenterHorizontally)
            .clickable { playing = !playing }.padding(horizontal = 16.dp, vertical = 10.dp))
    }
}
