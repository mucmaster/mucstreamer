package com.mucstream.provision

import android.content.Context
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyItemScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.zIndex
import kotlinx.coroutines.launch

/** Whether something is a favorite, and what puts it in or takes it out. */
internal class FavoriteAction(val on: Boolean, val toggle: () -> Unit)

/** The favorite action for [e] from the library [udn]; null when it can't be one. [prepare] completes it (its cover) before it is added. */
@Composable
internal fun Music.favoriteAction(e: Entry, udn: String = "", prepare: (suspend (Entry) -> Entry)? = null): FavoriteAction? {
    val scope = rememberCoroutineScope()
    if (!favorites.known || !Favorites.can(e)) return null
    val on = favorites.of(e, udn) != null
    return FavoriteAction(on) {
        if (on || prepare == null) favorites.toggle(e, udn) else scope.launch { favorites.toggle(prepare(e), udn) }
    }
}

@Composable
internal fun Heart(a: FavoriteAction) {
    Box(
        Modifier.size(36.dp).clickable(onClick = a.toggle)
            .semantics { contentDescription = if (a.on) "Remove from favorites" else "Add to favorites" },
        contentAlignment = Alignment.Center,
    ) { IconCanvas(if (a.on) Icon.HeartFull else Icon.Heart, if (a.on) Brass else Muted, 20.dp) }
}

@Composable
internal fun Heart(m: Music, e: Entry, udn: String = "") { m.favoriteAction(e, udn)?.let { Heart(it) } }

/**
 * This streamer's favorite albums or tracks, a tab each; the phone remembers the last one shown. EDIT shows a handle to drag each by within its list
 * (or long-press the row and drag), and a cross to take it out. [onOpen] shows an album in its library (null: Dropbox).
 */
@Composable
internal fun FavoritesPage(m: Music, db: Dropbox, onOpen: (Favorite, LibraryRef?) -> Unit) {
    val favs = m.favorites
    val scope = rememberCoroutineScope()
    var editing by remember { mutableStateOf(false) }
    val prefs = LocalContext.current.let { c -> remember(c) { c.getSharedPreferences("player", Context.MODE_PRIVATE) } }
    var albums by remember { mutableStateOf(prefs.getBoolean("favorite_albums", true)) }
    val lists = listOf(rememberLazyListState(), rememberLazyListState())   // each tab keeps its place
    val list = if (albums) lists[0] else lists[1]
    val drag = remember(favs, list) { Reorder(favs, list) }
    LaunchedEffect(favs) { favs.load() }
    DisposableEffect(drag) { onDispose { drag.end() } }
    // While a row is held near the top or bottom edge, the list scrolls under it.
    LaunchedEffect(drag, drag.held != null) {
        while (drag.held != null) { withFrameNanos { }; drag.edge().let { if (it != 0f) { list.scrollBy(it); drag.settle() } } }
    }

    fun usable(f: Favorite) = if (f.dropbox) db.signedIn else f.available
    val prepare = { e: Entry -> if (Favorites.isDropbox(e)) db.prepare(e) else e }
    fun tracksOf(f: Favorite, then: (List<Entry>) -> Unit) {
        if (!f.album) return then(listOf(f.entry))
        scope.launch {
            runCatching {
                if (f.dropbox) tracksUnder(db, DbItem(f.entry.id.removePrefix(DbParse.ID), f.entry.title, true))
                else m.tracksUnder(m.server(m.libraries.first { it.udn == f.udn }), f.entry)
            }.onSuccess(then)
        }
    }
    fun open(f: Favorite) {
        if (f.album) {
            if (f.dropbox) onOpen(f, null) else m.libraries.firstOrNull { it.udn == f.udn }?.let { onOpen(f, it) }
        } else {
            // From this track on, as in any list of tracks.
            val tracks = favs.items.filter { !it.album && usable(it) }
            m.playNow(tracks.map { it.entry }, tracks.indexOf(f).coerceAtLeast(0), prepare)
        }
    }

    Column(Modifier.fillMaxSize()) {
        val rows = favs.items.filter { it.album == albums }
        Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp)) {
            listOf("ALBUMS" to true, "TRACKS" to false).forEach { (title, which) ->
                val on = albums == which
                Text(title, style = Caps.copy(color = if (on) Brass else Muted),
                    modifier = Modifier.selectable(on, role = Role.Tab) {
                        albums = which
                        prefs.edit().putBoolean("favorite_albums", which).apply()
                    }.padding(vertical = 10.dp))
                Spacer(Modifier.width(20.dp))
            }
            Spacer(Modifier.weight(1f))
            if (rows.isNotEmpty()) Text(if (editing) "DONE" else "EDIT", style = Caps.copy(color = if (editing) Brass else Muted),
                modifier = Modifier.clickable { editing = !editing }.padding(vertical = 10.dp))
        }
        if (favs.problem.isNotEmpty()) Box(Modifier.padding(horizontal = 24.dp, vertical = 8.dp)) { Message(favs.problem) }
        if (rows.isEmpty()) Box(Modifier.padding(24.dp)) {
            Text(if (albums) "No favorite albums" else "No favorite tracks", style = Body.copy(color = Muted))
        }
        key(albums) {
            LazyColumn(Modifier.fillMaxSize(), state = list) {
                items(rows, key = { it.fav }) { f ->
                    FavoriteRow(f, m, usable(f), if (editing) drag else null, { open(f) },
                        next = { tracksOf(f) { m.playNext(it, prepare) } },
                        queue = { tracksOf(f) { m.addToQueue(it, prepare) } },
                        play = { if (f.album) tracksOf(f) { m.playNow(it, 0, prepare) } else open(f) })
                }
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun LazyItemScope.FavoriteRow(f: Favorite, m: Music, usable: Boolean, drag: Reorder?, onOpen: () -> Unit,
                                      play: () -> Unit, next: () -> Unit, queue: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val e = f.entry
    val held = drag?.held == f.fav
    val now = !f.album && m.current?.let { c -> Favorites.keys(c, "").first() == Favorites.keys(e, "").first() } == true
    // The held row follows the finger; the others slide out of its way.
    Box(if (held) Modifier.zIndex(1f).graphicsLayer { translationY = drag!!.offset } else Modifier.animateItem()) {
        Row(
            Modifier.fillMaxWidth().background(if (held) MenuGround else Color.Transparent)
                .then(if (drag != null) Modifier
                      else Modifier.combinedClickable(onClick = { if (usable) onOpen() }, onLongClick = { menu = true }))
                .padding(horizontal = 24.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (drag != null) {
                Box(
                    Modifier.size(width = 36.dp, height = 44.dp).semantics { contentDescription = "Move" }.pointerInput(drag, f.fav) {
                        // The handle has no other use, so the row is held from the first touch.
                        awaitEachGesture {
                            val down = awaitFirstDown()
                            down.consume()
                            drag.start(f.fav)
                            try {
                                drag(down.id) { drag.by(it.positionChange().y); it.consume() }
                            } finally { drag.end() }
                        }
                    },
                    contentAlignment = Alignment.CenterStart,
                ) { IconCanvas(Icon.Drag, Muted, 18.dp) }
            }
            Row(
                Modifier.weight(1f).alpha(if (usable) 1f else 0.4f).then(if (drag == null) Modifier else Modifier.pointerInput(drag, f.fav) {
                    detectDragGesturesAfterLongPress(onDragStart = { drag.start(f.fav) }, onDragEnd = { drag.end() }, onDragCancel = { drag.end() }) { change, by ->
                        change.consume()
                        drag.by(by.y)
                    }
                }),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Art(e.art, Modifier.size(44.dp), Thumb, px = 160)
                Spacer(Modifier.width(14.dp))
                Column(Modifier.weight(1f)) {
                    Text(e.title, style = Body.copy(color = if (now) Brass else Ink, fontWeight = if (f.album) FontWeight.Medium else null),
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    listOfNotNull(e.artist, e.album.takeIf { !f.album }).joinToString(" · ").ifEmpty { if (f.dropbox) "Dropbox" else "" }
                        .takeIf { it.isNotEmpty() }?.let {
                            Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                }
            }
            when {
                drag != null -> Box(Modifier.size(36.dp).clickable { m.favorites.remove(f) }.semantics { contentDescription = "Remove" },
                    contentAlignment = Alignment.CenterEnd) { IconCanvas(Icon.Close, Muted, 12.dp) }
                f.album -> if (usable) Chevron()
                now -> LiveWave(m.playing, width = 18.dp, height = 8.dp, color = Brass)
                else -> e.seconds?.let { Text(clock(it), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 12.sp)) }
            }
        }
        if (usable) Actions(menu, { menu = false }, play, next, queue, FavoriteAction(true) { m.favorites.remove(f) })
        else RemoveOnly(menu, { menu = false }) { m.favorites.remove(f) }
    }
}

/** The long-press menu of a favorite that can't play now. */
@Composable
private fun RemoveOnly(open: Boolean, dismiss: () -> Unit, remove: () -> Unit) {
    androidx.compose.material3.DropdownMenu(expanded = open, onDismissRequest = dismiss, containerColor = MenuGround, shape = Shape,
        border = androidx.compose.foundation.BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
        androidx.compose.material3.DropdownMenuItem(
            text = { Text("Remove from favorites", style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) },
            onClick = { dismiss(); remove() })
    }
}

/** Dragging a row of the favorites to another place among its kind: albums stay with albums. */
private class Reorder(private val favs: Favorites, private val list: LazyListState) {
    /** The favorite being dragged, and how far it is drawn from its place in the list. */
    var held by mutableStateOf<String?>(null); private set
    var offset by mutableFloatStateOf(0f); private set
    private var moved = false
    /** After a trade, the held row's new index: until the list is laid out again its measures are the old ones. */
    private var expected = -1

    private fun row(key: Any?) = list.layoutInfo.visibleItemsInfo.firstOrNull { it.key == key }

    fun start(fav: String) { end(); held = fav; offset = 0f; moved = false; expected = -1; favs.dragging = true }

    fun by(dy: Float) { offset += dy; settle() }

    /** Takes the place of the furthest row whose middle the held one's edge has passed: half a row is enough. */
    fun settle() {
        val me = row(held) ?: return
        if (expected >= 0 && me.index != expected) return
        expected = -1
        val from = favs.items.indexOfFirst { it.fav == held }
        if (from < 0) return
        val top = me.offset + offset
        val kind = list.layoutInfo.visibleItemsInfo.filter { r -> favs.items.any { it.fav == r.key && it.album == favs.items[from].album } }
        val other = kind.lastOrNull { it.index > me.index && top + me.size > it.offset + it.size / 2f }
            ?: kind.firstOrNull { it.index < me.index && top < it.offset + it.size / 2f }
            ?: return
        // The list keeps its first row in view by key: if that row moves, hold the scroll where it is.
        val first = list.firstVisibleItemIndex
        if (me.index == first || other.index == first) list.requestScrollToItem(first, list.firstVisibleItemScrollOffset)
        val to = favs.items.indexOfFirst { it.fav == other.key }
        favs.items.add(to, favs.items.removeAt(from))
        offset += me.offset - (if (other.index > me.index) other.offset + other.size - me.size else other.offset)
        expected = other.index
        moved = true
    }

    /** How far to scroll this frame: the held row is over the top or bottom edge. */
    fun edge(): Float {
        val me = row(held) ?: return 0f
        val top = me.offset + offset
        val view = list.layoutInfo
        return when {
            top < view.viewportStartOffset -> -12f
            top + me.size > view.viewportEndOffset -> 12f
            else -> 0f
        }
    }

    fun end() {
        val fav = held ?: return
        held = null; offset = 0f
        favs.dropped(fav, moved)
    }
}
