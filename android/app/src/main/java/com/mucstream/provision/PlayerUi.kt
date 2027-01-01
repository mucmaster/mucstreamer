package com.mucstream.provision

import androidx.activity.compose.BackHandler
import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import kotlin.math.abs
import kotlin.math.roundToInt
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private enum class Tab(val label: String) { Now("NOW"), Library("LIBRARY"), Queue("QUEUE") }

internal val Thumb = RoundedCornerShape(4.dp)
/** Menus sit a step above the page, outlined in brass, so they don't sink into it. */
internal val MenuGround = Color(0xFF26262B)

/** Now playing, library and queue for one streamer. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PlayerScreen(p: Provisioner, name: String, onStatus: () -> Unit, onClose: () -> Unit) {
    val r = p.remote
    val music = remember(name) { Music(r, name) }
    DisposableEffect(music) { onDispose { music.close() } }
    var tab by rememberSaveable { mutableStateOf(Tab.Now) }

    // (Re)load once the streamer is reachable: after a restore it isn't found yet.
    val reachable = r.online[name] != null
    // Keep trying while the player or the libraries are missing (e.g. the streamer's
    // music services restarting), so the Library fills in again by itself.
    val active = reachable && r.foreground
    LaunchedEffect(music, active) {
        while (active) {
            if (music.renderer == null || music.libraries.isEmpty()) music.load(fresh = music.loaded)
            delay(5_000)
        }
    }
    // Another phone or a browser may have changed the favorites meanwhile.
    LaunchedEffect(music, active, tab) { if (active) music.favorites.load() }

    // Status once a second while the player is on screen.
    val polling = r.foreground && music.renderer != null
    LaunchedEffect(music, polling) {
        while (polling) {
            music.poll()
            delay(1_000)
        }
    }

    // Dropbox links last four hours: while the player is open, renew queued ones before they run out.
    val dropboxOn = r.foreground && p.dropbox.signedIn && music.renderer != null
    LaunchedEffect(music, dropboxOn) {
        while (dropboxOn) {
            if (music.queue.any { DbParse.pathOf(it.entry) != null }) music.renewLinks(p.dropbox::stale, p.dropbox::prepare)
            delay(10 * 60_000L)
        }
    }

    // Moving to another streamer: offered while the queue is playing (not another app) and another is online.
    val targets = r.pairedOnline(name)
    val services = music.queueServices
    // Whether the receiver can play the queue's services. Asked ahead of the swipe, and again at it.
    val others = targets.map { it.name }
    LaunchedEffect(others, services, active) { if (services.isNotEmpty() && active) Addon.check(r, others, services) }
    val ui = rememberCoroutineScope()
    val move = if (music.movable && targets.isNotEmpty()) MoveView(
        targets.map { MoveTarget(it.name, markKind(it.status?.optString("output")),
            // Only the current track holds a streamer back: the others it can't play stay behind.
            music.currentService?.let { s -> Addon.whyNot(it.name, s) }) },
        open = { if (services.isNotEmpty()) ui.launch { Addon.check(r, others, services) } },
        go = { to, failed -> music.moveTo(to, started = { r.player = to }, failed = failed) },
    ) else null

    // Arrived here by a move: which side the cover comes in from, and the name shown in place of the tabs for a moment.
    val arrived = remember(name) { Move.takeArrival() }
    var showName by remember(name) { mutableStateOf(arrived != 0) }
    LaunchedEffect(name) { if (showName) { delay(2_500); showName = false } }

    // Library navigation lives here so switching tabs keeps your place.
    val nav = remember(name) { LibraryNav() }

    // Played Today on screen: the streamer notes a track as it starts. Look then, soon after, and now and
    // then for a new day.
    val watched = active && tab == Tab.Library && nav.played
    LaunchedEffect(music, watched, music.current?.id) {
        var wait = 2_000L
        while (watched) {
            music.favorites.load()
            delay(wait)
            wait = 20_000L
        }
    }
    BackHandler {
        when {
            tab == Tab.Library && nav.back() -> {}
            tab != Tab.Now -> tab = Tab.Now
            else -> onClose()
        }
    }

    Column(Modifier.fillMaxSize().padding(top = 12.dp)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(40.dp).clickable(onClick = onClose).semantics { contentDescription = "Back" },
                contentAlignment = Alignment.Center) { Chevron(color = Ink, back = true) }
            Crossfade(showName, Modifier.weight(1f), animationSpec = tween(500), label = "header") { named ->
              if (named) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center) {
                Text(name.uppercase(), style = Caps.copy(color = Brass), modifier = Modifier.padding(vertical = 12.dp))
              } else Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center) {
                Tab.entries.forEach { t ->
                    Text(t.label, style = Caps.copy(color = if (t == tab) Brass else Muted),
                        // Held, LIBRARY opens at its first page, wherever it was left.
                        modifier = Modifier.combinedClickable(
                            onLongClickLabel = if (t == Tab.Library) "Open at the first page" else null,
                            onLongClick = if (t == Tab.Library) { { nav.home(); tab = t } } else null,
                            onClick = { tab = t }).padding(horizontal = 10.dp, vertical = 12.dp))
                }
              }
            }
            Box(Modifier.size(40.dp).clickable(onClick = onStatus).semantics { contentDescription = "Streamer" },
                contentAlignment = Alignment.Center) { StreamerMark(music.playing, markKind(r.online[name]?.status?.optString("output"))) }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when (tab) {
                Tab.Now -> key(name) { NowPlaying(musicView(music, r.foreground) { tab = Tab.Library }, name, move, arrived) }
                Tab.Library -> Library(music, p.dropbox, nav)
                Tab.Queue -> Queue(music)
            }
        }
    }
}

// ------------------------------------------------------------ now playing

/** What Now playing shows and does, whichever player it is. */
internal class NowView(
    val art: String?, val title: String?, val subtitle: String, val quality: String?,
    val position: Int, val duration: Int, val playing: Boolean, val problem: String,
    val toggle: () -> Unit, val next: () -> Unit, val previous: () -> Unit, val seek: (Int) -> Unit,
    val favorite: FavoriteAction? = null,
    /** 0-100 while the streamer's volume control is on; null: no slider. */
    val volume: Int? = null, val setVolume: (Int) -> Unit = {},
    /** The record for a track without a cover, or nothing to play; null until the player has answered. */
    val record: RecordSource? = null,
    /** Paused a while: the record instead of the cover. */
    val longPaused: Boolean = false,
)

@Composable
private fun musicView(m: Music, foreground: Boolean, openLibrary: () -> Unit): NowView {
    val e = m.current
    val idle = m.asked && e == null && !m.playing   // nothing to play: the purple record, credited as a song of our own
    return NowView(e?.art, if (idle) m.idleSong?.title.orEmpty() else e?.title,
        if (idle) m.idleSong?.sub.orEmpty() else listOfNotNull(e?.artist, e?.album).joinToString(" · "),
        quality(e?.res, m.output.takeIf { m.playing }), m.position, m.duration, m.playing, m.problem,
        { if (idle && m.queue.isEmpty()) openLibrary() else m.toggle() },   // nothing queued: go and pick something
        { m.next() }, { m.previous() }, { m.seek(it) }, e?.let { m.favoriteAction(it) },
        m.volume, { m.setVolume(it) },
        if (m.asked) RecordSource(m.currentId, foreground, idle) { m.recordLabel(idle) } else null,
        m.longPaused)
}

/** [whyNot]: why it can't play the current track, or null if it can. */
internal class MoveTarget(val name: String, val kind: MarkKind, val whyNot: String?)

/** Where Now playing can move to; [open] runs when the list is shown, [go] with the chosen streamer. */
internal class MoveView(val targets: List<MoveTarget>, val open: () -> Unit, val go: (to: String, failed: () -> Unit) -> Unit)

@Composable
private fun NowPlaying(m: NowView, name: String, move: MoveView? = null, arrived: Int = 0) {
    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp).padding(top = 8.dp, bottom = 24.dp)) {
        Cover(m.art, move, arrived, m.record, m.longPaused)
        Spacer(Modifier.height(22.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(m.title ?: name, style = Body.copy(fontSize = 21.sp, fontWeight = FontWeight.SemiBold),
                maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            m.favorite?.let { Heart(it) }
        }
        Spacer(Modifier.height(4.dp))
        Text(m.subtitle, style = Body.copy(color = Muted, fontSize = 14.sp),
            maxLines = 1, overflow = TextOverflow.Ellipsis)
        m.quality?.let {
            Spacer(Modifier.height(8.dp))
            Text(it, style = Body.copy(fontFamily = Mono, color = Brass, fontSize = 11.sp, letterSpacing = 1.sp))
        }
        Spacer(Modifier.weight(1f))
        Progress(m)
        Spacer(Modifier.height(14.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
            Glyph(Icon.Previous, "Previous") { m.previous() }
            Box(
                Modifier.size(72.dp).background(Brass, CircleShape).clickable { m.toggle() }
                    .semantics { contentDescription = if (m.playing) "Pause" else "Play" },
                contentAlignment = Alignment.Center,
            ) { IconCanvas(if (m.playing) Icon.Pause else Icon.Play, Ground, 26.dp) }
            Glyph(Icon.Next, "Next") { m.next() }
        }
        m.volume?.let { Volume(it, m.setVolume) }
        if (m.problem.isNotEmpty()) {
            Spacer(Modifier.height(12.dp))
            Message(m.problem)
        }
    }
}

/**
 * The cover. With somewhere to move to, swiping it sideways slides it aside to show the other
 * streamers; tapping one moves the music there. Tapping the cover's edge, or Back, brings it back.
 * The [record] takes its place when there is none, and while [longPaused].
 */
@Composable
private fun Cover(art: String?, move: MoveView?, arrived: Int = 0, record: RecordSource? = null, longPaused: Boolean = false) {
    val scope = rememberCoroutineScope()
    val shift = remember { Animatable(0f) }
    var open by remember { mutableStateOf(false) }
    /** The streamer the music is being moved to, until it plays there (or the move fails). */
    var moving by remember { mutableStateOf<String?>(null) }
    val peek = with(LocalDensity.current) { 36.dp.toPx() }
    fun settle(to: Float) { scope.launch { shift.animateTo(to, tween(220)) } }
    fun close() { open = false; moving = null; settle(0f) }
    LaunchedEffect(move == null) { if (move == null) { open = false; shift.snapTo(0f) } }
    BackHandler(enabled = open) { if (moving == null) close() }
    val latest by rememberUpdatedState(move)

    BoxWithConstraints(Modifier.fillMaxWidth().aspectRatio(1f)) {
        val far = constraints.maxWidth - peek
        val gone = constraints.maxWidth + peek
        // Arriving from a move: the cover slides in from the side the old one left by.
        LaunchedEffect(Unit) {
            if (arrived != 0) { shift.snapTo(arrived * gone); shift.animateTo(0f, tween(360)) }
        }
        if (move != null && shift.value != 0f) {
            val left = shift.value < 0
            Column(
                Modifier.fillMaxSize().padding(start = if (left) 48.dp else 0.dp, end = if (left) 0.dp else 48.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterVertically),
            ) {
                move.targets.forEach { t ->
                    val chosen = moving == t.name
                    val dim = if (t.whyNot == null) 1f else 0.35f   // not the reason: it must be readable
                    Row(
                        Modifier.fillMaxWidth().alpha(if (moving == null || chosen) 1f else 0.35f)
                            .background(Surface, Shape).border(1.dp, if (chosen) Brass else Line, Shape)
                            .clickable(enabled = open && t.whyNot == null && moving == null) {
                                moving = t.name
                                Move.arriveFrom(if (left) 1 else -1)
                                // The cover leaves the screen while the music moves.
                                scope.launch { shift.animateTo((if (left) -1 else 1) * gone, tween(360)) }
                                move.go(t.name) { Move.takeArrival(); close() }
                            }
                            .padding(horizontal = 16.dp, vertical = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(Modifier.alpha(dim)) { MucMark(t.kind, width = 56.dp, moving = chosen, label = "") }
                        Spacer(Modifier.width(16.dp))
                        Column(Modifier.weight(1f)) {
                            Text(t.name, style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold),
                                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.alpha(dim))
                            t.whyNot?.let { Text(it, style = Body.copy(color = Muted, fontSize = 13.sp)) }
                        }
                        if (chosen) Chase()
                    }
                }
            }
        }
        Box(
            Modifier.fillMaxSize()
                .offset { IntOffset(shift.value.roundToInt(), 0) }
                .then(if (move == null || moving != null) Modifier else Modifier.pointerInput(far) {
                    detectHorizontalDragGestures(
                        onDragEnd = {
                            val v = shift.value
                            if (abs(v) > far / 4) { if (!open) latest?.open?.invoke(); open = true; settle(if (v < 0) -far else far) } else close()
                        },
                        onDragCancel = { close() },
                    ) { change, dx ->
                        change.consume()
                        scope.launch { shift.snapTo((shift.value + dx).coerceIn(-far, far)) }
                    }
                })
                .then(if (open && moving == null) Modifier.clickable { close() } else Modifier)
        ) {
            val frame = Modifier.fillMaxSize().border(1.dp, Line, Shape)
            if (record != null && longPaused) RecordArt(record, frame)
            else Art(art, frame, Shape, px = 1024,
                missing = record?.let { r -> { RecordArt(r) } })
        }
    }
}

/** Gold lights that come on one after another, round and round: the move is under way. */
@Composable
private fun Chase(count: Int = 5) {
    val step = rememberInfiniteTransition(label = "chase").animateFloat(0f, count.toFloat(),
        infiniteRepeatable(tween(count * 160, easing = LinearEasing)), label = "step").value
    Row(Modifier.padding(start = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        repeat(count) { i ->
            // The lit one is brightest; the two behind it fade out.
            val behind = ((step.toInt() - i) % count + count) % count
            val a = when (behind) { 0 -> 1f; 1 -> 0.55f; 2 -> 0.25f; else -> 0.1f }
            Box(Modifier.size(6.dp).background(Brass.copy(alpha = a), CircleShape))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Progress(m: NowView) {
    var dragging by remember { mutableStateOf<Float?>(null) }
    val dur = m.duration.coerceAtLeast(1)
    val value = dragging ?: (m.position.toFloat() / dur).coerceIn(0f, 1f)
    Slider(
        value = value, onValueChange = { dragging = it },
        onValueChangeFinished = { dragging?.let { m.seek((it * dur).toInt()) }; dragging = null },
        enabled = m.duration > 0,
        colors = SliderDefaults.colors(thumbColor = Brass, activeTrackColor = Brass, inactiveTrackColor = Line,
            disabledThumbColor = LineStrong, disabledInactiveTrackColor = Line),
        modifier = Modifier.fillMaxWidth().height(28.dp),
    )
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        val shown = dragging?.let { (it * dur).toInt() } ?: m.position
        Text(clock(shown), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 11.sp))
        Text(if (m.duration > 0) clock(m.duration) else "", style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 11.sp))
    }
}

/** Shown only while the streamer's volume control is on (status page). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Volume(level: Int, set: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(top = 14.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("VOLUME", style = Caps)
        Slider(
            value = level.toFloat(), valueRange = 0f..100f,
            onValueChange = { v -> v.roundToInt().let { if (it != level) set(it) } },
            colors = SliderDefaults.colors(thumbColor = Brass, activeTrackColor = Brass, inactiveTrackColor = Line),
            modifier = Modifier.weight(1f).height(28.dp).semantics { contentDescription = "Volume" },
        )
        Text("$level", style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 11.sp),
            textAlign = androidx.compose.ui.text.style.TextAlign.End, modifier = Modifier.width(24.dp))
    }
}

internal fun clock(s: Int) = if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(s / 60, s % 60)

/** "FLAC 96/24", "MP3 320" … from the track's resource, or with [out] (rate, bits)
 *  from what the sound card is actually being sent. */
internal fun quality(r: Res?, out: Pair<Int, Int>? = null): String? {
    r ?: return null
    val m = r.mime.lowercase()
    val codec = when {
        "flac" in m -> "FLAC"
        "mpeg" in m || "mp3" in m -> "MP3"
        "wav" in m || "wave" in m -> "WAV"
        "aiff" in m -> "AIFF"
        "l16" in m || "l24" in m -> "PCM"
        "dsd" in m || "dsf" in m || "dff" in m -> "DSD"
        "alac" in m -> "ALAC"
        "mp4" in m || "m4a" in m || "aac" in m -> "AAC"
        "ogg" in m || "vorbis" in m -> "OGG"
        "opus" in m -> "OPUS"
        m.isEmpty() -> return null
        else -> m.substringAfter('/').uppercase()
    }
    val lossy = codec in setOf("MP3", "AAC", "OGG", "OPUS")
    val detail = when {
        out != null && !lossy -> khz(out.first) + "/" + out.second
        Addon.ownsLink(r.url) -> null   // its server's rate isn't the track's: only the codec
        // DLNA says bytes/s; MiniDLNA sends bits/s. Lossy rates top out near 40000 bytes/s.
        lossy && r.bitrate != null -> "${(if (r.bitrate > 50_000) r.bitrate else r.bitrate * 8) / 1000}"
        r.sampleRate != null -> if (r.bitsPerSample != null) "${khz(r.sampleRate)}/${r.bitsPerSample}" else khz(r.sampleRate)
        else -> null
    }
    return listOfNotNull(codec, detail).joinToString(" ")
}

internal fun khz(rate: Int): String {
    val k = rate / 1000.0
    return if (k == k.toInt().toDouble()) k.toInt().toString() else "%.1f".format(k)
}

// ---------------------------------------------------------------- library

/** Where each list was scrolled to, so that going back shows it as it was left. A list must not be drawn
 *  before its rows are in: empty, it would lose its place. */
internal class Places {
    private val at = HashMap<Any, LazyListState>()
    fun of(list: Any): LazyListState = at.getOrPut(list) { LazyListState() }
    fun forget(list: Any) { at.remove(list) }
    fun clear() = at.clear()
}

/** Where the library tab is: which server, which containers, what search. */
internal class LibraryNav {
    var library by mutableStateOf<LibraryRef?>(null)
    /** Dropbox is open instead of a library. */
    var dropbox by mutableStateOf(false)
    val db = DropboxNav()
    /** The favorites are open; an album opened from them goes back to them ([fromFavorites]). */
    var favorites by mutableStateOf(false)
    private var fromFavorites = false
    /** Played Today is open. */
    var played by mutableStateOf(false)
    var server by mutableStateOf<MediaServer?>(null)
    val stack = mutableStateListOf<Entry>()
    /** The place in each list from the library's root (0) down to the open one. */
    val places = Places()
    /** The place in each of the favorites' tabs. */
    val favoritePlaces = Places()
    var query by mutableStateOf("")
    var searched by mutableStateOf("")
    val searching = Searching()
    var picked = false
    var unreachable by mutableStateOf(false)

    /** Opens a library at its root. */
    fun enter(lib: LibraryRef) { places.clear(); library = lib; picked = false }

    /** Opens [e] below the list shown, from its top. */
    fun enter(e: Entry) { stack.add(e); places.forget(stack.size) }

    /** Steps back; false when there's nothing left to go back from. */
    fun back(): Boolean = when {
        fromFavorites && dropbox && db.stack.size <= 1 && db.query.isEmpty() && db.searched.isEmpty() -> {
            dropbox = false; db.stack.clear(); fromFavorites = false; true
        }
        fromFavorites && !dropbox && stack.size <= 1 && searched.isEmpty() -> {
            stack.clear(); query = ""; library = null; server = null; fromFavorites = false; true
        }
        dropbox -> { if (!db.back()) dropbox = false; true }
        searched.isNotEmpty() -> { searched = ""; query = ""; true }
        stack.isNotEmpty() -> { stack.removeAt(stack.size - 1); true }
        library != null && !picked -> { library = null; server = null; true }
        favorites -> { favorites = false; true }
        played -> { played = false; true }
        else -> false
    }

    /** Back to the list of sources, from anywhere. */
    fun home() {
        library = null; server = null; stack.clear(); query = ""; searched = ""
        dropbox = false; db.stack.clear(); db.query = ""; db.searched = ""
        favorites = false; fromFavorites = false; played = false
    }

    /** Opens a favorite album in its own library, or in Dropbox when [lib] is null. */
    fun open(f: Favorite, lib: LibraryRef?) {
        fromFavorites = true
        if (lib == null) {
            db.query = ""; db.searched = ""
            db.stack.clear(); db.enter(DbItem(f.entry.id.removePrefix(DbParse.ID), f.entry.title, true))
            dropbox = true
        } else {
            query = ""; searched = ""
            stack.clear(); enter(f.entry)
            picked = false; library = lib
        }
    }
}

@Composable
private fun Library(m: Music, db: Dropbox, nav: LibraryNav) {
    val lib = nav.library
    LaunchedEffect(lib) {
        nav.server = null
        nav.unreachable = false
        if (lib != null) nav.server = runCatching { m.server(lib) }.getOrNull().also { nav.unreachable = it == null }
    }
    when {
        nav.dropbox -> DropboxLibrary(m, db, nav.db)
        lib != null -> Browser(m, nav)
        nav.favorites -> FavoritesPage(m, db, nav.favoritePlaces) { f, l -> nav.open(f, l) }
        nav.played -> PlayedPage(m, db)
        else -> Libraries(m, db, nav)
    }
}

@Composable
private fun Libraries(m: Music, db: Dropbox, nav: LibraryNav) {
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 24.dp)) {
        if (m.favorites.known) item {
            Row(
                Modifier.fillMaxWidth().clickable { nav.favoritePlaces.clear(); nav.favorites = true }.padding(vertical = 18.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Anthology", style = Body.copy(fontWeight = FontWeight.Medium), modifier = Modifier.weight(1f))
                Chevron()
            }
            Divider()
        }
        itemsIndexed(m.libraries) { i, lib ->
            if (i > 0) Divider()
            Row(
                Modifier.fillMaxWidth().clickable { nav.enter(lib) }.padding(vertical = 18.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(lib.name, style = Body.copy(fontWeight = FontWeight.Medium), modifier = Modifier.weight(1f))
                Chevron()
            }
        }
        item {
            if (m.libraries.isNotEmpty()) Divider()
            DropboxRow(db) { nav.db.places.clear(); nav.dropbox = true }
        }
        if (m.favorites.keepsPlayed) item {
            Divider()
            Row(
                Modifier.fillMaxWidth().clickable { nav.played = true }.padding(vertical = 18.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(Favorites.PLAYED, style = Body.copy(fontWeight = FontWeight.Medium), modifier = Modifier.weight(1f))
                Chevron()
            }
        }
        if (m.loaded && m.libraries.isEmpty() && m.problem.isNotEmpty()) item { Box(Modifier.padding(vertical = 24.dp)) { Message(m.problem) } }
    }
}

@Composable
private fun Browser(m: Music, nav: LibraryNav) {
    val server = nav.server
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize()) {
        // Working: from the pause in typing until the last results are in, or while the library is still being found.
        val working = nav.query.isNotEmpty() &&
            (nav.searching.on || (nav.searched.isNotEmpty() && server == null && !nav.unreachable))
        SearchField(nav.query, { nav.query = it; if (it.isEmpty()) nav.searched = "" }, working) { nav.searched = nav.query.trim() }
        // Search as you type, once typing pauses.
        LaunchedEffect(nav.query) {
            val q = nav.query.trim()
            if (q.length < 2) return@LaunchedEffect
            nav.searching.during { delay(450) }
            nav.searched = q
        }
        if (server == null) {
            if (nav.unreachable) Box(Modifier.padding(24.dp)) { Message("Couldn't reach ${nav.library?.name.orEmpty()}") }
            return@Column
        }
        if (nav.searched.isNotEmpty()) SearchResults(m, server, nav)
        else {
            val here = nav.stack.lastOrNull()
            ContainerList(m, server, here, nav.places.of(nav.stack.size), onOpen = { nav.enter(it) }, scope = scope)
        }
    }
}

/** The search box. While [working], a brass line runs along its bottom edge. */
@Composable
internal fun SearchField(query: String, onChange: (String) -> Unit, working: Boolean, onSearch: () -> Unit) {
    Row(
        Modifier.padding(horizontal = 24.dp, vertical = 8.dp).fillMaxWidth().height(44.dp)
            .background(Surface, Shape).border(1.dp, Line, Shape).then(if (working) runningLine() else Modifier)
            .padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconCanvas(Icon.Search, Muted, 16.dp)
        Spacer(Modifier.width(10.dp))
        BasicTextField(
            value = query, onValueChange = onChange,
            singleLine = true, textStyle = Body, cursorBrush = SolidColor(Brass),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { onSearch() }),
            modifier = Modifier.weight(1f).semantics { contentDescription = "Search"; if (working) stateDescription = "Searching" },
        )
        if (query.isNotEmpty()) {
            Box(Modifier.size(28.dp).clickable { onChange("") }, contentAlignment = Alignment.Center) {
                IconCanvas(Icon.Close, Muted, 12.dp)
            }
        }
    }
}

/** A bright stretch running left to right over a dim line, along the bottom edge. */
@Composable
private fun runningLine(): Modifier {
    val at = rememberInfiniteTransition(label = "searching").animateFloat(0f, 1f,
        infiniteRepeatable(tween(1200, easing = LinearEasing)), label = "at")
    return Modifier.clip(Shape).drawWithContent {
        drawContent()
        val thick = 2.dp.toPx(); val y = size.height - thick / 2
        val long = size.width * 0.35f
        val x = -long + (size.width + long) * at.value
        drawLine(Brass.copy(alpha = 0.3f), Offset(0f, y), Offset(size.width, y), thick)
        drawLine(Brass, Offset(x, y), Offset(x + long, y), thick)
    }
}

/** Children of [here] (or the server's root), paged as you scroll, at [list]'s place. The copy saved on the phone
 *  shows at once; a fresh one replaces it quietly when it arrives. */
@Composable
private fun ContainerList(m: Music, server: MediaServer, here: Entry?, list: LazyListState, onOpen: (Entry) -> Unit, scope: kotlinx.coroutines.CoroutineScope) {
    val id = here?.id ?: "0"
    val items = remember(server, id) { mutableStateListOf<Entry>() }
    val raw = remember(server, id) { ArrayList<String>() }
    var total by remember(server, id) { mutableStateOf(-1) }
    var loading by remember(server, id) { mutableStateOf(true) }
    var failed by remember(server, id) { mutableStateOf(false) }
    val io = kotlinx.coroutines.Dispatchers.IO

    suspend fun more() {
        if (loading || (total >= 0 && items.size >= total)) return
        loading = true
        val t0 = System.currentTimeMillis()
        runCatching { kotlinx.coroutines.withContext(io) { server.browse(id, items.size, server.pageSize) } }
            .onSuccess { p ->
                val ms = System.currentTimeMillis() - t0
                items.addAll(p.entries); raw += p.raw
                total = if (p.entries.isEmpty()) items.size else p.total
                val keep = Page(items.toList(), total, raw.toList())
                kotlinx.coroutines.withContext(io) { server.save(id, keep, ms) }
            }
            .onFailure { failed = true; total = items.size }
        loading = false
    }
    LaunchedEffect(server, id) {
        // A whole list from the streamer's index (NAS Albums, Artists): one reply, saved, and
        // fetched again only when its version changes.
        val whole = kotlinx.coroutines.withContext(io) { ListStore.readWhole(server.wholeKey(id)) }
        suspend fun show(j: org.json.JSONObject) {
            val list = kotlinx.coroutines.withContext(io) {
                j.optJSONArray("items")?.let { a -> List(a.length()) { entryFromJson(a.getJSONObject(it)) } }
            } ?: return
            if (list != items.toList()) { items.clear(); items.addAll(list) }
            total = items.size
        }
        if (whole != null) show(whole)
        val name = runCatching { m.wholeListFor(server, id) }.getOrNull()
        if (name != null) {
            val j = runCatching { m.wholeList(server, name, whole?.optString("version").orEmpty()) }.getOrNull()
            if (j != null && !j.optBoolean("unchanged") && j.has("items")) {
                show(j)
                kotlinx.coroutines.withContext(io) { ListStore.writeWhole(server.wholeKey(id), j) }
            }
            if (j != null || whole != null) { loading = false; return@LaunchedEffect }
        } else if (whole != null) { loading = false; return@LaunchedEffect }
        val saved = kotlinx.coroutines.withContext(io) { server.saved(id) }
        if (saved == null) { loading = false; more(); return@LaunchedEffect }
        items.addAll(saved.entries); raw += saved.raw; total = saved.total
        // Refresh as much as was shown last time (or take the refresh already under way when the
        // player opened); keep the saved copy if the server can't be reached.
        m.refresh(server, id, saved.entries.size)?.let { p ->
            if (p.entries != items.toList()) { items.clear(); items.addAll(p.entries) }
            raw.clear(); raw += p.raw; total = p.total
        }
        loading = false
        if ((list.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0) >= items.size - 20) more()
    }
    NearEnd(list, items.size) { more() }
    if (items.isEmpty() && loading) return   // see Places

    val tracks = items.filter { it.isAudio }
    // One album's tracks: album header and track numbers. A list of tracks from many
    // albums (e.g. a list of favourites) gets per-track art and artist · album
    // instead, or the header would show the first album's art for the whole list.
    val isAlbum = here != null && tracks.isNotEmpty() && tracks.size == items.size &&
        (here.isAlbum || tracks.mapNotNull { it.album }.distinct().size <= 1)
    LazyColumn(Modifier.fillMaxSize(), state = list) {
        if (isAlbum) item { AlbumHeader(m, server, here!!, tracks) }
        // Some servers list an artist's Similar Artists link above the albums, where it reads as their heading.
        val artist = artistPage(items)
        if (artist != null) item { Heading("ALBUMS") }
        itemsIndexed(artist?.let { it.first + it.second } ?: items, key = { i, e -> "$i:${e.id}" }) { i, e ->
            if (e.container) ContainerRow(m, server, e, scope) { onOpen(e) }
            else TrackRow(m, e, numbered = isAlbum) { m.playNow(tracks, tracks.indexOf(e).coerceAtLeast(0)) }
        }
        if (failed && items.isEmpty()) item { Box(Modifier.padding(24.dp)) { Message("Couldn't read ${server.name}") } }
    }
}

/** Calls [load] when the list is scrolled to within a screen of its end. */
@Composable
internal fun NearEnd(list: LazyListState, size: Int, load: suspend () -> Unit) {
    LaunchedEffect(list, size) {
        snapshotFlow { list.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0 }
            .collect { last -> if (size > 0 && last >= size - 20) load() }
    }
}

@Composable
private fun AlbumHeader(m: Music, server: MediaServer, album: Entry, tracks: List<Entry>) {
    val art = album.art ?: tracks.firstNotNullOfOrNull { it.art }
    val artist = album.artist ?: tracks.firstNotNullOfOrNull { it.artist }
    Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp).padding(top = 8.dp, bottom = 12.dp)) {
        Row(verticalAlignment = Alignment.Bottom) {
            Art(art, Modifier.size(132.dp).border(1.dp, Line, Shape), Shape, px = 512)
            Spacer(Modifier.width(16.dp))
            Column(Modifier.weight(1f)) {
                Text(album.title, style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold), maxLines = 3, overflow = TextOverflow.Ellipsis)
                artist?.let {
                    Spacer(Modifier.height(4.dp))
                    Text(it, style = Body.copy(color = Muted, fontSize = 14.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                quality(tracks.firstOrNull()?.res)?.let {
                    Spacer(Modifier.height(6.dp))
                    Text(it, style = Body.copy(fontFamily = Mono, color = Brass, fontSize = 11.sp, letterSpacing = 1.sp))
                }
            }
        }
        Spacer(Modifier.height(14.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Pill("PLAY", filled = true) { m.playNow(tracks) }
            Pill("NEXT") { m.playNext(tracks) }
            Pill("QUEUE") { m.addToQueue(tracks) }
            Heart(m, album.copy(art = art, artist = artist), server.device.udn)
        }
    }
}

@Composable
internal fun Pill(text: String, filled: Boolean = false, onClick: () -> Unit) {
    Box(
        Modifier.height(36.dp)
            .background(if (filled) Brass else Color.Transparent, Shape)
            .border(1.dp, if (filled) Brass else LineStrong, Shape)
            .clickable(onClick = onClick).padding(horizontal = 16.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = Caps.copy(color = if (filled) Ground else Ink, letterSpacing = 1.5.sp)) }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ContainerRow(m: Music, server: MediaServer, e: Entry, scope: kotlinx.coroutines.CoroutineScope, onOpen: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = onOpen, onLongClick = { menu = true })
                .padding(horizontal = 24.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (e.art != null || e.isAlbum) {
                val art by androidx.compose.runtime.produceState(e.art, server, e.id) { value = m.artFor(server, e) }
                Art(art, Modifier.size(48.dp), Thumb, px = 160)
                Spacer(Modifier.width(14.dp))
            }
            Column(Modifier.weight(1f).padding(vertical = if (e.art != null || e.isAlbum) 0.dp else 10.dp)) {
                Text(e.title, style = Body.copy(fontWeight = FontWeight.Medium), maxLines = 1, overflow = TextOverflow.Ellipsis)
                e.artist?.takeIf { e.isAlbum }?.let {
                    Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Chevron()
        }
        Actions(menu, { menu = false },
            play = { scope.launch { m.playNow(m.tracksUnder(server, e)) } },
            next = { scope.launch { m.playNext(m.tracksUnder(server, e)) } },
            queue = { scope.launch { m.addToQueue(m.tracksUnder(server, e)) } },
            favorite = if (e.isAlbum) m.favoriteAction(e, server.device.udn) { it.copy(art = m.artFor(server, it)) } else null)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun TrackRow(m: Music, e: Entry, numbered: Boolean, onPlay: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val now = m.current?.res?.url != null && m.current?.res?.url == e.res?.url
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = onPlay, onLongClick = { menu = true })
                .padding(horizontal = 24.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (numbered) {
                Box(Modifier.width(30.dp)) {
                    Text(e.track?.toString() ?: "", style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp))
                }
            } else {
                Art(e.art, Modifier.size(44.dp), Thumb, px = 160)
                Spacer(Modifier.width(14.dp))
            }
            Column(Modifier.weight(1f)) {
                Text(e.title, style = Body.copy(color = if (now) Brass else Ink), maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (!numbered) listOfNotNull(e.artist, e.album).joinToString(" · ").takeIf { it.isNotEmpty() }?.let {
                    Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            e.seconds?.let { Text(clock(it), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp)) }
        }
        Actions(menu, { menu = false }, play = onPlay, next = { m.playNext(listOf(e)) }, queue = { m.addToQueue(listOf(e)) },
            favorite = m.favoriteAction(e))
    }
}

@Composable
internal fun Actions(open: Boolean, dismiss: () -> Unit, play: () -> Unit, next: () -> Unit, queue: () -> Unit,
                     favorite: FavoriteAction? = null) {
    var saving by remember { mutableStateOf(false) }
    if (favorite != null) SaveMenu(saving, { saving = false }, favorite)
    DropdownMenu(expanded = open, onDismissRequest = dismiss, containerColor = MenuGround, shape = Shape,
        border = androidx.compose.foundation.BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
        listOfNotNull("Play" to play, "Play next" to next, "Add to queue" to queue,
            favorite?.let {
                if (it.lists.size > 1) "Save to…" to { saving = true }   // which list: the favorites or a tab
                else (if (it.on) "Remove from Anthology" else "Add to Anthology") to it.lists[0].toggle
            }).forEach { (label, action) ->
            DropdownMenuItem(text = { Text(label, style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) }, onClick = { dismiss(); action() })
        }
    }
}

@Composable
private fun SearchResults(m: Music, server: MediaServer, nav: LibraryNav) {
    val q = nav.searched
    val albums = remember(server, q) { mutableStateListOf<Entry>() }
    val artists = remember(server, q) { mutableStateListOf<Entry>() }
    val tracks = remember(server, q) { mutableStateListOf<Entry>() }
    val scope = rememberCoroutineScope()
    var pending by remember(server, q) { mutableStateOf(3) }
    LaunchedEffect(server, q) { nav.searching.during search@{
        // The streamer's index answers at once; without it, ask the server itself.
        m.searchIndex(server, q)?.let {
            albums.addAll(it.albums); artists.addAll(it.artists); tracks.addAll(it.tracks)
            pending = 0
            return@search
        }
        // MiniDLNA serves one request at a time (about a second per search), so
        // one after another, albums first, each section showing as it arrives.
        suspend fun run(criteria: String, count: Int, into: MutableList<Entry>, keep: (Entry) -> Boolean = { true }) {
            into.addAll(runCatching {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { server.search(criteria, count = count).entries.filter(keep) }
            }.getOrDefault(emptyList()))
            pending--
        }
        run(MediaServer.albums(q), 30, albums)
        run(MediaServer.tracks(q), 40, tracks) { it.isAudio }
        run(MediaServer.artists(q), 20, artists)
    } }
    val done = pending == 0
    val open = { e: Entry -> nav.searched = ""; nav.enter(e) }
    LazyColumn(Modifier.fillMaxSize()) {
        if (done && albums.isEmpty() && artists.isEmpty() && tracks.isEmpty()) item {
            Box(Modifier.padding(24.dp)) { Message("Nothing for “$q”") }
        }
        if (albums.isNotEmpty()) item { Heading("ALBUMS") }
        itemsIndexed(albums, key = { i, e -> "a$i:${e.id}" }) { _, e -> ContainerRow(m, server, e, scope) { open(e) } }
        if (artists.isNotEmpty()) item { Heading("ARTISTS") }
        itemsIndexed(artists, key = { i, e -> "r$i:${e.id}" }) { _, e -> ContainerRow(m, server, e, scope) { open(e) } }
        if (tracks.isNotEmpty()) item { Heading("TRACKS") }
        itemsIndexed(tracks, key = { i, e -> "t$i:${e.id}" }) { i, e -> TrackRow(m, e, numbered = false) { m.playNow(tracks, i) } }
    }
}

@Composable
internal fun Heading(text: String) =
    Text(text, style = Caps, modifier = Modifier.padding(start = 24.dp, end = 24.dp, top = 18.dp, bottom = 6.dp))

// ------------------------------------------------------------------ queue

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun Queue(m: Music) {
    val list = rememberLazyListState()
    // Open at the current track.
    LaunchedEffect(m.queue.size > 0) {
        val i = m.queue.indexOfFirst { it.id == m.currentId }
        if (i > 2) list.scrollToItem(i - 2)
    }
    Column(Modifier.fillMaxSize()) {
        if (m.queue.isNotEmpty()) Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp), horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically) {
            Text("${m.queue.size}", style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp))
            Text("CLEAR", style = Caps, modifier = Modifier.clickable { m.clear() }.padding(vertical = 10.dp))
        }
        LazyColumn(Modifier.fillMaxSize(), state = list) {
            itemsIndexed(m.queue, key = { _, q -> q.id }) { _, q ->
                var menu by remember { mutableStateOf(false) }
                val now = q.id == m.currentId
                val e = q.entry
                Box {
                    Row(
                        Modifier.fillMaxWidth().combinedClickable(onClick = { m.playQueued(q.id) }, onLongClick = { menu = true })
                            .padding(horizontal = 24.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Art(e?.art, Modifier.size(44.dp), Thumb, px = 160)
                        Spacer(Modifier.width(14.dp))
                        Column(Modifier.weight(1f)) {
                            Text(e?.title ?: q.uri.substringAfterLast('/'), style = Body.copy(color = if (now) Brass else Ink),
                                maxLines = 1, overflow = TextOverflow.Ellipsis)
                            e?.artist?.let { Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis) }
                        }
                        e?.seconds?.let { Text(clock(it), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp)) }
                    }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = MenuGround, shape = Shape,
                        border = androidx.compose.foundation.BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
                        DropdownMenuItem(text = { Text("Remove", style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) }, onClick = { menu = false; m.remove(q.id) })
                    }
                }
            }
        }
    }
}

// ------------------------------------------------------------------ icons

internal enum class Icon { Play, Pause, Next, Previous, Search, Close, Heart, HeartFull, Drag }

@Composable
internal fun Glyph(icon: Icon, label: String, onClick: () -> Unit) {
    Box(Modifier.size(56.dp).clickable(onClick = onClick).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        IconCanvas(icon, Ink, 22.dp)
    }
}

@Composable
internal fun IconCanvas(icon: Icon, color: Color, size: androidx.compose.ui.unit.Dp) {
    Canvas(Modifier.size(size)) {
        val w = this.size.width; val h = this.size.height
        fun tri(x0: Float, x1: Float) = Path().apply { moveTo(x0, 0f); lineTo(x1, h / 2); lineTo(x0, h); close() }
        when (icon) {
            Icon.Play -> drawPath(tri(w * .18f, w * .92f), color)
            Icon.Pause -> {
                drawRect(color, Offset(w * .2f, 0f), androidx.compose.ui.geometry.Size(w * .2f, h))
                drawRect(color, Offset(w * .6f, 0f), androidx.compose.ui.geometry.Size(w * .2f, h))
            }
            Icon.Next -> {
                drawPath(tri(w * .1f, w * .78f), color)
                drawRect(color, Offset(w * .8f, 0f), androidx.compose.ui.geometry.Size(w * .12f, h))
            }
            Icon.Previous -> {
                drawPath(Path().apply { moveTo(w * .9f, 0f); lineTo(w * .22f, h / 2); lineTo(w * .9f, h); close() }, color)
                drawRect(color, Offset(w * .08f, 0f), androidx.compose.ui.geometry.Size(w * .12f, h))
            }
            Icon.Search -> {
                val s = 1.6.dp.toPx()
                drawCircle(color, w * .34f, Offset(w * .42f, h * .42f), style = Stroke(s))
                drawLine(color, Offset(w * .67f, h * .67f), Offset(w * .95f, h * .95f), s, StrokeCap.Round)
            }
            Icon.Heart, Icon.HeartFull -> {
                val p = Path().apply {
                    moveTo(w * .5f, h * .92f)
                    cubicTo(w * .18f, h * .66f, w * .04f, h * .5f, w * .04f, h * .32f)
                    cubicTo(w * .04f, h * .06f, w * .38f, h * .0f, w * .5f, h * .25f)
                    cubicTo(w * .62f, h * .0f, w * .96f, h * .06f, w * .96f, h * .32f)
                    cubicTo(w * .96f, h * .5f, w * .82f, h * .66f, w * .5f, h * .92f)
                    close()
                }
                if (icon == Icon.HeartFull) drawPath(p, color)
                else drawPath(p, color, style = Stroke(1.6.dp.toPx(), join = androidx.compose.ui.graphics.StrokeJoin.Round))
            }
            Icon.Drag -> {
                val s = 1.6.dp.toPx()
                drawLine(color, Offset(0f, h * .34f), Offset(w, h * .34f), s, StrokeCap.Round)
                drawLine(color, Offset(0f, h * .66f), Offset(w, h * .66f), s, StrokeCap.Round)
            }
            Icon.Close -> {
                val s = 1.6.dp.toPx()
                drawLine(color, Offset(0f, 0f), Offset(w, h), s, StrokeCap.Round)
                drawLine(color, Offset(w, 0f), Offset(0f, h), s, StrokeCap.Round)
            }
        }
    }
}
