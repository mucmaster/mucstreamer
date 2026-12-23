package com.mucstream.provision

import android.content.Context
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.AwaitPointerEventScope
import androidx.compose.ui.input.pointer.PointerEventTimeoutCancellationException
import androidx.compose.ui.input.pointer.PointerInputChange
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.onLongClick
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.zIndex
import kotlinx.coroutines.launch

/** One list something can be saved to: whether it is in it, and what puts it in or takes it out. */
internal class SaveTo(val name: String, val on: Boolean, val toggle: () -> Unit)

/** Where something can be saved: the favorites, then the tabs their owner made. */
internal class FavoriteAction(val lists: List<SaveTo>) {
    val on = lists.any { it.on }
}

/** The favorite action for [e] from the library [udn]; null when it can't be one. [prepare] completes it (its cover) before it is added. */
@Composable
internal fun Music.favoriteAction(e: Entry, udn: String = "", prepare: (suspend (Entry) -> Entry)? = null): FavoriteAction? {
    val scope = rememberCoroutineScope()
    if (!favorites.known || !Favorites.can(e)) return null
    return FavoriteAction(favorites.lists.map { l ->
        val on = l.of(e, udn) != null
        SaveTo(l.name, on) {
            if (on || prepare == null) favorites.toggle(e, udn, l) else scope.launch { favorites.toggle(prepare(e), udn, l) }
        }
    })
}

/** Filled while it is saved anywhere. With tabs, a tap asks which list. */
@Composable
internal fun Heart(a: FavoriteAction) {
    var menu by remember { mutableStateOf(false) }
    Box(
        Modifier.size(36.dp).clickable { if (a.lists.size > 1) menu = true else a.lists[0].toggle() }
            .semantics { contentDescription = if (a.on) "Remove from Anthology" else "Add to Anthology" },
        contentAlignment = Alignment.Center,
    ) {
        IconCanvas(if (a.on) Icon.HeartFull else Icon.Heart, if (a.on) Brass else Muted, 20.dp)
        SaveMenu(menu, { menu = false }, a)
    }
}

@Composable
internal fun Heart(m: Music, e: Entry, udn: String = "") { m.favoriteAction(e, udn)?.let { Heart(it) } }

/** The lists something can be saved to, those it is in marked with a heart. */
@Composable
internal fun SaveMenu(open: Boolean, dismiss: () -> Unit, a: FavoriteAction) {
    DropdownMenu(expanded = open, onDismissRequest = dismiss, containerColor = MenuGround, shape = Shape,
        border = BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
        a.lists.forEach { l ->
            DropdownMenuItem(
                modifier = Modifier.semantics { selected = l.on },
                leadingIcon = { IconCanvas(if (l.on) Icon.HeartFull else Icon.Heart, if (l.on) Brass else Muted, 16.dp) },
                text = { Text(l.name, style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                onClick = { dismiss(); l.toggle() })
        }
    }
}

private const val ALBUMS = "album"
private const val TRACKS = "track"

/**
 * This streamer's favorites: a tab of albums, one of tracks, and those its owner made (+). The phone remembers
 * the last one shown. EDIT shows a handle to drag each row by within its list (or long-press the row and drag),
 * a cross to take it out, and a tab's RENAME and DELETE. Otherwise a held row can be dragged to another tab;
 * tapped twice and held, it is copied ([Sending]). [onOpen] shows an album in its library (null: Dropbox).
 */
@Composable
internal fun FavoritesPage(m: Music, db: Dropbox, onOpen: (Favorite, LibraryRef?) -> Unit) {
    val favs = m.favorites
    val scope = rememberCoroutineScope()
    var editing by remember { mutableStateOf(false) }
    val prefs = LocalContext.current.let { c -> remember(c) { c.getSharedPreferences("player", Context.MODE_PRIVATE) } }
    var picked by remember { mutableStateOf(prefs.getString("favorites_tab", null) ?: ALBUMS) }
    fun pick(tab: String) { picked = tab; prefs.edit().putString("favorites_tab", tab).apply() }
    val own = favs.tabs.firstOrNull { it.id == picked }
    val tab = if (own != null || picked == TRACKS) picked else ALBUMS   // the one picked may have been deleted
    val saved = own ?: favs.lists[0]
    val places = remember { HashMap<String, LazyListState>() }          // each tab keeps its place
    val list = places.getOrPut(tab) { LazyListState() }
    val drag = remember(favs, saved, list) { Reorder(favs, saved, list) }
    val sending = remember(favs, tab) { Sending() }
    var naming by remember { mutableStateOf<Saved?>(null) }             // no id: a new tab
    var deleting by remember { mutableStateOf<Saved?>(null) }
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
            val tracks = saved.items.filter { !it.album && usable(it) }
            m.playNow(tracks.map { it.entry }, tracks.indexOf(f).coerceAtLeast(0), prepare)
        }
    }

    Box(Modifier.fillMaxSize().onGloballyPositioned { sending.page = it.boundsInRoot() }) {
        Column(Modifier.fillMaxSize()) {
            val rows = if (own != null) own.items.toList() else favs.items.filter { it.album == (tab == ALBUMS) }
            Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp), verticalAlignment = Alignment.CenterVertically) {
                val scroll = rememberScrollState()
                Row(Modifier.weight(1f).horizontalScroll(scroll), verticalAlignment = Alignment.CenterVertically) {
                    (listOf(ALBUMS to "ALBUMS", TRACKS to "TRACKS") + favs.tabs.map { it.id to it.name.uppercase() }).forEach { (id, title) ->
                        val on = id == tab
                        val view = remember { BringIntoViewRequester() }
                        // Again when the room changes, as when EDIT appears beside the names.
                        LaunchedEffect(on, scroll.viewportSize, scroll.maxValue) { if (on) view.bringIntoView() }
                        Text(title, style = Caps.copy(color = if (on) Brass else Muted), maxLines = 1,
                            modifier = Modifier.bringIntoViewRequester(view).selectable(on, role = Role.Tab) { pick(id) }.padding(vertical = 10.dp))
                        Spacer(Modifier.width(20.dp))
                    }
                    if (favs.tabbed) Text("+", style = Body.copy(color = Muted, fontSize = 18.sp),
                        modifier = Modifier.clickable { naming = Saved("", "") }.semantics { contentDescription = "New tab" }
                            .padding(horizontal = 8.dp, vertical = 4.dp))
                }
                if (rows.isNotEmpty() || own != null) Text(if (editing) "DONE" else "EDIT", style = Caps.copy(color = if (editing) Brass else Muted),
                    modifier = Modifier.clickable { editing = !editing }.padding(start = 16.dp, top = 10.dp, bottom = 10.dp))
            }
            if (editing && own != null) Row(Modifier.padding(horizontal = 24.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Pill("RENAME") { naming = own }
                Pill("DELETE") { deleting = own }
            }
            if (favs.problem.isNotEmpty()) Box(Modifier.padding(horizontal = 24.dp, vertical = 8.dp)) { Message(favs.problem) }
            if (rows.isEmpty()) Box(Modifier.padding(24.dp)) {
                Text(if (own != null) "Nothing here yet" else if (tab == ALBUMS) "No albums yet" else "No tracks yet", style = Body.copy(color = Muted))
            }
            key(tab) {
                LazyColumn(Modifier.fillMaxSize(), state = list) {
                    items(rows, key = { it.fav }) { f ->
                        FavoriteRow(f, m, usable(f), if (editing) drag else null, if (favs.tabs.isNotEmpty()) sending else null, { open(f) },
                            next = { tracksOf(f) { m.playNext(it, prepare) } },
                            queue = { tracksOf(f) { m.addToQueue(it, prepare) } },
                            play = { if (f.album) tracksOf(f) { m.playNow(it, 0, prepare) } else open(f) })
                    }
                }
            }
        }
        SendTargets(sending, favs.lists.filter { it !== saved }) { f, to, copy -> favs.send(f, to, copy) }
    }

    naming?.let { t ->
        TabName(t.name, favs.tabs.filter { it !== t }.map { it.name }, { naming = null }) { name ->
            if (t.id.isEmpty()) favs.addTab(name) { pick(it) } else favs.renameTab(t, name)
        }
    }
    deleting?.let { t ->
        AlertDialog(
            onDismissRequest = { deleting = null }, containerColor = Surface, shape = Shape,
            title = { Text("Delete ${t.name}?", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
            confirmButton = { TextButton(onClick = { favs.removeTab(t); deleting = null }) { Text("DELETE", style = Caps.copy(color = Brass)) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("CANCEL", style = Caps) } },
        )
    }
}

/**
 * What has played on this streamer since 3:30 this morning, the latest first. A held row can be dragged to the Anthology or
 * a tab of its owner's; tapped twice and held, it is copied. Nothing can be put here.
 */
@Composable
internal fun PlayedPage(m: Music, db: Dropbox) {
    val favs = m.favorites
    val sending = remember(favs) { Sending() }
    val prepare = { e: Entry -> if (Favorites.isDropbox(e)) db.prepare(e) else e }
    fun usable(f: Favorite) = if (f.dropbox) db.signedIn else f.available
    Box(Modifier.fillMaxSize().onGloballyPositioned { sending.page = it.boundsInRoot() }) {
        Column(Modifier.fillMaxSize()) {
            val rows = favs.played.items.toList()
            Text(Favorites.PLAYED.uppercase(), style = Caps.copy(color = Brass), modifier = Modifier.padding(horizontal = 24.dp, vertical = 10.dp))
            if (favs.problem.isNotEmpty()) Box(Modifier.padding(horizontal = 24.dp, vertical = 8.dp)) { Message(favs.problem) }
            if (rows.isEmpty()) Box(Modifier.padding(24.dp)) { Text("Nothing yet", style = Body.copy(color = Muted)) }
            LazyColumn(Modifier.fillMaxSize()) {
                items(rows, key = { it.fav }) { f ->
                    val play = { rows.filter(::usable).let { m.playNow(it.map { t -> t.entry }, it.indexOf(f).coerceAtLeast(0), prepare) } }
                    FavoriteRow(f, m, usable(f), null, sending, play, play = play,
                        next = { m.playNext(listOf(f.entry), prepare) }, queue = { m.addToQueue(listOf(f.entry), prepare) })
                }
            }
        }
        SendTargets(sending, favs.lists, "Anthology") { f, to, copy -> favs.send(f, to, copy) }
    }
}

/** Whether [f] is the track that is playing. */
private fun isNow(m: Music, f: Favorite) =
    !f.album && m.current?.let { c -> Favorites.keys(c, "").first() == Favorites.keys(f.entry, "").first() } == true

/** Asks for a tab's name: a new one ([name] empty), or another for one there is. */
@Composable
private fun TabName(name: String, others: List<String>, dismiss: () -> Unit, save: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf(name) }
    val now = text.trim()
    val ok = now.isNotEmpty() && now != name && (others + listOf("Anthology", "Albums", "Tracks", Favorites.PLAYED)).none { it.equals(now, ignoreCase = true) }
    AlertDialog(
        onDismissRequest = dismiss, containerColor = Surface, shape = Shape,
        title = { Text(if (name.isEmpty()) "New tab" else "Rename $name", style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold)) },
        text = {
            OutlinedTextField(value = text, onValueChange = { text = it.take(40) }, singleLine = true, textStyle = Body.copy(fontSize = 16.sp),
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                shape = Shape, colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = Brass, unfocusedBorderColor = LineStrong,
                    focusedTextColor = Ink, unfocusedTextColor = Ink, cursorColor = Brass), modifier = Modifier.fillMaxWidth())
        },
        confirmButton = {
            TextButton(onClick = { save(now); dismiss() }, enabled = ok) {
                Text(if (name.isEmpty()) "ADD" else "RENAME", style = Caps.copy(color = if (ok) Brass else Muted))
            }
        },
        dismissButton = { TextButton(onClick = dismiss) { Text("CANCEL", style = Caps) } },
    )
}

/** A row held to be moved, or copied, to another tab: the row, where the finger is, and where the tabs are (in the window). */
private class Sending {
    var held by mutableStateOf<Favorite?>(null); private set
    var copy by mutableStateOf(false); private set
    var at by mutableStateOf(Offset.Zero); private set
    /** The finger has moved: until then, letting go opens the row's menu. */
    var moved by mutableStateOf(false); private set
    var page by mutableStateOf(Rect.Zero)
    /** The tabs show on the half of the page away from the finger, so that it isn't over one yet. */
    var low by mutableStateOf(false); private set
    val places = HashMap<Saved, Rect>()
    /** Where the panel with the tabs is. */
    var panel by mutableStateOf(Rect.Zero)
    /** The tab the finger is on, or nearest to while it is anywhere on the panel or past it to the edge of the page. */
    var over by mutableStateOf<Saved?>(null); private set
    var drop: (Favorite, Saved, Boolean) -> Unit = { _, _, _ -> }
    private var from = Offset.Zero
    private var tapped: String? = null
    private var tappedAt = 0L

    /** A tap that did its work: a hold on the same row soon after was meant as tapping twice. */
    fun tapped(f: Favorite, time: Long) { tapped = f.fav; tappedAt = time }
    fun justTapped(f: Favorite, time: Long) = tapped == f.fav && time - tappedAt < 1000

    fun lift(f: Favorite, copy: Boolean, at: Offset) {
        places.clear(); panel = Rect.Zero
        held = f; this.copy = copy; this.at = at; from = at; moved = false; over = null
        low = at.y < page.center.y
    }

    fun to(at: Offset, slop: Float) {
        this.at = at
        if ((at - from).getDistance() > slop) moved = true
        over = if (!onPanel) null else places.entries.minByOrNull { (_, r) ->
            (at - Offset(at.x.coerceIn(r.left, r.right), at.y.coerceIn(r.top, r.bottom))).getDistance()
        }?.key
    }

    val onPanel get() = !panel.isEmpty && if (low) at.y >= panel.top else at.y <= panel.bottom

    /** Lets go; true if the finger never moved. */
    fun end(cancelled: Boolean = false): Boolean {
        val f = held ?: return false
        val to = over
        held = null
        if (!cancelled && to != null) drop(f, to, copy)
        return !cancelled && !moved
    }
}

/** While a row is held and moved: the tabs it can go to, and its title under the finger. [main]: what to call the favorites;
 *  on their own page they show as two tabs, and the row goes to the one of its kind. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun BoxScope.SendTargets(s: Sending, to: List<Saved>, main: String? = null, drop: (Favorite, Saved, Boolean) -> Unit) {
    SideEffect { s.drop = drop }
    val f = s.held ?: return
    if (!s.moved) return
    Column(
        Modifier.align(if (s.low) Alignment.BottomCenter else Alignment.TopCenter).fillMaxWidth()
            .onGloballyPositioned { s.panel = it.boundsInRoot() }
            .background(MenuGround).border(1.dp, Brass).padding(horizontal = 24.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(if (s.copy) "COPY TO" else "MOVE TO", style = Caps)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            to.forEach { t ->
                val over = s.over === t
                Box(Modifier.onGloballyPositioned { s.places[t] = it.boundsInRoot() }
                    .background(if (over) Brass else Surface, Shape).border(1.dp, if (over) Brass else LineStrong, Shape)
                    .padding(horizontal = 20.dp, vertical = 16.dp)) {
                    Text(if (t.id.isEmpty()) main ?: (if (f.album) "Albums" else "Tracks") else t.name,
                        style = Body.copy(color = if (over) Ground else Ink, fontWeight = FontWeight.Medium), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
    Text(f.entry.title, style = Body.copy(fontWeight = FontWeight.Medium), maxLines = 1, overflow = TextOverflow.Ellipsis,
        modifier = Modifier.layout { it, constraints ->
            val p = it.measure(constraints.copy(minWidth = 0, minHeight = 0, maxWidth = constraints.maxWidth * 2 / 3))
            layout(constraints.maxWidth, constraints.maxHeight) {
                val x = (s.at.x - s.page.left).toInt() - p.width / 2
                // Above the finger, but never over the tabs.
                val y = s.at.y - s.page.top - p.height - 24.dp.toPx()
                val clear = 8.dp.toPx()
                val free = if (s.panel.isEmpty) y else if (s.low) minOf(y, s.panel.top - s.page.top - p.height - clear)
                    else maxOf(y, s.panel.bottom - s.page.top + clear)
                p.place(x.coerceIn(0, constraints.maxWidth - p.width), free.toInt())
            }
        }.background(Surface, Shape).border(1.dp, Brass, Shape).padding(horizontal = 14.dp, vertical = 8.dp))
}

/** How long a tap waits for a second one, in ms: a little over Android's 300, as the second is held. */
private const val SECOND_TAP = 400L

/**
 * A tap, a hold, and a tap followed by a hold on a row of the favorites. Held and let go in place opens the menu; held
 * and moved, the row goes to a tab ([Sending]). A tap waits to see that no second one follows; a hold that comes too
 * late for that still copies ([justTapped]), so that a slow second tap never takes the row out of its tab.
 */
private suspend fun PointerInputScope.tapHoldOrSend(tap: (time: Long) -> Unit, justTapped: (time: Long) -> Boolean, menu: () -> Unit,
                                                    lift: (copy: Boolean, at: Offset) -> Unit, move: (Offset) -> Unit,
                                                    end: (cancelled: Boolean) -> Boolean) = awaitEachGesture {
    var released = 0L
    /** True once held; false if let go before; null if it became something else (scrolling). */
    suspend fun AwaitPointerEventScope.held(): Boolean? {
        var up: PointerInputChange? = null
        return try {
            withTimeout(viewConfiguration.longPressTimeoutMillis) { up = waitForUpOrCancellation() }
            up?.let { it.consume(); released = it.uptimeMillis; false }
        } catch (_: PointerEventTimeoutCancellationException) { true }
    }
    var down = awaitFirstDown()
    var copy = justTapped(down.uptimeMillis)
    var held = held() ?: return@awaitEachGesture
    if (!held) {
        val second = withTimeoutOrNull(SECOND_TAP) { awaitFirstDown() } ?: return@awaitEachGesture tap(released)
        down = second
        copy = true
        held = held() ?: return@awaitEachGesture
        if (!held) return@awaitEachGesture tap(released)
    }
    lift(copy, down.position)
    var done = false
    try {
        done = drag(down.id) { move(it.position); it.consume() }
        currentEvent.changes.forEach { it.consume() }
    } finally { if (end(!done)) menu() }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun LazyItemScope.FavoriteRow(f: Favorite, m: Music, usable: Boolean, drag: Reorder?, sending: Sending?, onOpen: () -> Unit,
                                      play: () -> Unit, next: () -> Unit, queue: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val e = f.entry
    val held = drag?.held == f.fav
    val now = isNow(m, f)
    val touch = LocalHapticFeedback.current
    val tap by rememberUpdatedState { if (usable) onOpen() }
    var place by remember { mutableStateOf<LayoutCoordinates?>(null) }
    val lifted = sending?.held?.fav == f.fav
    // The held row follows the finger; the others slide out of its way.
    Box(if (held) Modifier.zIndex(1f).graphicsLayer { translationY = drag!!.offset } else Modifier.animateItem()) {
        Row(
            Modifier.fillMaxWidth().background(if (held || lifted) MenuGround else Color.Transparent)
                .then(when {
                    drag != null -> Modifier
                    sending == null -> Modifier.combinedClickable(onClick = { if (usable) onOpen() }, onLongClick = { menu = true })
                    else -> Modifier.onGloballyPositioned { place = it }
                        .semantics(mergeDescendants = true) { onClick { tap(); true }; onLongClick { menu = true; true } }
                        .pointerInput(sending, f.fav) {
                            fun at(p: Offset) = place?.takeIf { it.isAttached }?.localToRoot(p) ?: p
                            tapHoldOrSend({ sending.tapped(f, it); tap() }, { sending.justTapped(f, it) }, { menu = true },
                                { copy, p -> touch.performHapticFeedback(HapticFeedbackType.LongPress); sending.lift(f, copy, at(p)) },
                                { sending.to(at(it), viewConfiguration.touchSlop) }, { sending.end(it) })
                        }
                })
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
        if (usable) Actions(menu, { menu = false }, play, next, queue, m.favoriteAction(e, f.udn))
        else RemoveOnly(menu, { menu = false }) { m.favorites.remove(f) }
    }
}

/** The long-press menu of a favorite that can't play now. */
@Composable
private fun RemoveOnly(open: Boolean, dismiss: () -> Unit, remove: () -> Unit) {
    DropdownMenu(expanded = open, onDismissRequest = dismiss, containerColor = MenuGround, shape = Shape,
        border = BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
        DropdownMenuItem(
            text = { Text("Remove", style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) },
            onClick = { dismiss(); remove() })
    }
}

/** Dragging a row to another place in its list, among the rows that are shown. */
private class Reorder(private val favs: Favorites, private val saved: Saved, private val list: LazyListState) {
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
        val from = saved.items.indexOfFirst { it.fav == held }
        if (from < 0) return
        val top = me.offset + offset
        val rows = list.layoutInfo.visibleItemsInfo.filter { r -> saved.items.any { it.fav == r.key } }
        val other = rows.lastOrNull { it.index > me.index && top + me.size > it.offset + it.size / 2f }
            ?: rows.firstOrNull { it.index < me.index && top < it.offset + it.size / 2f }
            ?: return
        // The list keeps its first row in view by key: if that row moves, hold the scroll where it is.
        val first = list.firstVisibleItemIndex
        if (me.index == first || other.index == first) list.requestScrollToItem(first, list.firstVisibleItemScrollOffset)
        val to = saved.items.indexOfFirst { it.fav == other.key }
        saved.items.add(to, saved.items.removeAt(from))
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
