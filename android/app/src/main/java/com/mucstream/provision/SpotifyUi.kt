package com.mucstream.provision

import android.content.Context
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.border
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Shape as GShape
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

// ------------------------------------------------------------------ session

/** Spotify as seen from one streamer's player: what plays, and the controls. */
class SpotifySession(val sp: Spotify, val streamer: String) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    var now by mutableStateOf<SpNow?>(null); private set
    /** Seconds into the track, counted on between polls. */
    var position by mutableStateOf(0); private set
    var problem by mutableStateOf(""); private set
    val queue = mutableStateListOf<SpItem>()
    private var lastAction = 0L

    /** Spotify is on this streamer's Connect device. */
    val here: Boolean get() {
        val d = now?.device ?: return false
        val known = sp.knownDevice(streamer)
        return if (known != null) d.id == known else d.name.equals(streamer, ignoreCase = true)
    }
    val playing: Boolean get() = here && now?.playing == true

    /** Shortly after a tap, so the next poll comes sooner. */
    fun busy() = System.currentTimeMillis() - lastAction < 30_000

    fun close() = scope.cancel()

    suspend fun poll() {
        if (!sp.signedIn) { now = null; return }
        runCatching { sp.now() }.onSuccess {
            now = it
            position = (it?.progressMs ?: 0) / 1000
        }
    }

    /** Called once a second between polls. */
    fun tick() {
        val d = (now?.item?.durationMs ?: 0) / 1000
        if (playing && (d == 0 || position < d)) position++
    }

    suspend fun loadQueue() {
        runCatching { sp.queue() }.onSuccess { queue.clear(); queue.addAll(it) }
    }

    private fun act(block: suspend () -> Unit) {
        lastAction = System.currentTimeMillis()
        scope.launch {
            runCatching { block() }
                .onSuccess { problem = "" }
                .onFailure { problem = it.message ?: "Spotify error" }
            delay(700)
            poll()
        }
    }

    fun playContext(context: String, from: String? = null) = act { sp.play(streamer, context = context, offsetUri = from) }
    fun playList(uris: List<String>, start: Int = 0) = act { sp.play(streamer, uris = uris, start = start) }
    fun toggle() = act { if (playing) sp.pause(streamer) else sp.resume(streamer) }
    fun next() = act { sp.next(streamer) }
    fun previous() = act { sp.previous(streamer) }
    fun seek(seconds: Int) { position = seconds; act { sp.seek(streamer, seconds * 1000) } }
    fun enqueue(uris: List<String>) = act { uris.take(100).forEach { sp.enqueue(streamer, it) } }

    /**
     * Liked Songs from [t] (or the top). librespot refuses a bare list of tracks (it
     * wants a context), so this plays the Liked Songs collection as a context, and
     * falls back to the track's album.
     */
    fun playLiked(t: SpItem?) = act {
        val uid = sp.userId()
        try {
            if (uid == null) throw SpotifyException("No user ID")
            sp.play(streamer, context = "spotify:user:$uid:collection", offsetUri = t?.uri)
        } catch (e: SpotifyException) {
            val track = t ?: throw e
            sp.play(streamer, context = track.albumUri ?: throw e, offsetUri = track.uri)
        }
    }

    /** Plays a track from wherever it was listed: in its album when it has one. */
    fun playTrack(t: SpItem) = if (t.albumUri != null) playContext(t.albumUri, t.uri) else playList(listOf(t.uri))
}

/** Now playing for Spotify. librespot plays Spotify's Ogg Vorbis at 320 kb/s. */
internal fun spotifyView(s: SpotifySession, m: Music): NowView {
    val t = s.now?.item
    val out = m.output.takeIf { s.playing && m.cardOwner.startsWith("librespot") }
    val quality = "OGG 320" + (out?.let { " · " + khz(it.first) + "/" + it.second } ?: "")
    return NowView(t?.big ?: t?.art, t?.title, listOfNotNull(t?.subtitle, t?.albumTitle).joinToString(" · "), quality,
        s.position, (t?.durationMs ?: 0) / 1000, s.playing, s.problem,
        { s.toggle() }, { s.next() }, { s.previous() }, { s.seek(it) })
}

// --------------------------------------------------------------- navigation

internal sealed class SpView {
    data object Liked : SpView()
    data object Albums : SpView()
    data object Playlists : SpView()
    data object Artists : SpView()
    data object Recent : SpView()
    data class Album(val item: SpItem) : SpView()
    data class Artist(val item: SpItem) : SpView()
    data class Playlist(val item: SpItem) : SpView()
}

/** Where the Spotify library is: the pages opened, and the search. */
internal class SpotifyNav {
    val stack = mutableStateListOf<SpView>()
    var query by mutableStateOf("")
    var searched by mutableStateOf("")

    fun open(v: SpView) { stack.add(v) }

    fun back(): Boolean = when {
        stack.isNotEmpty() -> { stack.removeAt(stack.size - 1); true }
        query.isNotEmpty() || searched.isNotEmpty() -> { query = ""; searched = ""; true }
        else -> false
    }
}

private fun signIn(ctx: Context, sp: Spotify) {
    runCatching {
        CustomTabsIntent.Builder().setColorScheme(CustomTabsIntent.COLOR_SCHEME_DARK).build().launchUrl(ctx, sp.signInUri())
    }
}

// ------------------------------------------------------------------ screens

@Composable
internal fun SpotifyLibrary(s: SpotifySession, nav: SpotifyNav) {
    val ctx = LocalContext.current
    if (!s.sp.signedIn) {
        Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            if (!Spotify.configured) { Message("Spotify isn't set up in this build"); return@Column }
            Pill("SIGN IN", filled = true) { signIn(ctx, s.sp) }
            if (s.sp.problem.isNotEmpty()) Message(s.sp.problem)
        }
        return
    }
    val top = nav.stack.lastOrNull()
    Column(Modifier.fillMaxSize()) {
        if (s.problem.isNotEmpty()) Box(Modifier.padding(horizontal = 24.dp, vertical = 6.dp)) { Message(s.problem) }
        key(top ?: "home") {
            when (top) {
                null -> SpotifyHome(s, nav)
                SpView.Liked -> Liked(s, nav)
                SpView.Albums -> ItemList(s, nav, "albums") { s.sp.savedAlbums(it) }
                SpView.Playlists -> ItemList(s, nav, "playlists") { s.sp.playlists(it) }
                SpView.Artists -> ItemList(s, nav, "artists") { s.sp.followedArtists(it) }
                SpView.Recent -> Recent(s, nav)
                is SpView.Album -> AlbumPage(s, nav, top.item)
                is SpView.Artist -> ArtistPage(s, nav, top.item)
                is SpView.Playlist -> PlaylistPage(s, nav, top.item)
            }
        }
    }
}

@Composable
private fun SpotifyHome(s: SpotifySession, nav: SpotifyNav) {
    Column(Modifier.fillMaxSize()) {
        SearchField(nav.query, { nav.query = it; if (it.isEmpty()) nav.searched = "" }) { nav.searched = nav.query.trim() }
        LaunchedEffect(nav.query) {
            val q = nav.query.trim()
            if (q.length < 2) return@LaunchedEffect
            delay(450)
            nav.searched = q
        }
        if (nav.searched.isNotEmpty()) { Search(s, nav, nav.searched); return@Column }
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 24.dp)) {
            val rows = listOf("Liked Songs" to SpView.Liked, "Albums" to SpView.Albums, "Playlists" to SpView.Playlists,
                "Artists" to SpView.Artists, "Recently played" to SpView.Recent)
            itemsIndexed(rows) { i, (label, v) ->
                if (i > 0) Divider()
                Row(Modifier.fillMaxWidth().clickable { nav.open(v) }.padding(vertical = 18.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(label, style = Body.copy(fontWeight = FontWeight.Medium), modifier = Modifier.weight(1f))
                    Chevron()
                }
            }
        }
    }
}

/** A Spotify list loaded a page at a time as it scrolls. */
internal class Paged(private val load: suspend (String?) -> SpPage) {
    val items = mutableStateListOf<SpItem>()
    var failed by mutableStateOf<SpotifyException?>(null); private set
    var done by mutableStateOf(false); private set
    private var next: String? = null
    private var loading = false

    suspend fun more() {
        if (loading || done) return
        loading = true
        runCatching { load(next) }
            .onSuccess { p -> items.addAll(p.items); next = p.next; if (p.next == null || p.items.isEmpty()) done = true }
            .onFailure { failed = it as? SpotifyException ?: SpotifyException(it.message ?: "Couldn't read Spotify"); done = true }
        loading = false
    }
}

@Composable
private fun rememberPaged(key: Any, list: LazyListState, load: suspend (String?) -> SpPage): Paged {
    val p = remember(key) { Paged(load) }
    LaunchedEffect(p) { p.more() }
    NearEnd(list, p.items.size) { p.more() }
    return p
}

private fun LazyListScope.failure(p: Paged, what: String = "Couldn't read Spotify") {
    p.failed?.let { e -> item { Box(Modifier.padding(24.dp)) { Message(if (e.code == 403 || e.code == 404) what else e.message ?: what) } } }
}

@Composable
private fun ItemList(s: SpotifySession, nav: SpotifyNav, key: String, load: suspend (String?) -> SpPage) {
    val list = rememberLazyListState()
    val p = rememberPaged(key, list, load)
    LazyColumn(Modifier.fillMaxSize(), state = list) {
        itemsIndexed(p.items, key = { i, e -> "$i:${e.id}" }) { _, e -> ItemRow(s, nav, e) }
        failure(p)
    }
}

@Composable
private fun Liked(s: SpotifySession, nav: SpotifyNav) {
    val list = rememberLazyListState()
    val p = rememberPaged("liked", list) { s.sp.likedSongs(it) }
    LazyColumn(Modifier.fillMaxSize(), state = list) {
        if (p.items.isNotEmpty()) item {
            Row(Modifier.padding(horizontal = 24.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Pill("PLAY", filled = true) { s.playLiked(null) }
            }
        }
        itemsIndexed(p.items, key = { i, e -> "$i:${e.id}" }) { i, t ->
            TrackRow(s, nav, t, numbered = false) { s.playLiked(t) }
        }
        failure(p)
    }
}

@Composable
private fun Recent(s: SpotifySession, nav: SpotifyNav) {
    val items = remember { mutableStateListOf<SpItem>() }
    var failed by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(Unit) { runCatching { s.sp.recent() }.onSuccess { items.addAll(it) }.onFailure { failed = it.message } }
    LazyColumn(Modifier.fillMaxSize()) {
        itemsIndexed(items, key = { i, e -> "$i:${e.id}" }) { _, t -> TrackRow(s, nav, t, numbered = false) { s.playTrack(t) } }
        failed?.let { item { Box(Modifier.padding(24.dp)) { Message(it) } } }
    }
}

@Composable
private fun Search(s: SpotifySession, nav: SpotifyNav, q: String) {
    var found by remember(q) { mutableStateOf<Spotify.Found?>(null) }
    var failed by remember(q) { mutableStateOf<String?>(null) }
    LaunchedEffect(q) { runCatching { s.sp.search(q) }.onSuccess { found = it }.onFailure { failed = it.message } }
    val f = found
    LazyColumn(Modifier.fillMaxSize()) {
        failed?.let { item { Box(Modifier.padding(24.dp)) { Message(it) } } }
        if (f == null) return@LazyColumn
        if (f.albums.isEmpty() && f.artists.isEmpty() && f.tracks.isEmpty() && f.playlists.isEmpty()) item {
            Box(Modifier.padding(24.dp)) { Message("Nothing for “$q”") }
        }
        if (f.tracks.isNotEmpty()) item { Heading("TRACKS") }
        itemsIndexed(f.tracks, key = { i, e -> "t$i:${e.id}" }) { _, t -> TrackRow(s, nav, t, numbered = false) { s.playTrack(t) } }
        if (f.albums.isNotEmpty()) item { Heading("ALBUMS") }
        itemsIndexed(f.albums, key = { i, e -> "a$i:${e.id}" }) { _, e -> ItemRow(s, nav, e) }
        if (f.artists.isNotEmpty()) item { Heading("ARTISTS") }
        itemsIndexed(f.artists, key = { i, e -> "r$i:${e.id}" }) { _, e -> ItemRow(s, nav, e) }
        if (f.playlists.isNotEmpty()) item { Heading("PLAYLISTS") }
        itemsIndexed(f.playlists, key = { i, e -> "p$i:${e.id}" }) { _, e -> ItemRow(s, nav, e) }
    }
}

@Composable
private fun Header(item: SpItem, shape: GShape = Shape, pills: @Composable () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp).padding(top = 8.dp, bottom = 12.dp)) {
        Row(verticalAlignment = Alignment.Bottom) {
            Art(item.big ?: item.art, Modifier.size(132.dp).border(1.dp, Line, shape), shape, px = 512)
            Spacer(Modifier.width(16.dp))
            Column(Modifier.weight(1f)) {
                Text(item.title, style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold), maxLines = 3, overflow = TextOverflow.Ellipsis)
                item.subtitle?.let {
                    Spacer(Modifier.height(4.dp))
                    Text(it, style = Body.copy(color = Muted, fontSize = 14.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        Spacer(Modifier.height(14.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) { pills() }
    }
}

@Composable
private fun AlbumPage(s: SpotifySession, nav: SpotifyNav, start: SpItem) {
    var album by remember { mutableStateOf(start) }
    var saved by remember { mutableStateOf<Boolean?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(start.id) {
        runCatching { s.sp.album(start.id) }.getOrNull()?.let { album = it }
        saved = runCatching { s.sp.isSaved(start.id) }.getOrNull()
    }
    val list = rememberLazyListState()
    val p = rememberPaged("album:${start.id}", list) { s.sp.albumTracks(start.id, it) }
    LazyColumn(Modifier.fillMaxSize(), state = list) {
        item {
            Header(album) {
                Pill("PLAY", filled = true) { s.playContext(album.uri) }
                Pill("QUEUE") { s.enqueue(p.items.map { it.uri }) }
                saved?.let { on ->
                    Pill(if (on) "SAVED" else "SAVE") {
                        scope.launch { runCatching { s.sp.setSaved(start.id, !on) }.onSuccess { saved = !on } }
                    }
                }
            }
        }
        itemsIndexed(p.items, key = { i, e -> "$i:${e.id}" }) { _, t -> TrackRow(s, nav, t, numbered = true, inAlbum = true) { s.playContext(album.uri, t.uri) } }
        failure(p)
    }
}

@Composable
private fun PlaylistPage(s: SpotifySession, nav: SpotifyNav, pl: SpItem) {
    val list = rememberLazyListState()
    val p = rememberPaged("playlist:${pl.id}", list) { s.sp.playlistTracks(pl.id, it) }
    LazyColumn(Modifier.fillMaxSize(), state = list) {
        item { Header(pl) { Pill("PLAY", filled = true) { s.playContext(pl.uri) } } }
        itemsIndexed(p.items, key = { i, e -> "$i:${e.id}" }) { _, t -> TrackRow(s, nav, t, numbered = false) { s.playContext(pl.uri, t.uri) } }
        // Development-mode apps may only list tracks of playlists you own or collaborate on.
        failure(p, "Track list not available")
    }
}

@Composable
private fun ArtistPage(s: SpotifySession, nav: SpotifyNav, start: SpItem) {
    var artist by remember { mutableStateOf(start) }
    val top = remember { mutableStateListOf<SpItem>() }
    val albums = remember { mutableStateListOf<SpItem>() }
    var failed by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(start.id) {
        runCatching { s.sp.artist(start.id) }.getOrNull()?.let { artist = it }
        runCatching { s.sp.topTracks(start.id) }.onSuccess { top.addAll(it.take(10)) }
        runCatching { s.sp.artistAlbums(start.id) }.onSuccess { albums.addAll(it) }.onFailure { failed = it.message }
    }
    val full = albums.filter { it.albumType != "single" }
    val singles = albums.filter { it.albumType == "single" }
    LazyColumn(Modifier.fillMaxSize()) {
        item { Header(artist, CircleShape) { Pill("PLAY", filled = true) { s.playContext(artist.uri) } } }
        if (top.isNotEmpty()) item { Heading("TOP TRACKS") }
        itemsIndexed(top, key = { i, e -> "t$i:${e.id}" }) { _, t -> TrackRow(s, nav, t, numbered = false) { s.playTrack(t) } }
        if (full.isNotEmpty()) item { Heading("ALBUMS") }
        itemsIndexed(full, key = { i, e -> "a$i:${e.id}" }) { _, e -> ItemRow(s, nav, e, hideArtist = true) }
        if (singles.isNotEmpty()) item { Heading("SINGLES") }
        itemsIndexed(singles, key = { i, e -> "s$i:${e.id}" }) { _, e -> ItemRow(s, nav, e, hideArtist = true) }
        failed?.let { item { Box(Modifier.padding(24.dp)) { Message(it) } } }
    }
}

// --------------------------------------------------------------------- rows

@Composable
private fun SpMenu(open: Boolean, dismiss: () -> Unit, actions: List<Pair<String, () -> Unit>>) {
    DropdownMenu(expanded = open, onDismissRequest = dismiss, containerColor = MenuGround, shape = Shape,
        border = BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
        actions.forEach { (label, action) ->
            DropdownMenuItem(text = { Text(label, style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) }, onClick = { dismiss(); action() })
        }
    }
}

/** An album, playlist or artist: opens its page; long-press plays it. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ItemRow(s: SpotifySession, nav: SpotifyNav, e: SpItem, hideArtist: Boolean = false) {
    var menu by remember { mutableStateOf(false) }
    val open = {
        nav.open(when (e.kind) {
            SpKind.Artist -> SpView.Artist(e)
            SpKind.Playlist -> SpView.Playlist(e)
            else -> SpView.Album(e)
        })
    }
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = open, onLongClick = { menu = true }).padding(horizontal = 24.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Art(e.art, Modifier.size(48.dp), if (e.kind == SpKind.Artist) CircleShape else Thumb, px = 160)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                Text(e.title, style = Body.copy(fontWeight = FontWeight.Medium), maxLines = 1, overflow = TextOverflow.Ellipsis)
                e.subtitle?.takeIf { !hideArtist }?.let {
                    Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Chevron()
        }
        SpMenu(menu, { menu = false }, listOf("Play" to { s.playContext(e.uri) }))
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun TrackRow(s: SpotifySession, nav: SpotifyNav, t: SpItem, numbered: Boolean, inAlbum: Boolean = false, onPlay: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val now = s.here && s.now?.item?.id == t.id
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = onPlay, onLongClick = { menu = true }).padding(horizontal = 24.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (numbered) {
                Box(Modifier.width(30.dp)) {
                    if (now) LiveWave(s.playing, width = 18.dp, height = 8.dp, color = Brass)
                    else Text(t.trackNo?.toString() ?: "", style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp))
                }
            } else {
                Art(t.art, Modifier.size(44.dp), Thumb, px = 160)
                Spacer(Modifier.width(14.dp))
            }
            Column(Modifier.weight(1f)) {
                Text(t.title, style = Body.copy(color = if (now) Brass else Ink), maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (!numbered) listOfNotNull(t.subtitle, t.albumTitle).joinToString(" · ").takeIf { it.isNotEmpty() }?.let {
                    Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            if (t.durationMs > 0) Text(clock(t.durationMs / 1000), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp))
        }
        val actions = buildList<Pair<String, () -> Unit>> {
            add("Play" to onPlay)
            add("Add to queue" to { s.enqueue(listOf(t.uri)) })
            if (!inAlbum && t.albumId != null && t.albumUri != null)
                add("Go to album" to { nav.open(SpView.Album(SpItem(SpKind.Album, t.albumId, t.albumUri, t.albumTitle ?: "", t.subtitle, t.art, t.big))) })
        }
        SpMenu(menu, { menu = false }, actions)
    }
}

// -------------------------------------------------------------------- queue

/** Up next on Spotify. Spotify's API can add to its queue but not reorder or remove. */
@Composable
internal fun SpotifyQueue(s: SpotifySession) {
    LaunchedEffect(s.now?.item?.id) { s.loadQueue() }
    LazyColumn(Modifier.fillMaxSize()) {
        s.now?.item?.let { t -> item { QueueRow(t, now = true, playing = s.playing) } }
        itemsIndexed(s.queue, key = { i, e -> "$i:${e.id}" }) { _, t -> QueueRow(t, now = false, playing = false) }
    }
}

@Composable
private fun QueueRow(t: SpItem, now: Boolean, playing: Boolean) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Art(t.art, Modifier.size(44.dp), Thumb, px = 160)
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(t.title, style = Body.copy(color = if (now) Brass else Ink), maxLines = 1, overflow = TextOverflow.Ellipsis)
            t.subtitle?.let { Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
        if (now) LiveWave(playing, width = 18.dp, height = 8.dp, color = Brass)
        else if (t.durationMs > 0) Text(clock(t.durationMs / 1000), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp))
    }
}
