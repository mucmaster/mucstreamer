package com.mucstream.provision

import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import java.net.URI

/** One favorite album or track. [available] is false while its library is off the network or no longer has it. */
data class Favorite(val fav: String, val udn: String, val available: Boolean, val entry: Entry) {
    val album: Boolean get() = entry.container
    val dropbox: Boolean get() = Favorites.isDropbox(entry)
}

/** A list of albums and tracks on the streamer: the favorites (no [id]), or a tab its owner made. */
class Saved(val id: String, name: String) {
    var name by mutableStateOf(name)
    val items = mutableStateListOf<Favorite>()

    /** key -> entry: every row of a library asks. */
    private val byKey by derivedStateOf {
        HashMap<String, Favorite>().apply { items.forEach { f -> Favorites.keys(f.entry, f.udn).forEach { putIfAbsent(it, f) } } }
    }

    /** The entry here for [e] from the library [udn], or null. */
    fun of(e: Entry, udn: String = ""): Favorite? = Favorites.keys(e, udn).firstNotNullOfOrNull { byKey[it] }

    internal fun show(list: List<Favorite>) { if (list != items.toList()) { items.clear(); items.addAll(list) } }
}

/**
 * The streamer's favorite albums and tracks (shown as the Anthology), and the tabs its owner made, in their owner's order. The list lives on the streamer
 * (mucstream_favorites.py), so every phone and browser signed in to it sees the same one. Edits show
 * here at once and are then sent; the streamer's answer is the list as it now is.
 */
class Favorites(private val remote: Remote, private val streamer: String, private val scope: CoroutineScope) {
    private val main = Saved("", "Anthology")
    val items get() = main.items
    val tabs = mutableStateListOf<Saved>()
    /** The favorites, then the tabs. */
    val lists: List<Saved> get() = listOf(main) + tabs
    /** What has played on the streamer since 3:30 this morning, the latest first. The streamer fills it in: entries go from it to
     *  the [lists], never the other way, so it isn't one of them. */
    val played = Saved("played", PLAYED)
    /** The streamer keeps [played]: an older one doesn't. */
    var keepsPlayed by mutableStateOf(false); private set
    /** The streamer can keep tabs: an older one can't. */
    var tabbed by mutableStateOf(false); private set
    /** False until the streamer has answered: an older one has no favorites, and none are offered. */
    var known by mutableStateOf(false); private set
    var problem by mutableStateOf(""); private set
    /** One edit at a time, in order; only the last one's answer replaces what is shown. */
    private val lock = Mutex()
    private var edits = 0
    /** A row is being dragged: an answer that arrives meanwhile must not put the list back under the finger. */
    var dragging = false

    suspend fun load() {
        val at = edits
        val j = remote.favorites(streamer) ?: return
        if (at == edits) show(j)
    }

    /** Ends a drag: saves the place of [fav] if it [moved]; else shows what may have arrived meanwhile. */
    fun dropped(fav: String, moved: Boolean) {
        dragging = false
        if (moved) placed(fav) else scope.launch { load() }
    }

    private fun show(j: JSONObject) {
        if (dragging) return
        val list = parse(j) ?: return
        main.show(list)
        val had = tabs.associateBy { it.id }
        val now = parseTabs(j).map { (id, name, entries) -> (had[id] ?: Saved(id, name)).also { it.name = name; it.show(entries) } }
        if (now != tabs.toList()) { tabs.clear(); tabs.addAll(now) }
        parse(j, "played")?.let { played.show(it) }
        keepsPlayed = j.has("played")
        tabbed = j.has("tabs")
        known = true
        problem = ""
    }

    /** Adds [e] to a list, or takes it out if it is there. */
    fun toggle(e: Entry, udn: String = "", list: Saved = main) {
        val f = list.of(e, udn)
        if (f != null) return remove(f)
        edit("add", JSONObject().put("entry", entryToJson(e)).put("udn", udn).put("tab", list.id))
    }

    private fun drop(f: Favorite) = (lists + played).forEach { l -> l.items.removeAll { it.fav == f.fav } }

    fun remove(f: Favorite) {
        drop(f)
        edit("remove", JSONObject().put("fav", f.fav))
    }

    /** Moves [f] to the top of another list, or copies it there. */
    fun send(f: Favorite, to: Saved, copy: Boolean) {
        if (!copy) drop(f)
        edit("send", JSONObject().put("fav", f.fav).put("tab", to.id).put("copy", copy))
    }

    /** Makes a tab; [made] gets its id. */
    fun addTab(name: String, made: (String) -> Unit) = edit("tabs/add", JSONObject().put("name", name)) { made(it.optString("added")) }
    fun renameTab(t: Saved, name: String) = edit("tabs/rename", JSONObject().put("tab", t.id).put("name", name))
    fun removeTab(t: Saved) = edit("tabs/remove", JSONObject().put("tab", t.id))

    /** Saves the place [fav] has been dragged to in its list: just above the next (among the favorites, of its kind). */
    private fun placed(fav: String) {
        val list = lists.firstOrNull { l -> l.items.any { it.fav == fav } } ?: return
        val items = list.items
        val at = items.indexOfFirst { it.fav == fav }
        val next = items.drop(at + 1).firstOrNull { list !== main || it.album == items[at].album }
        edit("move", JSONObject().put("fav", fav).put("before", next?.fav ?: JSONObject.NULL))
    }

    private fun edit(what: String, body: JSONObject, done: (JSONObject) -> Unit = {}) {
        val mine = ++edits
        scope.launch {
            lock.withLock {
                val j = remote.favorites(streamer, what, body)
                val ok = j != null && j.has("favorites")
                if (mine == edits && ok) show(j!!)
                if (ok) done(j!!)
                else if (mine == edits) {
                    remote.favorites(streamer)?.let { show(it) }   // undo what was shown
                    problem = j?.optString("error")?.ifEmpty { null } ?: "Couldn't reach $streamer"
                }
            }
        }
    }

    companion object {
        const val PLAYED = "Played Today"

        fun isDropbox(e: Entry) = e.id.startsWith(DbParse.ID)

        /** Whether [e] can be a favorite: an album, or a track with a link (Dropbox tracks get theirs later). */
        fun can(e: Entry): Boolean = e.id.isNotEmpty() && e.container ||
            !e.container && (isDropbox(e) || e.res?.url.orEmpty().startsWith("http"))

        /**
         * What an entry is recognised by: two that share a key are the same album or track (as
         * mucstream_favorites.keys). A Qobuz link counts without the streamer's address; a NAS shows
         * one album under several folders, so its albums also go by title and artist.
         */
        fun keys(e: Entry, udn: String): List<String> {
            if (isDropbox(e)) return listOf(e.id.lowercase())
            if (!e.container) {
                val url = e.res?.url.orEmpty()
                if (!Move.isQobuz(url)) return listOf("track|$url")
                val u = URI(url)
                return listOf("track|${u.rawPath}?${u.rawQuery.orEmpty()}")
            }
            if (e.id.startsWith("0\$qobuz\$")) return listOf("qobuz|${e.id}")
            return listOfNotNull("album|$udn|${e.id}", e.artist?.let { "album|$udn|${e.title}|$it" })
        }

        fun parse(j: JSONObject, key: String = "favorites"): List<Favorite>? = j.optJSONArray(key)?.let { a ->
            List(a.length()) { i ->
                val o = a.getJSONObject(i)
                Favorite(o.optString("fav"), o.optString("udn"), o.optBoolean("available", true), entryFromJson(o))
            }
        }

        /** (id, name, entries) of each tab. */
        fun parseTabs(j: JSONObject): List<Triple<String, String, List<Favorite>>> = j.optJSONArray("tabs")?.let { a ->
            List(a.length()) { i -> a.getJSONObject(i).let { Triple(it.optString("id"), it.optString("name"), parse(it, "items").orEmpty()) } }
        }.orEmpty()
    }
}
