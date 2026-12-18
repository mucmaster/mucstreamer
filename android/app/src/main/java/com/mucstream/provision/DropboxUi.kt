package com.mucstream.provision

import android.content.Context
import androidx.browser.customtabs.CustomTabsIntent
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
import androidx.compose.foundation.lazy.itemsIndexed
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Where the Dropbox library is: the folders opened, and the search. */
internal class DropboxNav {
    val stack = mutableStateListOf<DbItem>()
    var query by mutableStateOf("")
    var searched by mutableStateOf("")

    fun back(): Boolean = when {
        searched.isNotEmpty() || query.isNotEmpty() -> { query = ""; searched = ""; true }
        stack.isNotEmpty() -> { stack.removeAt(stack.size - 1); true }
        else -> false
    }
}

/** MUC's privacy policy (mucbits.ca). Someone distributing their own build with their own Dropbox app key
 * needs their own policy and should point this at it (BUILDING.md). */
internal const val PRIVACY_POLICY = "https://mucbits.ca/privacy.html"

/** Where people ask MUC for a Dropbox key: the MUC WhatsApp group (mucbits.ca/join.html). */
internal const val GET_A_KEY = "https://chat.whatsapp.com/EmsiLjoN2JT2gDr2GzawxW"

private fun signIn(ctx: Context, db: Dropbox) {
    runCatching {
        CustomTabsIntent.Builder().setColorScheme(CustomTabsIntent.COLOR_SCHEME_DARK).build().launchUrl(ctx, db.signInUri())
    }
}

/** The Dropbox row on the Library page; a long press signs out, or removes a key given by link. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun DropboxRow(db: Dropbox, onOpen: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = onOpen, onLongClick = { if (db.signedIn || (db.available && !Dropbox.builtIn)) menu = true })
                .padding(vertical = 18.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text("Dropbox", style = Body.copy(fontWeight = FontWeight.Medium), modifier = Modifier.weight(1f))
            Chevron()
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = MenuGround, shape = Shape,
            border = androidx.compose.foundation.BorderStroke(1.dp, Brass), shadowElevation = 12.dp) {
            if (db.signedIn) DropdownMenuItem(text = { Text("Sign out", style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) },
                onClick = { menu = false; db.signOut() })
            if (db.available && !Dropbox.builtIn) DropdownMenuItem(
                text = { Text("Remove Dropbox key", style = Body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)) },
                onClick = { menu = false; db.removeKey() })
        }
    }
}

@Composable
internal fun DropboxLibrary(m: Music, db: Dropbox, nav: DropboxNav) {
    val ctx = LocalContext.current
    if (!db.available) { KeyEntry(db); return }
    if (!db.signedIn) {
        Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Pill("SIGN IN", filled = true) { signIn(ctx, db) }
            // Shown before sign-in, as Dropbox's developer terms ask.
            Text("PRIVACY POLICY", style = Caps.copy(color = Muted), modifier = Modifier.clickable {
                runCatching {
                    CustomTabsIntent.Builder().setColorScheme(CustomTabsIntent.COLOR_SCHEME_DARK).build()
                        .launchUrl(ctx, android.net.Uri.parse(PRIVACY_POLICY))
                }
            }.padding(vertical = 8.dp))
            if (db.problem.isNotEmpty()) Message(db.problem)
        }
        return
    }
    Column(Modifier.fillMaxSize()) {
        SearchField(nav.query, { nav.query = it; if (it.isEmpty()) nav.searched = "" }) { nav.searched = nav.query.trim() }
        LaunchedEffect(nav.query) {
            val q = nav.query.trim()
            if (q.length < 2) return@LaunchedEffect
            delay(450)
            nav.searched = q
        }
        if (nav.searched.isNotEmpty()) {
            key(nav.searched) { Found(m, db, nav.searched) }
            return@Column
        }
        val here = nav.stack.lastOrNull()
        key(here?.path ?: "") { Folder(m, db, here) { nav.stack.add(it) } }
    }
}

/** One folder: its picture and Play, Next, Queue when it holds tracks; then folders; then tracks. */
@Composable
private fun Folder(m: Music, db: Dropbox, here: DbItem?, onOpen: (DbItem) -> Unit) {
    var all by remember { mutableStateOf<List<DbItem>?>(null) }
    var art by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf("") }
    LaunchedEffect(Unit) {
        runCatching { db.list(here?.path ?: "") }
            .onSuccess { all = it; art = db.art(it) }
            .onFailure { failed = it.message ?: "Couldn't read Dropbox" }
    }
    val items = all?.let { DbParse.shown(it) }
    if (items == null) {
        if (failed.isNotEmpty()) Box(Modifier.padding(24.dp)) { Message(failed) }
        return
    }
    val tracks = items.filter { !it.folder }.map { DbParse.entry(it, art) }
    LazyColumn(Modifier.fillMaxSize()) {
        if (here != null && tracks.isNotEmpty()) item { FolderHeader(m, db, here, art, tracks) }
        itemsIndexed(items, key = { _, f -> f.path }) { i, f ->
            if (i > 0 && items[i - 1].folder != f.folder) Divider()
            if (f.folder) FolderRow(m, db, f) { onOpen(f) }
            else {
                val e = tracks[i - (items.size - tracks.size)]
                FileRow(m, db, e, f) { m.playNow(tracks, tracks.indexOf(e), db::prepare) }
            }
        }
    }
}

@Composable
private fun FolderHeader(m: Music, db: Dropbox, folder: DbItem, art: String?, tracks: List<Entry>) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp).padding(top = 8.dp, bottom = 12.dp)) {
        Row(verticalAlignment = Alignment.Bottom) {
            if (art != null) {
                Art(art, Modifier.size(132.dp).border(1.dp, Line, Shape), Shape, px = 512)
                Spacer(Modifier.width(16.dp))
            }
            Text(folder.name, style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold),
                maxLines = 3, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        }
        Spacer(Modifier.height(14.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Pill("PLAY", filled = true) { m.playNow(tracks, 0, db::prepare) }
            Pill("NEXT") { m.playNext(tracks, db::prepare) }
            Pill("QUEUE") { m.addToQueue(tracks, db::prepare) }
        }
    }
}

/** Every track under a folder, sub-folders included, in path order. */
private suspend fun tracksUnder(db: Dropbox, folder: DbItem): List<Entry> =
    db.list(folder.path, recursive = true)
        .filter { !it.folder && DbParse.isAudio(it.name) }
        .sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.path })
        .take(Music.MAX_INSERT)
        .map { DbParse.entry(it) }

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FolderRow(m: Music, db: Dropbox, f: DbItem, onOpen: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = onOpen, onLongClick = { menu = true })
                .padding(horizontal = 24.dp, vertical = 18.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(f.name, style = Body.copy(fontWeight = FontWeight.Medium), maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f))
            Chevron()
        }
        Actions(menu, { menu = false },
            play = { scope.launch { runCatching { m.playNow(tracksUnder(db, f), 0, db::prepare) } } },
            next = { scope.launch { runCatching { m.playNext(tracksUnder(db, f), db::prepare) } } },
            queue = { scope.launch { runCatching { m.addToQueue(tracksUnder(db, f), db::prepare) } } })
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FileRow(m: Music, db: Dropbox, e: Entry, f: DbItem, where: String? = null, onPlay: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val now = m.current?.id == e.id
    Box {
        Row(
            Modifier.fillMaxWidth().combinedClickable(onClick = onPlay, onLongClick = { menu = true })
                .padding(horizontal = 24.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.width(30.dp)) { if (now) LiveWave(m.playing, width = 18.dp, height = 8.dp, color = Brass) }
            Column(Modifier.weight(1f)) {
                Text(e.title, style = Body.copy(color = if (now) Brass else Ink), maxLines = 2, overflow = TextOverflow.Ellipsis)
                where?.let { Text(it, style = Body.copy(color = Muted, fontSize = 13.sp), maxLines = 1, overflow = TextOverflow.Ellipsis) }
            }
            Spacer(Modifier.width(10.dp))
            Text(DbParse.ext(f.name).uppercase(), style = Body.copy(fontFamily = Mono, color = Muted, fontSize = 11.sp))
        }
        Actions(menu, { menu = false }, play = onPlay,
            next = { m.playNext(listOf(e), db::prepare) }, queue = { m.addToQueue(listOf(e), db::prepare) })
    }
}

/** Search results: playable files by name, anywhere in the Dropbox. */
@Composable
private fun Found(m: Music, db: Dropbox, q: String) {
    var found by remember { mutableStateOf<List<DbItem>?>(null) }
    var failed by remember { mutableStateOf("") }
    LaunchedEffect(Unit) {
        runCatching { db.search(q) }.onSuccess { found = it }.onFailure { failed = it.message ?: "Couldn't search Dropbox" }
    }
    val files = found ?: run {
        if (failed.isNotEmpty()) Box(Modifier.padding(24.dp)) { Message(failed) }
        return
    }
    val tracks = files.map { DbParse.entry(it) }
    LazyColumn(Modifier.fillMaxSize()) {
        itemsIndexed(files, key = { _, f -> f.path }) { i, f ->
            FileRow(m, db, tracks[i], f, where = DbParse.parent(f.path).ifEmpty { "/" }) { m.playNow(tracks, i, db::prepare) }
        }
    }
}

/** A Dropbox key link was tapped: ask before using it (and before replacing a key already here). */
@Composable
internal fun DropboxKeyOffer(db: Dropbox) {
    db.offered ?: return
    val replacing = db.available
    val note: (@Composable () -> Unit)? = if (replacing || db.signedIn) {
        { Text("You'll sign in to Dropbox again.", style = Body.copy(color = Muted, fontSize = 14.sp)) }
    } else null
    androidx.compose.material3.AlertDialog(
        onDismissRequest = { db.dismissOffer() },
        containerColor = Surface, shape = Shape,
        title = {
            Text(if (replacing) "Replace Dropbox key?" else "Turn on Dropbox?",
                style = Body.copy(fontSize = 18.sp, fontWeight = FontWeight.SemiBold))
        },
        text = note,
        confirmButton = {
            androidx.compose.material3.TextButton(onClick = { db.acceptOffer() }) {
                Text(if (replacing) "REPLACE" else "TURN ON", style = Caps.copy(color = Brass))
            }
        },
        dismissButton = { androidx.compose.material3.TextButton(onClick = { db.dismissOffer() }) { Text("CANCEL", style = Caps) } },
    )
}

/** A build with no Dropbox key of its own: type or paste the key MUC gave you. */
@Composable
private fun KeyEntry(db: Dropbox) {
    val ctx = LocalContext.current
    var typed by remember { mutableStateOf("") }
    var wrong by remember { mutableStateOf(false) }
    val colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
        focusedContainerColor = Surface, unfocusedContainerColor = Surface,
        focusedBorderColor = Brass, unfocusedBorderColor = Line,
        focusedTextColor = Ink, unfocusedTextColor = Ink, cursorColor = Brass,
    )
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        androidx.compose.material3.OutlinedTextField(
            value = typed, onValueChange = { typed = it; wrong = false }, singleLine = true,
            placeholder = { Text("Dropbox key", style = Body.copy(color = Muted)) },
            textStyle = Body.copy(fontFamily = Mono, fontSize = 16.sp),
            keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(
                capitalization = androidx.compose.ui.text.input.KeyboardCapitalization.None,
                autoCorrectEnabled = false,
                keyboardType = androidx.compose.ui.text.input.KeyboardType.Ascii,
            ),
            shape = Shape, colors = colors, modifier = Modifier.fillMaxWidth(),
        )
        Pill("ADD", filled = true) { if (!db.enterKey(typed)) wrong = true }
        if (wrong) Message("That isn't a Dropbox key")
        Text("GET A KEY", style = Caps.copy(color = Muted), modifier = Modifier.clickable {
            runCatching { ctx.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(GET_A_KEY))) }
        }.padding(vertical = 8.dp))
    }
}
