package com.mucstream.provision

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Settings
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// ------------------------------------------------------------------ look

internal val Ground = Color(0xFF0E0E0F)
internal val Surface = Color(0xFF17171A)
internal val Line = Color(0xFF2C2C30)
internal val LineStrong = Color(0xFF3A3A3F)
internal val Ink = Color(0xFFECE8E1)
internal val Muted = Color(0xFFA39E95)

/** Shown with the Qobuz row (compliance): upmpdcli's Qobuz plugin is not a certified Qobuz client. */
internal const val QOBUZ_UNOFFICIAL =
    "Unofficial: uses open-source upmpdcli. Not certified by or affiliated with Qobuz."
internal val Brass = Color(0xFFC9A45C)
internal val LogoRed = Color(0xFFC0182A)
/** Soft green for "up and running", and for music playing in time. */
internal val Live = Color(0xFF7FBF8E)
/** Yellow for "at risk": a recent hiccup, or a link with little headroom. */
internal val Caution = Color(0xFFE8C547)

internal val ArchivoBlack = FontFamily(Font(R.font.archivo_black))
internal val Inter = FontFamily(
    Font(R.font.inter_400, FontWeight.Normal),
    Font(R.font.inter_500, FontWeight.Medium),
    Font(R.font.inter_600, FontWeight.SemiBold),
)
internal val Mono = FontFamily(Font(R.font.jetbrains_mono_500, FontWeight.Medium))

internal val Shape = RoundedCornerShape(6.dp)
internal val Body = TextStyle(fontFamily = Inter, color = Ink, fontSize = 15.sp)
internal val Caps = TextStyle(
    fontFamily = Inter, fontWeight = FontWeight.SemiBold, fontSize = 11.sp,
    letterSpacing = 2.sp, color = Muted,
)


class MainActivity : ComponentActivity() {
    private lateinit var provisioner: Provisioner

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        ListStore.init(applicationContext)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Ground.toArgb()),
            navigationBarStyle = SystemBarStyle.dark(Ground.toArgb()),
        )
        provisioner = Provisioner(this)
        // Back where you were after Android recreated the app (rotation is handled in place).
        savedInstanceState?.getString("player")?.let { provisioner.remote.player = it }
        intent?.data?.let { provisioner.dropbox.onRedirect(it) }
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Brass, onPrimary = Ground, background = Ground, surface = Surface,
                    onSurface = Ink, onBackground = Ink, outline = LineStrong,
                ),
            ) {
                Box(Modifier.fillMaxSize().background(Ground).safeDrawingPadding().imePadding()) {
                    App(provisioner)
                }
            }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        provisioner.remote.player?.let { outState.putString("player", it) }
    }

    /** Dropbox's sign-in page comes back here (mucstream://dropbox-callback). */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        intent.data?.let { provisioner.dropbox.onRedirect(it) }
    }

    override fun onStart() {
        super.onStart()
        provisioner.remote.start()
    }

    override fun onStop() {
        provisioner.remote.stop()
        super.onStop()
    }

    override fun onDestroy() {
        provisioner.disconnect()
        super.onDestroy()
    }
}

private val PERMS = arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)

@Composable
fun App(p: Provisioner) {
    val ctx = LocalContext.current
    var granted by remember {
        mutableStateOf(PERMS.all { ctx.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED })
    }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        granted = it.values.all { ok -> ok }
        if (granted) p.startScan()
    }
    val search = { if (granted) p.startScan() else launcher.launch(PERMS) }

    when {
        p.shuttingDown -> ShutdownScreen(p)
        p.remote.resetting != null -> ResettingScreen(p, p.remote.resetting!!)
        p.remote.selected != null && p.phase != Phase.Ready && p.phase != Phase.Connecting ->
            ControlScreen(p, p.remote.selected!!)
        p.remote.player != null && p.phase != Phase.Ready && p.phase != Phase.Connecting -> {
            val name = p.remote.player!!
            PlayerScreen(p, name, onStatus = { p.remote.selected = name }, onClose = { p.remote.player = null })
        }
        p.joinedSsid != null -> DoneScreen(p)
        p.phase == Phase.Ready -> NetworkScreen(p)
        p.phase == Phase.Connecting -> ConnectingScreen(p)
        else -> FindScreen(p, granted, search)
    }
}

// --------------------------------------------------------------- pieces

@Composable
private fun Logo(large: Boolean, subtitle: Boolean = true, title: String = "MUCstreamer Setup", kind: MarkKind = MarkKind.Generic) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(if (large) 10.dp else 4.dp)) {
        MucMark(kind, width = if (large) 220.dp else 76.dp)
        if (subtitle) Text(
            title,
            style = Body.copy(
                color = Muted, fontWeight = FontWeight.Medium,
                fontSize = if (large) 15.sp else 12.sp, letterSpacing = if (large) 1.5.sp else 1.sp,
            ),
        )
    }
}

/** The streamer's mark, small; its burst moves while music plays. */
@Composable
internal fun StreamerMark(playing: Boolean, kind: MarkKind = MarkKind.Generic) {
    MucMark(kind, width = 40.dp, moving = playing, label = "")
}

@Composable
private fun Dot(color: Color = Brass) {
    Box(Modifier.size(8.dp).background(color, CircleShape))
}

@Composable
private fun NetworkSection(net: Map<String, List<NetPoint>>, audio: String, other: String, showing: Boolean, toggle: () -> Unit) {
    var details by rememberSaveable { mutableStateOf(false) }
    val shown = net.entries.filter { (k, pts) -> !k.startsWith("_") && pts.any { it.up } }.sortedBy { if (it.key.startsWith("wl")) 1 else 0 }
    val mpd = net[Remote.MPD].orEmpty()
    // What the music needs: the stream's average rate over the last 10 s of playing.
    val need = mpd.takeLast(10).filter { it.up && it.rx > 0 }.map { it.rx }.takeIf { it.isNotEmpty() }?.average()?.toLong()
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text("MUSIC QUALITY", style = Caps)
            Text(if (showing) "HIDE" else "SHOW", style = Caps.copy(color = Brass), modifier = Modifier.clickable(onClick = toggle))
        }
        if (showing && shown.isNotEmpty()) Panel {
            Column {
                // The connection carrying the traffic, and its link rate.
                val mainEntry = shown.maxByOrNull { e -> e.value.sumOf { it.rx } }
                val main = mainEntry?.value.orEmpty()
                val usable = usableFactor(mainEntry?.key.orEmpty())
                val link = main.lastOrNull()?.link?.let { it * usable }
                MusicRow(mpd, audio, other, need, link)
                QualityBand(mpd, main, usable)
                Divider()
                Row(
                    Modifier.fillMaxWidth().clickable { details = !details }.padding(horizontal = 16.dp, vertical = 12.dp),
                    horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("Details", style = Body.copy(fontSize = 14.sp, color = Muted))
                    Chevron(down = !details, up = details)
                }
                if (details) {
                    shown.forEach { e ->
                        Divider()
                        NetGraph(e.key, e.value)
                        if (e.key.startsWith("wl")) WifiStatus(e.value)
                    }
                }
            }
        }
    }
}

/**
 * Is the music playing smoothly? Green when playback has kept time for the last
 * minute, yellow after a recent hiccup, red only while it is stalling now
 * (the same scheme as the HDMI screen's playhead).
 */
@Composable
private fun MusicRow(mpd: List<NetPoint>, audio: String, other: String, need: Long?, link: Double?) {
    val playing = mpd.lastOrNull()?.up == true
    val recent = mpd.takeLast(60).filter { it.up }
    val stallingNow = mpd.takeLast(5).count { it.up && !it.smooth } >= 3
    val hiccup = recent.any { !it.smooth }
    val dot = when {
        !playing -> LineStrong
        stallingNow -> LogoRed
        hiccup -> Caution
        else -> Live
    }
    // "44100:16:2" -> "16/44.1"
    val fmt = audio.split(":").takeIf { it.size >= 2 }?.let { (r, b) ->
        val k = (r.toDoubleOrNull() ?: 0.0) / 1000
        "$b/${if (k % 1.0 == 0.0) "%.0f".format(k) else "%.1f".format(k)}"
    }
    val value = if (!playing) when {
        other.isNotEmpty() -> "Not measuring"
        else -> "Not playing"
    } else listOfNotNull(
        fmt,
        // e.g. "1.1 of ~36 Mb/s": what the stream needs against what the link can practically carry.
        need?.let { n -> if (link != null) "%.1f of ~%.0f Mb/s".format(n * 8 / 1e6, link) else rate(n) },
    ).joinToString("  ·  ")
    InfoRow("Music", value, dot = dot)
}

/**
 * Music quality over the last 5 minutes, one bar per second. The colour says
 * whether it is fine: green while playing in time with the link at least twice
 * what the stream needs, yellow when the link is tight, red when playback
 * stalled, dim when idle. The height is the headroom (practical link rate over
 * what the stream needs) on a log scale from 1x at the bottom to 100x at the top, so
 * swings that stay tall are still plenty of room.
 */
@Composable
private fun QualityBand(mpd: List<NetPoint>, main: List<NetPoint>, usable: Double) {
    if (mpd.isEmpty()) return
    val offset = main.size - mpd.size
    fun ratio(i: Int): Double? {
        val p = mpd[i]
        val link = main.getOrNull(i + offset)?.link ?: return null
        return if (p.up && p.rx > 0) link * usable * 1e6 / 8 / p.rx else null
    }
    val now = (mpd.indices.reversed()).firstNotNullOfOrNull { i -> if (i >= mpd.size - 10) ratio(i) else null }
    Column(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text("Headroom", style = Body.copy(fontSize = 12.sp, color = Muted))
            Text(now?.let { "%.0f×".format(it) } ?: "–", style = TextStyle(fontFamily = Mono, fontSize = 12.sp,
                color = now?.let { Hints.colour(Hints.headroom(it)) } ?: Ink))
        }
        Canvas(Modifier.fillMaxWidth().height(40.dp).semantics { contentDescription = "Music quality" }) {
            val w = size.width; val h = size.height
            val step = w / (Remote.NET_WINDOW - 1)
            val x0 = w - (mpd.size - 1) * step
            // 1x (just enough) is the bottom line; 10x and 100x are faint guides.
            drawLine(LineStrong, Offset(0f, h - 0.5f), Offset(w, h - 0.5f), strokeWidth = 1f)
            drawLine(Line, Offset(0f, h / 2), Offset(w, h / 2), strokeWidth = 1f)
            mpd.forEachIndexed { i, p ->
                val r = ratio(i)
                val c = when {
                    !p.up -> Line
                    !p.smooth -> LogoRed
                    r != null && r < 2 -> Caution
                    else -> Live
                }
                val frac = when {
                    !p.up -> 0.05f
                    r == null -> 0.5f
                    else -> (kotlin.math.log10(r) / 2).toFloat().coerceIn(0.05f, 1f)
                }
                drawRect(c, Offset(x0 + i * step - step / 2, h * (1 - frac)), Size(step + 0.5f, h * frac))
            }
        }
    }
}

/**
 * Share of the negotiated link rate you can expect to actually move: Wi-Fi
 * spends about half its air time on overhead and retries; Ethernet ~94%.
 */
private fun usableFactor(iface: String) = if (iface.startsWith("wl")) 0.5 else 0.94

private fun rate(bytesPerSec: Long): String {
    val b = bytesPerSec * 8.0
    return if (b >= 1e6) "%.1f Mb/s".format(b / 1e6) else "%.0f kb/s".format(b / 1e3)
}

@Composable
private fun NetGraph(iface: String, pts: List<NetPoint>) {
    val last = pts.lastOrNull() ?: return
    val small = TextStyle(fontFamily = Mono, fontSize = 12.sp, color = Muted)
    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text(if (iface.startsWith("wl")) "Wi-Fi" else "Ethernet", style = Body.copy(fontSize = 14.sp))
            Text("↓ ${rate(last.rx)}  ↑ ${rate(last.tx)}", style = small)
        }
        Canvas(Modifier.fillMaxWidth().height(56.dp).semantics { contentDescription = "Network traffic" }) {
            val w = size.width; val h = size.height
            val step = w / (Remote.NET_WINDOW - 1)
            val x0 = w - (pts.size - 1) * step
            val pad = 2.dp.toPx()
            // 64 kb/s floor so an idle link doesn't magnify noise.
            val top = maxOf(pts.maxOf { maxOf(it.rx, it.tx) }, 8_000L).toFloat()
            fun y(v: Long) = h - pad - v / top * (h - 2 * pad)
            drawLine(Line, Offset(0f, h - 0.5f), Offset(w, h - 0.5f), strokeWidth = 1f)
            // Link down: red band (a real outage).
            pts.forEachIndexed { i, p ->
                if (!p.up) drawRect(LogoRed.copy(alpha = 0.22f), Offset(x0 + i * step - step / 2, 0f), Size(step, h))
            }
            val down = Path(); val up = Path()
            pts.forEachIndexed { i, p ->
                val x = x0 + i * step
                if (i == 0) { down.moveTo(x, y(p.rx)); up.moveTo(x, y(p.tx)) }
                else { down.lineTo(x, y(p.rx)); up.lineTo(x, y(p.tx)) }
            }
            val fill = Path().apply {
                addPath(down); lineTo(x0 + (pts.size - 1) * step, h); lineTo(x0, h); close()
            }
            drawPath(fill, Brass.copy(alpha = 0.14f))
            drawPath(down, Brass, style = Stroke(width = 1.4.dp.toPx(), join = StrokeJoin.Round))
            drawPath(up, Muted, style = Stroke(width = 1.dp.toPx(), join = StrokeJoin.Round))
        }
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            // Odd drops are normal on Wi-Fi; only a burst is worth colouring.
            NetStrip("Drops", pts.map { it.drops.toFloat() }, floor = 1f,
                color = { v -> Hints.drops(v.toInt()).let { if (it == 0) Muted else Hints.colour(it) } },
                value = "${last.drops}/s", valueColor = Hints.colour(Hints.drops(last.drops)))
        }
    }
}

/** Wi-Fi link over the last 5 minutes: signal and disconnects. */
@Composable
private fun WifiStatus(pts: List<NetPoint>?) {
    if (pts.isNullOrEmpty() || pts.none { it.up }) return
    val disconnects = pts.zipWithNext().count { (a, b) -> a.up && !b.up }
    val signal = pts.lastOrNull { it.up }?.signal
    Column {
        Divider()
        signal?.let { InfoRow("Signal", "$it dBm", hint = Hints.signal(it)) }
        if (signal != null) Divider()
        InfoRow("Disconnects", "$disconnects", hint = Hints.disconnects(disconnects))
    }
}

/** One second per bar over the same 5 minutes as the traffic graph; current value on the right. */
@Composable
private fun NetStrip(
    label: String, values: List<Float?>, floor: Float, value: String, valueColor: Color,
    color: (Float) -> Color = { Muted }, colors: List<Color>? = null,
) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(label, style = Body.copy(fontSize = 12.sp, color = Muted), modifier = Modifier.width(44.dp))
        Canvas(Modifier.weight(1f).height(16.dp)) {
            val w = size.width; val h = size.height
            val step = w / (Remote.NET_WINDOW - 1)
            val x0 = w - (values.size - 1) * step
            val top = maxOf(values.maxOfOrNull { it ?: 0f } ?: 0f, floor)
            drawLine(Line, Offset(0f, h - 0.5f), Offset(w, h - 0.5f), strokeWidth = 1f)
            values.forEachIndexed { i, v ->
                if (v != null && v > 0f) {
                    val x = x0 + i * step
                    drawLine(colors?.getOrNull(i) ?: color(v), Offset(x, h), Offset(x, h - maxOf(1.5.dp.toPx(), v / top * h)),
                        strokeWidth = maxOf(step, 1.dp.toPx()))
                }
            }
        }
        Text(value, style = TextStyle(fontFamily = Mono, fontSize = 12.sp, color = valueColor),
            textAlign = androidx.compose.ui.text.style.TextAlign.End, modifier = Modifier.width(64.dp))
    }
}

@Composable
internal fun Panel(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Box(modifier.fillMaxWidth().background(Surface, Shape).border(1.dp, Line, Shape)) { content() }
}

@Composable
private fun PrimaryButton(text: String, enabled: Boolean = true, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled, shape = Shape,
        colors = ButtonDefaults.buttonColors(
            containerColor = Brass, contentColor = Ground,
            disabledContainerColor = Surface, disabledContentColor = Muted,
        ),
        modifier = Modifier.fillMaxWidth().height(54.dp),
    ) {
        Text(text.uppercase(), style = Body.copy(color = Color.Unspecified, fontWeight = FontWeight.SemiBold, letterSpacing = 1.sp))
    }
}

@Composable
private fun SecondaryButton(text: String, enabled: Boolean = true, onClick: () -> Unit) {
    OutlinedButton(
        onClick = onClick, enabled = enabled, shape = Shape,
        border = BorderStroke(1.dp, LineStrong),
        colors = ButtonDefaults.outlinedButtonColors(contentColor = Ink, disabledContentColor = Muted),
        modifier = Modifier.fillMaxWidth().height(52.dp),
    ) {
        Text(text, style = Body.copy(color = Color.Unspecified, fontWeight = FontWeight.SemiBold, letterSpacing = 1.sp))
    }
}

@Composable
internal fun Chevron(color: Color = Muted, back: Boolean = false, down: Boolean = false, up: Boolean = false) {
    Box(
        Modifier.size(20.dp).drawBehind {
            val w = size.width; val h = size.height
            val stroke = 1.75.dp.toPx()
            val pts = when {
                down -> listOf(Offset(w * .25f, h * .38f), Offset(w * .5f, h * .62f), Offset(w * .75f, h * .38f))
                up -> listOf(Offset(w * .25f, h * .62f), Offset(w * .5f, h * .38f), Offset(w * .75f, h * .62f))
                back -> listOf(Offset(w * .62f, h * .25f), Offset(w * .38f, h * .5f), Offset(w * .62f, h * .75f))
                else -> listOf(Offset(w * .38f, h * .25f), Offset(w * .62f, h * .5f), Offset(w * .38f, h * .75f))
            }
            drawLine(color, pts[0], pts[1], stroke, StrokeCap.Round)
            drawLine(color, pts[1], pts[2], stroke, StrokeCap.Round)
        },
    )
}

@Composable
internal fun Message(text: String) {
    if (text.isNotEmpty()) Text(text, style = Body.copy(color = Muted, fontSize = 13.sp, lineHeight = 19.sp))
}

// -------------------------------------------------------------- screens

@Composable
private fun FindScreen(p: Provisioner, granted: Boolean, search: () -> Unit) {
    // The setup tour opens over this screen; back returns here.
    var tour by rememberSaveable { mutableStateOf(false) }
    if (tour) { SetupTourScreen(onClose = { tour = false }); return }
    val scanning = p.phase == Phase.Scanning
    // A streamer already reachable over Wi-Fi is listed under My streamers;
    // its Bluetooth setup has closed, so don't offer it here.
    val nearby = p.devices.filter { p.nameOf(it) !in p.remote.online }
    // Streamers on this Wi-Fi that aren't in My streamers (never set up from
    // this phone, or forgotten): offered here for pairing.
    val onNet = p.remote.online.keys.filter { n -> p.store.streamers.none { it.name == n } }.sorted()
    val none = nearby.isEmpty() && onNet.isEmpty()
    Column(
        Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 40.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(36.dp),
    ) {
        // The first screen: the company mark, moving (same scale as the streamer mark at 220 dp).
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { CompanyMark(width = 229.dp) }

        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            MyStreamers(p)

            // Shown only when a streamer is waiting for setup, which is rare.
            if (!none) Text("STREAMERS NEARBY", style = Caps, modifier = Modifier.padding(top = 16.dp))

            onNet.forEach { n ->
                Panel(Modifier.clickable { p.remote.open(n) }) {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(n, style = Body.copy(fontSize = 15.sp, fontWeight = FontWeight.Medium))
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Text("Wi-Fi", style = Body.copy(color = Muted, fontSize = 13.sp))
                            Chevron()
                        }
                    }
                }
            }

            // The setup PIN is decoded from the advert and used automatically,
            // so it isn't shown.
            nearby.forEach { d ->
                Panel(Modifier.clickable { p.connect(d) }) {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(p.nameOf(d), style = Body.copy(fontSize = 15.sp, fontWeight = FontWeight.Medium))
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Text("Bluetooth", style = Body.copy(color = Muted, fontSize = 13.sp))
                            Chevron()
                        }
                    }
                }
            }

            if (p.message.isNotEmpty() && !scanning) Message(p.message)
        }

        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (granted && !scanning && none) Text(
                "No new streamers nearby",
                style = Body.copy(color = Muted.copy(alpha = 0.6f), fontSize = 12.sp),
                textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth(),
            )

            SecondaryButton(
                when {
                    !granted -> "Allow Bluetooth and search"
                    scanning -> "Searching…"
                    nearby.isEmpty() -> "Search"
                    else -> "Search again"
                },
                enabled = !scanning,
                onClick = search,
            )
            // Quieter than Search; brass while this phone knows no streamer yet (a new owner).
            Text("SETUP TOUR", style = Caps.copy(color = if (p.store.streamers.isEmpty()) Brass else Muted),
                modifier = Modifier.align(Alignment.CenterHorizontally).clickable { tour = true }
                    .padding(horizontal = 16.dp, vertical = 10.dp))
        }
    }
}

@Composable
private fun ConnectingScreen(p: Provisioner) {
    BackHandler { p.disconnect() }
    Column(
        Modifier.fillMaxSize().padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(28.dp, Alignment.CenterVertically),
    ) {
        Logo(large = true)
        CircularProgressIndicator(color = Brass, strokeWidth = 2.dp, modifier = Modifier.size(40.dp))
        Text("Connecting to ${p.deviceName}", style = Body.copy(color = Muted))
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NetworkScreen(p: Provisioner) {
    var ssid by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var pin by rememberSaveable { mutableStateOf(p.pin) }
    var expanded by remember { mutableStateOf(false) }
    var showPassword by remember { mutableStateOf(false) }
    // The streamer's name, chosen here: it takes it before joining Wi-Fi.
    var name by rememberSaveable(p.deviceName) { mutableStateOf(p.deviceName) }
    val nameWarning = nameProblem(name, p.deviceName, p.store.streamers.map { it.name } + p.remote.online.keys)
    val busy = p.deviceStatus.startsWith("connecting")

    BackHandler { p.disconnect() }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedContainerColor = Surface, unfocusedContainerColor = Surface,
        focusedBorderColor = Brass, unfocusedBorderColor = Line,
        focusedTextColor = Ink, unfocusedTextColor = Ink, cursorColor = Brass,
    )

    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 16.dp, bottom = 24.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { p.disconnect() }, modifier = Modifier.semantics { contentDescription = "Back" }) {
                Chevron(color = Ink, back = true)
            }
            Box(Modifier.weight(1f), contentAlignment = Alignment.Center) { Logo(large = false) }
            PowerButton(p.deviceName) { p.shutdown(pin) }
        }

        Spacer(Modifier.height(24.dp))
        Panel {
            Row(
                Modifier.padding(horizontal = 16.dp, vertical = 14.dp).fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Dot(if (p.identifying) Live else Brass)
                    Text("Bluetooth link to ${p.deviceName}", style = Body.copy(fontSize = 14.sp, fontWeight = FontWeight.Medium),
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                // Identify: the streamer blinks its green light, so the person knows which box this is.
                Text(if (p.identifying) "STOP" else "IDENTIFY", style = Caps.copy(color = if (p.identifying) Live else Brass),
                    modifier = Modifier.clickable(enabled = pin.length == 6) { p.identify(pin) }
                        .padding(start = 12.dp, top = 4.dp, bottom = 4.dp))
            }
        }

        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(top = 28.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("NAME", style = Caps)
                OutlinedTextField(
                    value = name, onValueChange = { name = it.lowercase().filter { c -> !c.isWhitespace() }.take(63) },
                    singleLine = true, textStyle = Body.copy(fontSize = 16.sp),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                    shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                )
                nameWarning?.let { Text(it, style = Body.copy(color = Caution, fontSize = 13.sp)) }
            }

            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("NETWORK", style = Caps)
                ExposedDropdownMenuBox(expanded = expanded, onExpandedChange = { expanded = it }) {
                    OutlinedTextField(
                        value = ssid, onValueChange = {}, readOnly = true, singleLine = true,
                        placeholder = { Text("Choose a network", style = Body.copy(color = Muted)) },
                        textStyle = Body.copy(fontSize = 16.sp),
                        trailingIcon = { Chevron(down = true) },
                        shape = Shape, colors = fieldColors,
                        modifier = Modifier.fillMaxWidth().menuAnchor(MenuAnchorType.PrimaryNotEditable),
                    )
                    ExposedDropdownMenu(
                        expanded = expanded, onDismissRequest = { expanded = false },
                        containerColor = Surface, border = BorderStroke(1.dp, Line), shape = Shape,
                    ) {
                        if (p.networks.isEmpty()) {
                            DropdownMenuItem(text = { Text("No networks", style = Body.copy(color = Muted)) }, onClick = {}, enabled = false)
                        }
                        p.networks.forEach { n ->
                            DropdownMenuItem(
                                text = { Text(n, style = Body.copy(color = if (n == ssid) Brass else Ink)) },
                                onClick = {
                                    // The saved password for this network, or a blank field.
                                    if (n != ssid) password = p.savedPassword(n)
                                    ssid = n; expanded = false
                                },
                            )
                        }
                        DropdownMenuItem(
                            text = { Text("Refresh", style = Body.copy(color = Muted, fontSize = 13.sp)) },
                            onClick = { p.refreshNetworks(); expanded = false },
                        )
                    }
                }
            }

            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("PASSWORD", style = Caps)
                OutlinedTextField(
                    value = password, onValueChange = { password = it }, singleLine = true,
                    textStyle = Body.copy(fontSize = 16.sp),
                    visualTransformation = if (showPassword) VisualTransformation.None else PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    trailingIcon = {
                        TextButton(onClick = { showPassword = !showPassword }) {
                            Text(if (showPassword) "Hide" else "Show", style = Body.copy(color = Muted, fontSize = 13.sp, fontWeight = FontWeight.SemiBold))
                        }
                    },
                    shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                )
            }

            if (p.pin.isEmpty()) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("SETUP PIN", style = Caps)
                    OutlinedTextField(
                        value = pin, onValueChange = { pin = it.filter(Char::isDigit).take(6) }, singleLine = true,
                        textStyle = TextStyle(fontFamily = Mono, fontSize = 18.sp, letterSpacing = 4.sp, color = Ink),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                        shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                    )
                }
            }

            if (p.message.isNotEmpty()) Message(p.message)
        }

        PrimaryButton(
            if (busy) "Connecting…" else "Connect streamer",
            enabled = !busy && ssid.isNotEmpty() && password.length >= 8 && pin.length == 6 && nameWarning == null,
        ) {
            showPassword = false
            p.sendCredentials(ssid, password, pin, name)
        }
    }
}

/** Why [name] can't be a streamer's name, or null if it can: a valid hostname not used by another of [taken]. */
internal fun nameProblem(name: String, current: String, taken: Collection<String>): String? {
    val n = name.trim().lowercase()
    return when {
        !STREAMER_NAME.matches(n) -> "Letters, digits and hyphens"
        n != current && n in taken -> "$n is already in My streamers"
        else -> null
    }
}

@Composable
private fun LinkEnd(label: String, name: String, modifier: Modifier) {
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(label, style = Caps)
        Box(
            Modifier.fillMaxWidth().background(Surface, Shape).border(1.dp, Line, Shape).padding(horizontal = 10.dp, vertical = 16.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                name, maxLines = 2, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center,
                style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold),
            )
        }
    }
}

/** Streamer → network, drawn as two plates joined by a brass link. */
@Composable
private fun LinkGraphic(streamer: String, network: String) {
    Row(
        Modifier.fillMaxWidth().semantics(mergeDescendants = true) { contentDescription = "$streamer connected to $network" },
        verticalAlignment = Alignment.Bottom,
    ) {
        LinkEnd("STREAMER", streamer, Modifier.weight(1f))
        Box(
            Modifier.width(56.dp).height(56.dp).drawBehind {
                val y = size.height / 2
                val stroke = 2.dp.toPx()
                val r = 3.5.dp.toPx()
                drawLine(Brass, Offset(r, y), Offset(size.width - 6.dp.toPx(), y), stroke, StrokeCap.Round)
                drawCircle(Brass, r, Offset(r, y))
                val tip = Offset(size.width - 2.dp.toPx(), y)
                drawLine(Brass, tip, Offset(tip.x - 7.dp.toPx(), y - 6.dp.toPx()), stroke, StrokeCap.Round)
                drawLine(Brass, tip, Offset(tip.x - 7.dp.toPx(), y + 6.dp.toPx()), stroke, StrokeCap.Round)
            },
        )
        LinkEnd("NETWORK", network, Modifier.weight(1f))
    }
}

@Composable
private fun DoneScreen(p: Provisioner) {
    val ssid = p.joinedSsid.orEmpty()
    BackHandler { p.reset() }
    Column(
        Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 40.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(40.dp),
    ) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Logo(large = true, subtitle = false) }

        Column(
            Modifier.weight(1f).fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(24.dp, Alignment.CenterVertically),
        ) {
            Box(
                Modifier.size(112.dp).border(2.dp, Brass, CircleShape).drawBehind {
                    val w = size.width; val h = size.height
                    val stroke = Stroke(width = 2.5.dp.toPx(), cap = StrokeCap.Round)
                    drawLine(Brass, Offset(w * .32f, h * .52f), Offset(w * .45f, h * .65f), stroke.width, StrokeCap.Round)
                    drawLine(Brass, Offset(w * .45f, h * .65f), Offset(w * .70f, h * .38f), stroke.width, StrokeCap.Round)
                }.semantics { contentDescription = "Connected" },
            )
            Text("${p.deviceName} connected", style = Body.copy(fontSize = 24.sp, fontWeight = FontWeight.SemiBold))
            LinkGraphic(p.deviceName, ssid.ifEmpty { "Wi-Fi" })
        }

        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (ssid.isNotEmpty()) {
                val ctx = LocalContext.current
                SecondaryButton("Join $ssid on this phone") { joinOnPhone(ctx, p, ssid) }
            }
            if (p.linked) {
                var confirm by remember { mutableStateOf(false) }
                SecondaryButton("Shutdown") { confirm = true }
                if (confirm) ConfirmShutdown(p.deviceName, onDismiss = { confirm = false }) {
                    confirm = false; p.shutdown()
                }
            }
            SecondaryButton("Done") { p.reset() }
        }
    }
}

/** Suggests the network to Android and opens the Wi-Fi panel; apps can't switch Wi-Fi themselves. */
private fun joinOnPhone(ctx: android.content.Context, p: Provisioner, ssid: String) {
    p.suggestNetwork(ssid)
    ctx.startActivity(Intent(Settings.Panel.ACTION_WIFI))
}

/** Streamers set up or paired from this phone that aren't in setup mode right now. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun MyStreamers(p: Provisioner) {
    val online = p.remote.online
    val nearby = p.devices.filter { p.nameOf(it) !in online }.map { it.address }.toSet()
    val known = p.store.streamers.filter { it.address !in nearby }
    val mine = known
    if (mine.isEmpty()) return
    val ctx = LocalContext.current
    var forget by remember { mutableStateOf<Streamer?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("MY STREAMERS", style = Caps)
        Panel {
            Column {
                mine.forEachIndexed { i, s ->
                    if (i > 0) Box(Modifier.fillMaxWidth().height(1.dp).background(Line))
                    Row(
                        Modifier.fillMaxWidth()
                            .combinedClickable(
                                onClick = {
                                    if (s.name in online) p.remote.open(s.name)
                                    else s.ssid?.let { joinOnPhone(ctx, p, it) }
                                },
                                onLongClick = { forget = s },
                            )
                            .padding(horizontal = 16.dp, vertical = 14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            NoteMark(markKind(online[s.name]?.status?.optString("output")?.ifEmpty { null } ?: s.output), s.name in online)
                            Text(s.name, style = Body.copy(fontSize = 15.sp, fontWeight = FontWeight.Medium))
                        }
                        Text(online[s.name]?.network?.ifEmpty { null } ?: s.ssid ?: "—", style = Body.copy(color = Muted, fontSize = 13.sp),
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
    }
    forget?.let { s ->
        AlertDialog(
            onDismissRequest = { forget = null },
            containerColor = Surface, shape = Shape,
            title = { Text("Forget ${s.name}?", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            confirmButton = {
                TextButton(onClick = { p.remote.unpair(s.name) { p.store.forget(s.address) }; forget = null }) { Text("FORGET", style = Caps.copy(color = Brass)) }
            },
            dismissButton = { TextButton(onClick = { forget = null }) { Text("CANCEL", style = Caps) } },
        )
    }
}

/** Controls for a streamer that is on the local network. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ControlScreen(p: Provisioner, name: String) {
    // The user guide opens over this page; back returns here.
    var guide by rememberSaveable { mutableStateOf(false) }
    if (guide) { GuideScreen(onClose = { guide = false }); return }
    val r = p.remote
    val o = r.online[name]
    val ctx = LocalContext.current
    var code by rememberSaveable { mutableStateOf("") }
    var useCode by rememberSaveable { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    var wifiOpen by rememberSaveable { mutableStateOf(false) }
    var newSsid by rememberSaveable { mutableStateOf("") }
    var newPassword by rememberSaveable { mutableStateOf("") }
    var ssidMenu by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<Phone?>(null) }
    var renaming by rememberSaveable { mutableStateOf(false) }
    var addingLibrary by rememberSaveable { mutableStateOf(false) }
    var resetOpen by rememberSaveable { mutableStateOf(false) }
    val close = { r.selected = null; code = ""; wifiOpen = false }
    if (resetOpen && o?.paired == true) { ResetScreen(p, name, onClose = { resetOpen = false }); return }
    BackHandler { close() }

    androidx.compose.runtime.LaunchedEffect(name, o?.paired) {
        if (o?.paired == true) { r.refresh(name); r.loadPhones(name); r.loadQobuz(name); r.loadUpdates(name); r.loadLibraries(name); r.loadVolume(name) }
    }
    // Keep the status live while this page is open (e.g. services coming
    // back after a restart).
    val online = o != null
    androidx.compose.runtime.LaunchedEffect(name, online) {
        while (online) {
            kotlinx.coroutines.delay(4_000)
            if (r.online[name]?.paired == true) {
                r.refresh(name)
                // The sign-in can change elsewhere (web settings): keep the rows current.
                r.loadQobuz(name); r.loadUpdates(name, reset = false); r.loadVolume(name, reset = false)
            }
        }
    }

    // Live network graph: the streamer samples only while it's shown here
    // (Show tapped, page open, app on screen); one fetch a second.
    var showNet by rememberSaveable { mutableStateOf(false) }
    val netOn = o?.paired == true && showNet && r.foreground
    androidx.compose.runtime.LaunchedEffect(name, netOn) {
        r.resetNet()
        if (!netOn) return@LaunchedEffect
        try {
            r.startNet(name)
            while (true) {
                r.pollNet(name)
                kotlinx.coroutines.delay(1_000)
            }
        } finally {
            r.stopNet(name)
        }
    }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedContainerColor = Surface, unfocusedContainerColor = Surface,
        focusedBorderColor = Brass, unfocusedBorderColor = Line,
        focusedTextColor = Ink, unfocusedTextColor = Ink, cursorColor = Brass,
    )

    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 16.dp, bottom = 24.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = close, modifier = Modifier.semantics { contentDescription = "Back" }) {
                Chevron(color = Ink, back = true)
            }
            Box(Modifier.weight(1f), contentAlignment = Alignment.Center) { Logo(large = false, title = " ", kind = markKind(o?.status?.optString("output"))) }
            PowerButton(name, on = o?.paired == true && r.powerAction[name] == null) { r.command(name, "shutdown") }
        }

        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(top = 28.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
        ) {
            val st = o?.status
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(name, style = Body.copy(fontSize = 22.sp, fontWeight = FontWeight.SemiBold), modifier = Modifier.weight(1f),
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (o?.paired == true) {
                    // Blinking: as the streamer reports it (another phone may have started it), or as this phone asked.
                    val now = System.currentTimeMillis()
                    val blinking = (st?.optLong("identify") ?: 0L) * 1000 > now || (r.identifying[name] ?: 0L) > now
                    Text(if (blinking) "STOP" else "IDENTIFY", style = Caps.copy(color = Brass),
                        modifier = Modifier.clickable(enabled = !r.busy) { r.identify(name, !blinking) }.padding(8.dp))
                    Text("RENAME", style = Caps.copy(color = Brass),
                        modifier = Modifier.clickable(enabled = !r.busy) { renaming = true }.padding(8.dp))
                }
            }

            // Status
            Panel {
                Column {
                    InfoRow(
                        if (o != null) "Online" else "Offline", o?.network.orEmpty(),
                        dot = if (o != null) Live else LineStrong,
                    )
                    if (st != null) {
                        val addr = st.optJSONObject("addresses")
                        addr?.keys()?.forEach { k -> Divider(); InfoRow(k, addr.optString(k), mono = true) }
                        st.optDouble("temperature").takeIf { !it.isNaN() }?.let { Divider(); InfoRow("Temperature", "%.0f °C".format(it), hint = Hints.temperature(it)) }
                        st.optJSONObject("power")?.let { pw ->
                            val low = pw.optBoolean("undervoltage_now") || pw.optBoolean("undervoltage_since_boot")
                            Divider(); InfoRow("Power", if (low) "Undervoltage" else "OK", hint = Hints.power(low))
                        }
                        st.optJSONObject("disk")?.let { d ->
                            val gb = d.optInt("free_mb") / 1024.0
                            Divider(); InfoRow("Disk free", "%.1f GB".format(gb), hint = Hints.diskFree(gb))
                        }
                        // The streamer's MucStream bundle (VERSION as installed), against this
                        // app's own version: one number for both, so an older streamer needs an upgrade.
                        val bundle = st.optString("version")
                        val app = runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull().orEmpty()
                        val behind = bundle.isEmpty() || (app.isNotEmpty() && olderVersion(bundle, app))
                        Divider(); InfoRow("Software", if (behind) "${bundle.ifEmpty { "before 1.7" }} · app $app" else bundle, warn = behind)
                    }
                }
            }

            if (o?.paired == false) {
                if (!useCode) {
                    Text("Restart the streamer, then pair within 3 minutes.", style = Body.copy(color = Muted, fontSize = 14.sp))
                    Text("Use a code instead", style = Body.copy(color = Muted, fontSize = 13.sp),
                        modifier = Modifier.clickable { useCode = true })
                } else Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("PAIRING CODE", style = Caps)
                    OutlinedTextField(
                        value = code, onValueChange = { code = it.filter(Char::isDigit).take(6) }, singleLine = true,
                        placeholder = { Text("code from a paired phone", style = TextStyle(fontFamily = Mono, fontSize = 14.sp, color = Muted)) },
                        textStyle = TextStyle(fontFamily = Mono, fontSize = 18.sp, letterSpacing = 4.sp, color = Ink),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                        shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                    )
                }
            }

            if (o?.paired == true) {
                NetworkSection(r.net, r.audio, r.other, showNet) { showNet = !showNet }

                // Music services
                val svc = st?.optJSONObject("services")
                if (svc != null && svc.length() > 0) Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("SERVICES", style = Caps)
                    Panel {
                        Column {
                            svc.keys().asSequence().toList().forEachIndexed { i, k ->
                                if (i > 0) Divider()
                                val state = svc.optString(k)
                                Row(
                                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                        Box(Modifier.size(8.dp).background(if (state == "active") Live else LogoRed, CircleShape))
                                        Text(k, style = Body.copy(fontSize = 14.sp))
                                    }
                                    TextButton(onClick = { r.restartService(name, k) }, enabled = !r.busy) {
                                        Text("RESTART", style = Caps)
                                    }
                                }
                            }
                        }
                    }
                }

                // The optional volume control: off, mpd has no volume stage. Its slider is on the player's Now page.
                r.volume?.let { v ->
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("VOLUME CONTROL", style = Caps)
                        Switch(
                            checked = v.enabled, onCheckedChange = { r.setVolumeControl(name, it) }, enabled = !r.busy,
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = Ground, checkedTrackColor = Brass, checkedBorderColor = Brass,
                                uncheckedThumbColor = Muted, uncheckedTrackColor = Surface, uncheckedBorderColor = LineStrong,
                            ),
                            modifier = Modifier.semantics { contentDescription = "Volume control" },
                        )
                    }
                }

                // Wi-Fi
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("WI-FI", style = Caps)
                        if (!wifiOpen) Text("CHANGE", style = Caps.copy(color = Brass),
                            modifier = Modifier.clickable { wifiOpen = true; r.loadNetworks(name) })
                    }
                    if (wifiOpen) {
                        ExposedDropdownMenuBox(expanded = ssidMenu, onExpandedChange = { ssidMenu = it }) {
                            OutlinedTextField(
                                value = newSsid, onValueChange = {}, readOnly = true, singleLine = true,
                                placeholder = { Text("Choose a network", style = Body.copy(color = Muted)) },
                                textStyle = Body.copy(fontSize = 16.sp), trailingIcon = { Chevron(down = true) },
                                shape = Shape, colors = fieldColors,
                                modifier = Modifier.fillMaxWidth().menuAnchor(MenuAnchorType.PrimaryNotEditable),
                            )
                            ExposedDropdownMenu(
                                expanded = ssidMenu, onDismissRequest = { ssidMenu = false },
                                containerColor = Surface, border = BorderStroke(1.dp, Line), shape = Shape,
                            ) {
                                r.networks.forEach { n ->
                                    DropdownMenuItem(
                                        text = { Text(n, style = Body.copy(color = if (n == newSsid) Brass else Ink)) },
                                        onClick = {
                                            if (n != newSsid) newPassword = p.savedPassword(n)
                                            newSsid = n; ssidMenu = false
                                        },
                                    )
                                }
                            }
                        }
                        OutlinedTextField(
                            value = newPassword, onValueChange = { newPassword = it }, singleLine = true,
                            placeholder = { Text("Password", style = Body.copy(color = Muted)) },
                            textStyle = Body.copy(fontSize = 16.sp),
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                            shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                        )
                        PrimaryButton("Switch network", enabled = !r.busy && newSsid.isNotEmpty() && newPassword.length >= 8) {
                            r.setWifi(name, newSsid, newPassword); wifiOpen = false; newPassword = ""
                        }
                    }
                }

                // Qobuz, only in a build that asks for it (MUCSTREAMER_QOBUZ, BUILDING.md): signing in happens on Qobuz's own page, which hands the login to the streamer.
                if (BuildConfig.QOBUZ) r.qobuzSignedIn?.let { signedIn ->
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Text("QOBUZ", style = Caps)
                            if (signedIn) Text("SIGN OUT", style = Caps,
                                modifier = Modifier.clickable(enabled = !r.busy) { r.signOutQobuz(name) })
                            // Always offered when signed out; without a link it says why.
                            else Text("SIGN IN", style = Caps.copy(color = Brass),
                                modifier = Modifier.clickable {
                                    if (r.qobuzLink.isEmpty()) r.qobuzSignInUnavailable(name)
                                    else runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(r.qobuzLink))) }
                                })
                        }
                        if (signedIn) Panel { InfoRow("Signed in", "", dot = Live) }
                        else Text(QOBUZ_UNOFFICIAL, style = Body.copy(fontSize = 12.sp, color = Muted))
                    }
                }

                // Software updates. The dot blinks brass while updating and is red after a failed run; otherwise it is
                // how much is waiting: green none, grey routine, brass security, red security waiting over 30 days. Window, schedule and auto-restart: web settings.
                r.updates?.let { u ->
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Text("UPDATES", style = Caps)
                            if (!u.running) Text("UPDATE NOW", style = Caps.copy(color = Brass),
                                modifier = Modifier.clickable(enabled = !r.busy) { r.updateNow(name) })
                        }
                        Panel { InfoRow(u.summary, "", blink = u.dot == "updating", dot = when (u.dot) {
                            "updating", "security" -> Brass; "routine" -> Muted; "failed", "overdue" -> LogoRed; else -> Live }) }
                        Row(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                            UpdateStatus.MODES.forEach { (mode, label) ->
                                Text(label.uppercase(), style = if (mode == u.mode) Caps.copy(color = Ink) else Caps,
                                    modifier = Modifier.clickable(enabled = !r.busy && mode != u.mode) { r.setUpdateMode(name, mode) })
                            }
                        }
                    }
                }

                // Media servers the streamer was given by address (ones it finds by itself need nothing).
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically) {
                        Text("LIBRARIES", style = Caps)
                        TextButton(onClick = { addingLibrary = true }, enabled = !r.busy) { Text("ADD", style = Caps.copy(color = Brass)) }
                    }
                    if (r.libraries.isNotEmpty()) Panel {
                        Column {
                            r.libraries.forEachIndexed { i, lib ->
                                if (i > 0) Divider()
                                Row(
                                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                        Box(Modifier.size(8.dp).background(if (lib.offline) LineStrong else Live, CircleShape))
                                        Text(lib.name, style = Body.copy(fontSize = 14.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    }
                                    TextButton(onClick = { r.removeLibrary(name, lib.location) }, enabled = !r.busy) { Text("REMOVE", style = Caps) }
                                }
                            }
                        }
                    }
                }

                // Phones
                if (r.phones.isNotEmpty()) Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically) {
                        Text("PHONES", style = Caps)
                        TextButton(onClick = { r.makePairCode(name) }, enabled = !r.busy) { Text("ADD", style = Caps.copy(color = Brass)) }
                    }
                    Panel {
                        Column {
                            r.phones.forEachIndexed { i, ph ->
                                if (i > 0) Divider()
                                Row(
                                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(ph.name + when { ph.you -> "  ·  this phone"; ph.browser -> "  ·  browser"; else -> "" },
                                        style = Body.copy(fontSize = 14.sp))
                                    TextButton(onClick = { removing = ph }) { Text("REMOVE", style = Caps) }
                                }
                            }
                        }
                    }
                }
            }
            Message(r.messageFor(name))
        }

        when {
            o == null -> SecondaryButton("Done") { close() }
            o.paired == false -> PrimaryButton("Pair", enabled = !r.busy && (code.isEmpty() || code.length == 6)) { r.pair(name, code) }
            o.paired == true -> Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                val act = r.powerAction[name]
                SecondaryButton(if (act == "reboot") "Restarting $name…" else "Restart $name",
                    enabled = !r.busy && act == null) { r.command(name, "reboot") }
                SecondaryButton(if (act == "shutdown") "Shutting down $name…" else "Shutdown $name",
                    enabled = !r.busy && act == null) { confirm = true }
            }
            else -> {}
        }
        Row(Modifier.align(Alignment.CenterHorizontally)) {
            Text("GUIDE", style = Caps, modifier = Modifier.clickable { guide = true }.padding(horizontal = 16.dp, vertical = 14.dp))
            if (o?.paired == true) Text("FACTORY RESET", style = Caps.copy(color = LogoRed),
                modifier = Modifier.clickable(enabled = !r.busy) { resetOpen = true }.padding(horizontal = 16.dp, vertical = 14.dp))
        }
    }

    if (renaming) {
        var newName by rememberSaveable { mutableStateOf(name) }
        val taken = p.store.streamers.map { it.name } + r.online.keys
        val problem = if (newName == name) null else nameProblem(newName, name, taken)
        AlertDialog(
            onDismissRequest = { renaming = false },
            containerColor = Surface, shape = Shape,
            title = { Text("Rename $name", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = newName, onValueChange = { newName = it.lowercase().filterNot(Char::isWhitespace).take(63) },
                        singleLine = true, textStyle = Body.copy(fontSize = 16.sp),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                        shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                    )
                    problem?.let { Text(it, style = Body.copy(color = Caution, fontSize = 13.sp)) }
                }
            },
            confirmButton = {
                TextButton(onClick = { r.rename(name, newName.trim()); renaming = false },
                    enabled = problem == null && newName != name && !r.busy) { Text("RENAME", style = Caps.copy(color = Brass)) }
            },
            dismissButton = { TextButton(onClick = { renaming = false }) { Text("CANCEL", style = Caps) } },
        )
    }

    if (addingLibrary) {
        var host by rememberSaveable { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { addingLibrary = false },
            containerColor = Surface, shape = Shape,
            title = { Text("Add a library", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            text = {
                OutlinedTextField(
                    value = host, onValueChange = { host = it.trim() }, singleLine = true,
                    placeholder = { Text("Address of the media server", style = Body.copy(color = Muted)) },
                    textStyle = TextStyle(fontFamily = Mono, fontSize = 15.sp, color = Ink),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                    shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                TextButton(onClick = { r.addLibrary(name, host); addingLibrary = false },
                    enabled = host.isNotEmpty() && !r.busy) { Text("ADD", style = Caps.copy(color = Brass)) }
            },
            dismissButton = { TextButton(onClick = { addingLibrary = false }) { Text("CANCEL", style = Caps) } },
        )
    }

    // A factory reset asked for in the web settings: the PIN to type there, or DENY.
    var dismissedResets by remember { mutableStateOf(setOf<String>()) }
    ResetAsk.parse(o?.status)?.takeIf { it.pin !in dismissedResets }?.let { a ->
        AlertDialog(
            onDismissRequest = { dismissedResets = dismissedResets + a.pin },
            containerColor = Surface, shape = Shape,
            title = { Text("Factory reset $name?", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(a.pin, style = TextStyle(fontFamily = Mono, fontSize = 32.sp, letterSpacing = 4.sp, color = LogoRed))
                    Text(listOf(a.browser, a.address).filter { it.isNotEmpty() }.joinToString("  ·  "),
                        style = Body.copy(color = Muted, fontSize = 14.sp))
                }
            },
            confirmButton = { TextButton(onClick = { dismissedResets = dismissedResets + a.pin }) { Text("DONE", style = Caps) } },
            dismissButton = {
                TextButton(onClick = { r.denyReset(name); dismissedResets = dismissedResets + a.pin }) { Text("DENY", style = Caps.copy(color = Brass)) }
            },
        )
    }

    if (confirm) ConfirmShutdown(name, onDismiss = { confirm = false }) {
        confirm = false; r.command(name, "shutdown")
    }

    r.pairCode?.let { c ->
        AlertDialog(
            onDismissRequest = { r.pairCode = null },
            containerColor = Surface, shape = Shape,
            title = { Text("Pairing code", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(c, style = TextStyle(fontFamily = Mono, fontSize = 32.sp, letterSpacing = 4.sp, color = Ink))
                    Text("Enter it on the new phone within 5 minutes.", style = Body.copy(color = Muted, fontSize = 14.sp))
                }
            },
            confirmButton = { TextButton(onClick = { r.pairCode = null }) { Text("DONE", style = Caps) } },
        )
    }

    // A browser asking to sign in to the web settings: show its PIN until it's used, expires or is dismissed.
    var dismissedPins by remember { mutableStateOf(setOf<String>()) }
    SignIn.parse(o?.status).firstOrNull { it.pin !in dismissedPins }?.let { s ->
        AlertDialog(
            onDismissRequest = { dismissedPins = dismissedPins + s.pin },
            containerColor = Surface, shape = Shape,
            title = { Text("Browser sign-in", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(s.pin, style = TextStyle(fontFamily = Mono, fontSize = 32.sp, letterSpacing = 4.sp, color = Ink))
                    Text(listOf(s.browser, s.address).filter { it.isNotEmpty() }.joinToString("  ·  "),
                        style = Body.copy(color = Muted, fontSize = 14.sp))
                }
            },
            confirmButton = { TextButton(onClick = { dismissedPins = dismissedPins + s.pin }) { Text("DONE", style = Caps) } },
        )
    }
    // A browser that signed in shows up in the list.
    val waiting = SignIn.parse(o?.status).size
    androidx.compose.runtime.LaunchedEffect(name, waiting) { if (o?.paired == true) r.loadPhones(name) }

    removing?.let { ph ->
        AlertDialog(
            onDismissRequest = { removing = null },
            containerColor = Surface, shape = Shape,
            title = { Text("Remove ${ph.name}?", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            confirmButton = {
                TextButton(onClick = { r.removePhone(name, ph); removing = null }) { Text("REMOVE", style = Caps.copy(color = Brass)) }
            },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("CANCEL", style = Caps) } },
        )
    }
}

@Composable
internal fun Divider() = Box(Modifier.fillMaxWidth().height(1.dp).background(Line))

/** True if version [a] ("1.25") is older than [b] ("1.26"); non-numeric parts count as 0. */
// Versions are 1.28 (two-part), 1.29.0 (tag v1.29.0) or 1.29.0+git3.gabc1234 (3 commits after it): compare
// major, minor, patch, then commits after the tag; 1.28 equals 1.28.0.
private val VERSION_RE = Regex("""^(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\+git(\d+)\.g[0-9a-f]+)?""")

private fun versionParts(v: String): List<Int> =
    VERSION_RE.find(v)?.groupValues?.drop(1)?.map { it.ifEmpty { "0" }.toInt() } ?: listOf(0, 0, 0, 0)

internal fun olderVersion(a: String, b: String): Boolean {
    val x = versionParts(a)
    val y = versionParts(b)
    for (i in x.indices) {
        if (x[i] != y[i]) return x[i] < y[i]
    }
    return false
}

@Composable
private fun InfoRow(label: String, value: String, dot: Color? = null, mono: Boolean = false, warn: Boolean = false, blink: Boolean = false,
    hint: Int? = null) {   // hint: how the figure stands (Hints)
    val fade = if (blink) rememberInfiniteTransition(label = "blink").animateFloat(1f, 0.15f,
        infiniteRepeatable(tween(600, easing = LinearEasing), androidx.compose.animation.core.RepeatMode.Reverse), label = "blink").value else 1f
    Row(
        Modifier.padding(horizontal = 16.dp, vertical = 14.dp).fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            if (dot != null) Box(Modifier.size(8.dp).background(dot.copy(alpha = dot.alpha * fade), CircleShape))
            Text(label, style = Body.copy(fontSize = 14.sp, fontWeight = if (dot != null) FontWeight.Medium else FontWeight.Normal,
                color = if (dot != null) Ink else Muted))
        }
        Text(value, style = if (mono) TextStyle(fontFamily = Mono, fontSize = 13.sp, color = Ink)
            else Body.copy(fontSize = 13.sp, color = if (warn) LogoRed else hint?.let(Hints::colour) ?: Ink),
            maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun PowerButton(name: String, on: Boolean = true, onConfirm: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    IconButton(onClick = { confirm = true }, enabled = on, modifier = Modifier.semantics { contentDescription = "Shutdown" }) {
        PowerIcon(color = if (on) Live else LineStrong)
    }
    if (confirm) ConfirmShutdown(name, onDismiss = { confirm = false }) { confirm = false; onConfirm() }
}

@Composable
private fun PowerIcon(color: Color = Muted, modifier: Modifier = Modifier.size(20.dp)) {
    Box(
        modifier.drawBehind {
            val w = size.width; val h = size.height
            val stroke = 1.75.dp.toPx()
            drawArc(
                color, startAngle = -50f, sweepAngle = 280f, useCenter = false,
                topLeft = Offset(w * .18f, h * .2f), size = Size(w * .64f, h * .64f),
                style = Stroke(width = stroke, cap = StrokeCap.Round),
            )
            drawLine(color, Offset(w * .5f, h * .1f), Offset(w * .5f, h * .48f), stroke, StrokeCap.Round)
        },
    )
}

@Composable
private fun ConfirmShutdown(name: String, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Surface, shape = Shape,
        title = { Text("Shutdown $name?", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
        confirmButton = {
            TextButton(onClick = onConfirm) { Text("SHUTDOWN", style = Caps.copy(color = Brass)) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("CANCEL", style = Caps) }
        },
    )
}

/** What a factory reset clears and keeps (the same lists as the web settings). */
private val RESET_CLEARS = listOfNotNull(
    "Phones, browsers and their keys", "Wi-Fi", "Qobuz sign-in".takeIf { BuildConfig.QOBUZ }, "Libraries added by address",
    "Settings and update choices", "Name (back to mucstreamer)", "SSH keys",
)
private val RESET_KEEPS = listOf("Installed software", "Country and time zone", "Sound card", "Ethernet")

@Composable
private fun ResetScreen(p: Provisioner, name: String, onClose: () -> Unit) {
    val r = p.remote
    var typed by rememberSaveable { mutableStateOf("") }
    BackHandler { onClose() }
    androidx.compose.runtime.LaunchedEffect(name) { r.clearMessage(name) }
    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedContainerColor = Surface, unfocusedContainerColor = Surface,
        focusedBorderColor = LogoRed, unfocusedBorderColor = Line,
        focusedTextColor = Ink, unfocusedTextColor = Ink, cursorColor = LogoRed,
    )
    Column(Modifier.fillMaxSize().imePadding().padding(horizontal = 24.dp).padding(top = 16.dp, bottom = 24.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose, modifier = Modifier.semantics { contentDescription = "Back" }) {
                Chevron(color = Ink, back = true)
            }
        }
        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(top = 12.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            Text("Factory reset $name", style = Body.copy(fontSize = 22.sp, fontWeight = FontWeight.SemiBold))
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("CLEARS", style = Caps)
                Panel { Column { RESET_CLEARS.forEachIndexed { i, t -> if (i > 0) Divider(); InfoRow(t, "", dot = LogoRed) } } }
            }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("KEEPS", style = Caps)
                Panel { Column { RESET_KEEPS.forEachIndexed { i, t -> if (i > 0) Divider(); InfoRow(t, "", dot = Live) } } }
            }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                // The name as it is (Caps would show it in capitals); typing it in either case is fine.
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("TYPE", style = Caps)
                    Text(name, style = TextStyle(fontFamily = Mono, fontSize = 14.sp, color = Ink))
                }
                OutlinedTextField(
                    value = typed, onValueChange = { typed = it.trim() }, singleLine = true,
                    textStyle = TextStyle(fontFamily = Mono, fontSize = 16.sp, color = Ink),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                    shape = Shape, colors = fieldColors, modifier = Modifier.fillMaxWidth(),
                )
            }
            Message(r.messageFor(name))
        }
        val match = typed.equals(name, ignoreCase = true)
        Button(
            onClick = { r.factoryReset(name, name) }, enabled = match && !r.busy,
            modifier = Modifier.fillMaxWidth().height(52.dp), shape = Shape,
            colors = ButtonDefaults.buttonColors(containerColor = LogoRed, contentColor = Ink,
                disabledContainerColor = Surface, disabledContentColor = Muted),
        ) { Text("Reset $name", style = Body.copy(fontWeight = FontWeight.SemiBold, color = if (match) Ink else Muted)) }
    }
}

@Composable
private fun ResettingScreen(p: Provisioner, name: String) {
    val done = { p.remote.resetting = null }
    BackHandler { done() }
    Column(
        Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 40.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(40.dp),
    ) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Logo(large = true, subtitle = false) }
        Column(
            Modifier.weight(1f).fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(24.dp, Alignment.CenterVertically),
        ) {
            CircularProgressIndicator(color = LogoRed, strokeWidth = 2.dp, modifier = Modifier.size(56.dp))
            Text("Resetting $name", style = Body.copy(fontSize = 24.sp, fontWeight = FontWeight.SemiBold))
            Text("It comes back as New streamer under Streamers nearby, ready for setup.", style = Body.copy(color = Muted, fontSize = 14.sp), textAlign = TextAlign.Center)
        }
        SecondaryButton("Done") { done() }
    }
}

@Composable
private fun ShutdownScreen(p: Provisioner) {
    BackHandler { p.reset() }
    Column(
        Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 40.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(40.dp),
    ) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Logo(large = true, subtitle = false) }
        Column(
            Modifier.weight(1f).fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(24.dp, Alignment.CenterVertically),
        ) {
            Box(Modifier.size(112.dp).border(2.dp, LineStrong, CircleShape), contentAlignment = Alignment.Center) {
                PowerIcon(color = Muted, modifier = Modifier.size(44.dp))
            }
            Text("${p.deviceName} shut down", style = Body.copy(fontSize = 24.sp, fontWeight = FontWeight.SemiBold))
        }
        SecondaryButton("Done") { p.reset() }
    }
}
