package com.mucstream.provision

import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** A media server the streamer told us about. */
data class LibraryRef(val name: String, val location: String, val udn: String)

/**
 * The player for one streamer: its OpenHome renderer (queue, transport,
 * now playing) and the libraries it can play from. The phone talks to the
 * renderer and the media servers directly; the streamer only tells it where
 * they are (GET /music), since discovery doesn't cross networks.
 */
class Music(private val remote: Remote, val streamer: String) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    /** One renderer action at a time, so a burst of taps keeps its order. */
    private val lock = Mutex()

    var renderer by mutableStateOf<OpenHome?>(null); private set
    val libraries = mutableStateListOf<LibraryRef>()
    /** Short problem text for the player page, "" when all is well. */
    var problem by mutableStateOf(""); private set
    var loaded by mutableStateOf(false); private set

    var state by mutableStateOf("Stopped"); private set
    var current by mutableStateOf<Entry?>(null); private set
    var currentId by mutableStateOf(0L); private set
    /** The song credited when there is nothing to play; null until the streamer has been asked. */
    internal var idleSong by mutableStateOf<SongCredit?>(null); private set
    /** The player has answered: only then is an empty [current] nothing to play. */
    var asked by mutableStateOf(false); private set
    var position by mutableStateOf(0); private set
    var duration by mutableStateOf(0); private set
    val queue = mutableStateListOf<QueueEntry>()
    /** (rate, bits) the sound card is being sent now, from the streamer; null if idle or unknown. */
    var output by mutableStateOf<Pair<Int, Int>?>(null); private set
    /** The program holding the sound card ("mpd" …), "" when idle or unknown. */
    var cardOwner by mutableStateOf(""); private set
    /** When the music was paused (elapsedRealtime), while it is: the streamer says so with [output]. */
    private var pausedAt: Long? = null
    /** Paused for [RECORD_AFTER_MS] or more: the record then takes the cover's place, as on the HDMI screen. */
    var longPaused by mutableStateOf(false); private set
    /** False while another source (another app) plays instead of the queue. */
    private var playlistActive by mutableStateOf(true)
    /** Whether the queue's current track can be moved to another streamer now. */
    val movable: Boolean get() = playlistActive && currentId != 0L && queue.any { it.id == currentId }
    /** The services the queue's tracks need on the streamer that plays them ([Addon.service]), and the current track's. */
    val queueServices: List<String> get() = queue.mapNotNull { Addon.service(it.uri) }.distinct()
    val currentService: String? get() = queue.firstOrNull { it.id == currentId }?.let { Addon.service(it.uri) }
    /** The level (0-100) while the streamer's volume control is on; null when it is off: no slider then. */
    var volume by mutableStateOf<Int?>(null); private set
    private var volumeWant: Int? = null
    private var volumeSending = false
    /** Counts changes made here, so an answer read before one doesn't move the slider back. */
    private var volumeSets = 0
    private var outputCheck = 0
    private var outputFor = -1L
    private var misses = 0
    private var token = -1L
    private val known = HashMap<Long, QueueEntry>()
    private val servers = HashMap<String, MediaServer>()
    /** This streamer's favorite albums and tracks. */
    val favorites = Favorites(remote, streamer, scope)

    val playing: Boolean get() = state == "Playing" || state == "Buffering"

    fun close() = scope.cancel()

    /** Asks the streamer where its player and libraries are. */
    suspend fun load(fresh: Boolean = false) {
        val json = remote.music(streamer, fresh)
        if (json == null) { problem = "Couldn't reach $streamer"; return }
        val r = json.optJSONObject("renderer")
        val libs = json.optJSONArray("libraries")
        libraries.clear()
        if (libs != null) for (i in 0 until libs.length()) {
            val o: JSONObject = libs.getJSONObject(i)
            libraries += LibraryRef(o.optString("name"), o.optString("location"), o.optString("udn"))
        }
        val loc = r?.optString("location").orEmpty()
        if (loc.isEmpty()) { problem = "Player not running"; loaded = true; return }
        renderer = runCatching { withContext(Dispatchers.IO) { OpenHome(UpnpDevice.fetch(loc)) } }
            .onFailure { problem = "Player not running" }.getOrNull()
        if (renderer != null) problem = ""
        loaded = true
        prefetch()
    }

    private val refreshing = HashMap<String, Deferred<Page?>>()
    private val refreshedAt = HashMap<String, Long>()
    private var prefetched = false

    /**
     * A fresh copy of the first [atLeast] children of [id], saved on the phone. A list already
     * being fetched (by [prefetch] or another screen) is waited for, not asked for again. Null if
     * it failed, or was refreshed in the last [RECENT_MS] (the saved copy is then current).
     */
    suspend fun refresh(server: MediaServer, id: String, atLeast: Int): Page? {
        val key = server.device.udn + "|" + id
        val job = refreshing[key] ?: run {
            refreshedAt[key]?.let { if (System.currentTimeMillis() - it < RECENT_MS) return null }
            // In the player's scope, so it finishes and is saved even if the screen is left.
            scope.async {
                val page = runCatching {
                    withContext(Dispatchers.IO) {
                        val t0 = System.currentTimeMillis()
                        server.browseFirst(id, atLeast).also { server.save(id, it, System.currentTimeMillis() - t0) }
                    }
                }.getOrNull()
                refreshing.remove(key)
                if (page != null) refreshedAt[key] = System.currentTimeMillis()
                page
            }.also { refreshing[key] = it }
        }
        return job.await()
    }

    /** Once per player: refresh, one after another, the saved lists that were slow to load
     *  (some servers take ~10 s), so they are current by the time they are opened. */
    private fun prefetch() {
        if (prefetched || libraries.isEmpty()) return
        prefetched = true
        val refs = libraries.toList()
        scope.launch {
            for (ref in refs) {
                val server = runCatching { server(ref) }.getOrNull() ?: continue
                val ids = withContext(Dispatchers.IO) { server.slowLists(PREFETCH_MAX) }
                for (id in ids) {
                    val size = withContext(Dispatchers.IO) { server.saved(id)?.entries?.size } ?: continue
                    refresh(server, id, size)
                }
            }
        }
    }

    suspend fun server(ref: LibraryRef): MediaServer = servers[ref.location] ?: withContext(Dispatchers.IO) {
        MediaServer(UpnpDevice.fetch(ref.location))
    }.also { servers[ref.location] = it }

    /** One status round trip; call about once a second while the player is shown. */
    suspend fun poll() {
        val oh = renderer ?: return
        try {
            withContext(Dispatchers.IO) {
                val st = oh.transportState()
                val id = oh.currentId()
                val t = oh.time()
                val (tok, ids) = oh.idArray()
                val fresh = if (tok != token) {
                    val missing = ids.filter { it !in known }
                    missing.chunked(40).flatMap { oh.readList(it) }
                } else emptyList()
                val now = if (id == 0L || id != currentId || current == null) oh.track() else current
                withContext(Dispatchers.Main) {
                    // Just paused, or found paused: ask the streamer how long for, now (below).
                    if (st != "Paused") pausedAt = null
                    else if (pausedAt == null) { pausedAt = SystemClock.elapsedRealtime(); outputFor = -1L }
                    showPause()
                    state = st
                    if (tok != token) {
                        fresh.forEach { known[it.id] = it }
                        known.keys.retainAll(ids.toSet())
                        queue.clear(); queue.addAll(ids.mapNotNull { known[it] })
                        token = tok
                    }
                    currentId = id
                    current = known[id]?.entry ?: now
                    asked = true
                    position = t?.seconds ?: 0
                    duration = t?.duration?.takeIf { it > 0 } ?: current?.seconds ?: 0
                    problem = ""
                }
            }
            // What actually reaches the DAC: right after a track change, then every few seconds.
            if (currentId != outputFor || ++outputCheck >= 5) {
                outputCheck = 0
                outputFor = currentId
                val o = remote.output(streamer)
                output = o?.let { j -> j.optInt("rate").takeIf { it > 0 }?.let { it to j.optInt("bits") } }
                val sets = volumeSets
                val v = remote.volume(streamer)
                if (sets == volumeSets && !volumeSending) volume = v?.level
                cardOwner = o?.optString("owner").orEmpty()
                val paused = o?.optDouble("paused") ?: Double.NaN
                if (pausedAt != null && !paused.isNaN()) pausedAt = SystemClock.elapsedRealtime() - (paused * 1000).toLong()
                showPause()
                runCatching { withContext(Dispatchers.IO) { oh.playlistActive() } }.getOrNull()?.let { playlistActive = it }
            }
            misses = 0
        } catch (e: Exception) {
            problem = "Lost the player"
            // It may have moved (new address, or Ethernet instead of Wi-Fi): find it again.
            if (++misses >= 5) { misses = 0; renderer = null }
        }
    }

    private fun showPause() { longPaused = pausedAt?.let { SystemClock.elapsedRealtime() - it >= RECORD_AFTER_MS } == true }

    internal suspend fun recordLabel(idle: Boolean): RecordFigures? =
        remote.recordLabel(streamer, idle).also { if (idle) idleSong = it?.song ?: idleSong ?: SongCredit.OURS }

    private fun act(block: (OpenHome) -> Unit) {
        val oh = renderer ?: return
        scope.launch {
            lock.withLock {
                runCatching { withContext(Dispatchers.IO) { block(oh) } }
                    .onFailure { problem = it.message ?: "Player error" }
            }
            poll()
        }
    }

    fun toggle() = act { if (playing) it.pause() else it.play() }
    fun next() = act { it.next() }
    fun previous() = act { it.previous() }
    fun seek(seconds: Int) { position = seconds; act { it.seekSeconds(seconds) } }

    /** Follows the finger: one request at a time, always the newest level. */
    fun setVolume(level: Int) {
        volume = level; volumeWant = level; volumeSets++
        if (volumeSending) return
        volumeSending = true
        scope.launch {
            try {
                while (true) {
                    val l = volumeWant ?: break
                    volumeWant = null
                    remote.volume(streamer, l)
                }
            } finally { volumeSending = false; volumeSets++ }
        }
    }

    fun playQueued(id: Long) = act { it.seekId(id) }
    fun remove(id: Long) = act { it.deleteId(id) }
    fun clear() = act { it.deleteAll() }

    /** Moves the queue and the place in the current track to [to] (see [Move]). */
    fun moveTo(to: String, started: () -> Unit, failed: () -> Unit) {
        val oh = renderer ?: return failed()
        Move.run(remote, oh, to, queueServices, started) { problem = it; failed() }
    }

    /** Replaces the queue with [tracks] and plays from [start]. Starts playing first,
     *  then fills in the rest: each insert is a round trip, and a long list took
     *  long enough that taps seemed to do nothing. */
    fun playNow(tracks: List<Entry>, start: Int = 0, prepare: (Entry) -> Entry = { it }) = act { oh ->
        val list = tracks.filter { it.isAudio }.take(MAX_INSERT)
        if (list.isEmpty()) return@act
        val first = start.coerceIn(0, list.size - 1)
        val chosen = prepare(list[first])   // before the queue goes: if it can't be had, nothing changes
        oh.deleteAll()
        val startId = oh.insert(0L, chosen)
        oh.seekId(startId)
        var after = startId
        // One file missing from Dropbox doesn't keep the rest out.
        fun add(e: Entry) {
            val ready = try { prepare(e) } catch (_: DropboxException) { return }
            after = oh.insert(after, ready)
        }
        list.subList(first + 1, list.size).forEach(::add)
        after = 0L
        list.subList(0, first).forEach(::add)
    }

    /** Inserts after the current track. [prepare] gives a track its link (Dropbox) just before it goes in. */
    fun playNext(tracks: List<Entry>, prepare: (Entry) -> Entry = { it }) = act { oh ->
        var after = oh.currentId()
        tracks.filter { it.isAudio }.take(MAX_INSERT).forEach { after = oh.insert(after, prepare(it)) }
    }

    /** Appends to the end of the queue. */
    fun addToQueue(tracks: List<Entry>, prepare: (Entry) -> Entry = { it }) = act { oh ->
        var after = oh.idArray().second.lastOrNull() ?: 0L
        tracks.filter { it.isAudio }.take(MAX_INSERT).forEach { after = oh.insert(after, prepare(it)) }
    }

    /**
     * Swaps queued tracks whose link is getting old (Dropbox's last four hours) for the same track with a
     * fresh link, in the same place. The playing track is left alone: mpd already has it open.
     */
    fun renewLinks(stale: (Entry, String) -> Boolean, prepare: (Entry) -> Entry) = act { oh ->
        val ids = oh.idArray().second.toMutableList()
        val playing = oh.currentId()
        val old = ids.filter { it != playing }.chunked(40).flatMap { oh.readList(it) }
            .filter { q -> q.entry?.let { stale(it, q.uri) } == true }.associateBy { it.id }
        for (i in ids.indices) {
            val q = old[ids[i]] ?: continue
            val fresh = runCatching { prepare(q.entry!!) }.getOrNull() ?: continue
            val newId = oh.insert(if (i == 0) 0L else ids[i - 1], fresh)
            oh.deleteId(q.id)
            ids[i] = newId
        }
    }

    class Found(val albums: List<Entry>, val artists: List<Entry>, val tracks: List<Entry>)

    /** Search from the streamer's index (instant); null when it has no index for this library yet. */
    suspend fun searchIndex(server: MediaServer, q: String): Found? {
        val j = remote.search(streamer, server.device.udn, q) ?: return null
        if (!j.optBoolean("ready")) return null
        fun list(key: String) = j.optJSONArray(key)?.let { a -> List(a.length()) { entryFromJson(a.getJSONObject(it)) } }.orEmpty()
        return Found(list("albums"), list("artists"), list("tracks").filter { it.isAudio })
    }

    private val wholeLists = HashMap<String, Pair<Long, Map<String, String>>>()

    /** The name of the streamer's whole list ("albums", "artists") that stands for [container]
     *  of [server], or null. Asked at most once a minute per library. */
    suspend fun wholeListFor(server: MediaServer, container: String): String? {
        val udn = server.device.udn
        val now = System.currentTimeMillis()
        val known = wholeLists[udn]?.takeIf { now - it.first < 60_000 }?.second ?: run {
            val j = remote.library(streamer, udn)?.takeIf { it.optBoolean("ready") }?.optJSONObject("lists")
            val map = HashMap<String, String>()
            j?.keys()?.forEach { name -> j.optJSONObject(name)?.optString("container")?.takeIf { it.isNotEmpty() }?.let { map[it] = name } }
            map.also { wholeLists[udn] = now to it }
        }
        return known[container]
    }

    /** {version, items} of a whole list, {version, unchanged} if [have] is current, or null. */
    suspend fun wholeList(server: MediaServer, list: String, have: String): JSONObject? =
        remote.library(streamer, server.device.udn, list, have)?.takeIf { it.optBoolean("ready") && it.has("version") }

    private val albumArt = HashMap<String, String?>()

    /** Art for an album container; MiniDLNA puts it only on the tracks, so look at the first one. */
    suspend fun artFor(server: MediaServer, album: Entry): String? {
        album.art?.let { return it }
        val key = server.device.udn + "|" + album.id
        if (key in albumArt) return albumArt[key]
        val art = runCatching { withContext(Dispatchers.IO) { server.browse(album.id, 0, 1).entries.firstOrNull()?.art } }.getOrNull()
        albumArt[key] = art
        return art
    }

    /** All playable tracks under a container (album, artist, folder), depth-first, up to [MAX_INSERT]. */
    suspend fun tracksUnder(server: MediaServer, container: Entry): List<Entry> = withContext(Dispatchers.IO) {
        val out = ArrayList<Entry>()
        fun walk(id: String, depth: Int) {
            var start = 0
            while (out.size < MAX_INSERT) {
                val page = server.browse(id, start, maxOf(200, server.pageSize))
                for (e in page.entries) {
                    if (out.size >= MAX_INSERT) break
                    if (e.isAudio) out += e
                    else if (e.container && depth < 3) walk(e.id, depth + 1)
                }
                start += page.entries.size
                if (page.entries.isEmpty() || start >= page.total) break
            }
        }
        walk(container.id, 0)
        out
    }

    companion object {
        /** upmpdcli handles big queues, but inserting is one call per track. */
        const val MAX_INSERT = 500
        /** At most this many slow lists per library are refreshed when the player opens. */
        const val PREFETCH_MAX = 6
        const val RECENT_MS = 2 * 60_000L
        const val RECORD_AFTER_MS = 60_000L
    }
}

/** The other way round: an entry as the streamer reads it (POST /favorites/add). */
fun entryToJson(e: Entry): JSONObject = JSONObject().put("id", e.id).put("parentId", e.parentId).put("title", e.title)
    .put("class", e.upnpClass).put("container", e.container).apply {
        e.artist?.let { put("artist", it) }
        e.album?.let { put("album", it) }
        e.art?.let { put("art", it) }
        e.track?.let { put("track", it) }
        e.res?.let { r ->
            put("res", JSONObject().put("url", r.url).put("protocolInfo", r.protocolInfo).apply {
                r.duration?.let { put("duration", it) }
                r.sampleRate?.let { put("sampleRate", it) }
                r.bitsPerSample?.let { put("bitsPerSample", it) }
                r.bitrate?.let { put("bitrate", it) }
            })
        }
    }

/** An entry as the streamer's index sends it (see mucstream_music.didl_entries). */
fun entryFromJson(o: JSONObject): Entry {
    val r = o.optJSONObject("res")
    fun JSONObject.str(k: String) = if (has(k) && !isNull(k)) optString(k).ifEmpty { null } else null
    fun JSONObject.int(k: String) = if (has(k) && !isNull(k)) optString(k).toIntOrNull() else null
    return Entry(
        id = o.optString("id"), parentId = o.optString("parentId"), title = o.optString("title"),
        upnpClass = o.optString("class"), container = o.optBoolean("container"),
        artist = o.str("artist"), album = o.str("album"), art = o.str("art"),
        res = r?.let { Res(it.optString("url"), it.optString("protocolInfo"), it.str("duration"), it.int("sampleRate"), it.int("bitsPerSample"), it.int("bitrate")) },
        track = o.int("track"), childCount = o.int("childCount"),
    )
}

