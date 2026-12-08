package com.mucstream.provision

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom

/** Something on Spotify the app can show: a track, album, artist or playlist. */
data class SpItem(
    val kind: SpKind,
    val id: String,
    val uri: String,
    val title: String,
    /** Artists for a track or album; owner for a playlist. */
    val subtitle: String? = null,
    val art: String? = null,
    /** A large image, for Now playing and headers. */
    val big: String? = null,
    val durationMs: Int = 0,
    val albumUri: String? = null,
    val albumId: String? = null,
    val albumTitle: String? = null,
    val trackNo: Int? = null,
    /** "album", "single", "compilation" for albums. */
    val albumType: String? = null,
)

enum class SpKind { Track, Album, Artist, Playlist }

/** One page of a Spotify list. [next] is the offset (or cursor) for the next page, null at the end. */
data class SpPage(val items: List<SpItem>, val total: Int, val next: String?)

/** A Spotify Connect device as the Web API lists it. */
data class SpDevice(val id: String, val name: String, val active: Boolean)

/** What Spotify is doing for this account right now. */
data class SpNow(val playing: Boolean, val device: SpDevice?, val item: SpItem?, val progressMs: Int, val contextUri: String?)

class SpotifyException(message: String, val code: Int = 0) : Exception(message)

/** Parsing of Web API objects; pure, so it can be unit tested. */
object SpParse {
    /** The smallest https image at least [min] px wide, else the largest. Plain http is refused. */
    fun art(images: JSONArray?, min: Int = 300): String? {
        images ?: return null
        val list = (0 until images.length()).mapNotNull { images.optJSONObject(it) }
            .filter { it.optString("url").startsWith("https://") }
        if (list.isEmpty()) return null
        val sized = list.sortedBy { it.optInt("width", 0) }
        return (sized.firstOrNull { it.optInt("width", 0) >= min } ?: sized.last()).optString("url")
    }

    private fun artists(o: JSONObject): String? {
        val a = o.optJSONArray("artists") ?: return null
        return (0 until a.length()).mapNotNull { a.optJSONObject(it)?.optString("name")?.ifEmpty { null } }
            .joinToString(", ").ifEmpty { null }
    }

    private fun JSONObject.str(k: String) = if (has(k) && !isNull(k)) optString(k).ifEmpty { null } else null

    fun track(o: JSONObject?): SpItem? {
        o ?: return null
        if (o.optString("type", "track") != "track") return null   // podcast episodes
        val id = o.str("id") ?: return null
        val album = o.optJSONObject("album")
        return SpItem(
            SpKind.Track, id, o.str("uri") ?: "spotify:track:$id", o.optString("name"),
            subtitle = artists(o), art = art(album?.optJSONArray("images"), 160), big = art(album?.optJSONArray("images"), 600),
            durationMs = o.optInt("duration_ms"), albumUri = album?.str("uri"), albumId = album?.str("id"),
            albumTitle = album?.str("name"), trackNo = if (o.has("track_number")) o.optInt("track_number") else null,
        )
    }

    fun album(o: JSONObject?): SpItem? {
        o ?: return null
        val id = o.str("id") ?: return null
        return SpItem(SpKind.Album, id, o.str("uri") ?: "spotify:album:$id", o.optString("name"),
            subtitle = artists(o), art = art(o.optJSONArray("images")), big = art(o.optJSONArray("images"), 600), albumType = o.str("album_type"))
    }

    fun artist(o: JSONObject?): SpItem? {
        o ?: return null
        val id = o.str("id") ?: return null
        return SpItem(SpKind.Artist, id, o.str("uri") ?: "spotify:artist:$id", o.optString("name"),
            art = art(o.optJSONArray("images")), big = art(o.optJSONArray("images"), 600))
    }

    fun playlist(o: JSONObject?): SpItem? {
        o ?: return null
        val id = o.str("id") ?: return null
        return SpItem(SpKind.Playlist, id, o.str("uri") ?: "spotify:playlist:$id", o.optString("name"),
            subtitle = o.optJSONObject("owner")?.str("display_name"), art = art(o.optJSONArray("images")),
            big = art(o.optJSONArray("images"), 600))
    }

    /** A paging object's items through [parse]; [wrapped] items hold the object under "track"/"item"/"album". */
    fun page(p: JSONObject?, parse: (JSONObject?) -> SpItem?, offset: Int, wrapped: Boolean = false): SpPage {
        p ?: return SpPage(emptyList(), 0, null)
        val arr = p.optJSONArray("items") ?: JSONArray()
        val items = (0 until arr.length()).mapNotNull { i ->
            val o = arr.optJSONObject(i)
            parse(if (wrapped) o?.optJSONObject("track") ?: o?.optJSONObject("item") ?: o?.optJSONObject("album") else o)
        }
        val total = p.optInt("total", offset + arr.length())
        val after = p.optJSONObject("cursors")?.str("after")
        val next = when {
            p.isNull("next") || p.str("next") == null -> null
            after != null -> after
            else -> (offset + arr.length()).toString()
        }
        return SpPage(items, total, next)
    }

    fun device(o: JSONObject?): SpDevice? {
        o ?: return null
        val id = o.str("id") ?: return null
        return SpDevice(id, o.optString("name"), o.optBoolean("is_active"))
    }

    fun now(o: JSONObject): SpNow = SpNow(
        playing = o.optBoolean("is_playing"),
        device = device(o.optJSONObject("device")),
        item = track(o.optJSONObject("item")),
        progressMs = o.optInt("progress_ms"),
        contextUri = o.optJSONObject("context")?.str("uri"),
    )
}

/** PKCE helpers (RFC 7636). */
object Pkce {
    private val rng = SecureRandom()
    private fun b64(b: ByteArray) = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(b)
    fun random(bytes: Int): String = b64(ByteArray(bytes).also { rng.nextBytes(it) })
    fun challenge(verifier: String): String = b64(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))
}

/**
 * The phone's Spotify account: PKCE sign-in, tokens and Web API calls.
 *
 * The refresh token is kept encrypted with the phone's keystore key and never
 * leaves the phone; the streamer plays through its own Spotify Connect login.
 */
class Spotify(context: Context, private val store: StreamerStore) {
    private val prefs = context.getSharedPreferences("spotify", Context.MODE_PRIVATE)
    private val main = Handler(Looper.getMainLooper())
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    var signedIn by mutableStateOf(store.spotifyRefresh() != null); private set
    /** Short problem text from sign-in, "" when fine. */
    var problem by mutableStateOf(""); private set

    @Volatile private var access: String? = null
    @Volatile private var expires = 0L
    @Volatile private var country: String? = null
    private val tokenLock = Any()

    // ------------------------------------------------------------ sign-in

    /** The authorize page to open in a Custom Tab. Remembers verifier and state until the callback. */
    fun signInUri(): Uri {
        val verifier = Pkce.random(48)
        val state = Pkce.random(16)
        store.saveSpotifyPending(JSONObject().put("v", verifier).put("s", state).put("t", System.currentTimeMillis()).toString())
        problem = ""
        return Uri.parse(AUTHORIZE).buildUpon()
            .appendQueryParameter("client_id", CLIENT_ID)
            .appendQueryParameter("response_type", "code")
            .appendQueryParameter("redirect_uri", REDIRECT)
            .appendQueryParameter("code_challenge_method", "S256")
            .appendQueryParameter("code_challenge", Pkce.challenge(verifier))
            .appendQueryParameter("state", state)
            .appendQueryParameter("scope", SCOPES)
            .build()
    }

    /** Handles mucstream://spotify-callback. Ignores anything this app did not start. */
    fun onRedirect(uri: Uri) {
        if (uri.scheme != "mucstream" || uri.host != "spotify-callback") return
        val pending = store.spotifyPending()?.let { runCatching { JSONObject(it) }.getOrNull() } ?: return
        val state = uri.getQueryParameter("state")
        if (state == null || state != pending.optString("s")) return
        store.saveSpotifyPending(null)     // single use
        if (System.currentTimeMillis() - pending.optLong("t") > 15 * 60_000L) { problem = "Sign-in took too long"; return }
        uri.getQueryParameter("error")?.let { problem = if (it == "access_denied") "" else "Spotify sign-in failed"; return }
        val code = uri.getQueryParameter("code") ?: return
        scope.launch {
            runCatching {
                withContext(Dispatchers.IO) {
                    tokenCall("grant_type=authorization_code&code=${enc(code)}&redirect_uri=${enc(REDIRECT)}" +
                        "&client_id=$CLIENT_ID&code_verifier=${enc(pending.optString("v"))}")
                }
            }.onSuccess { signedIn = true; problem = "" }
             .onFailure { problem = "Spotify sign-in failed" }
        }
    }

    fun signOut() {
        store.saveSpotifyRefresh(null)
        store.saveSpotifyPending(null)
        prefs.edit().clear().apply()
        access = null; expires = 0; country = null
        synchronized(cache) { cache.clear() }
        signedIn = false
    }

    private fun lostSignIn() = main.post {
        store.saveSpotifyRefresh(null)
        access = null
        signedIn = false
        problem = "Signed out of Spotify"
    }

    /** POSTs to the token endpoint and keeps what comes back. Blocking. */
    private fun tokenCall(form: String) {
        val c = URL(TOKEN).openConnection() as HttpURLConnection
        c.connectTimeout = 10_000; c.readTimeout = 10_000
        c.requestMethod = "POST"; c.doOutput = true
        c.setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
        try {
            c.outputStream.use { it.write(form.toByteArray()) }
            val code = c.responseCode
            val body = (if (code < 400) c.inputStream else c.errorStream)?.use { String(it.readBytes()) }.orEmpty()
            val j = runCatching { JSONObject(body) }.getOrNull()
            if (code != 200 || j == null) {
                if (j?.optString("error") == "invalid_grant") { lostSignIn(); throw SpotifyException("Signed out of Spotify", 401) }
                throw SpotifyException("Spotify sign-in failed", code)
            }
            access = j.getString("access_token")
            expires = System.currentTimeMillis() + (j.optLong("expires_in", 3600) - 60) * 1000
            // Spotify may rotate the refresh token; keep the newest.
            j.optString("refresh_token").ifEmpty { null }?.let { store.saveSpotifyRefresh(it) }
        } finally { c.disconnect() }
    }

    private fun token(): String {
        synchronized(tokenLock) {
            access?.takeIf { System.currentTimeMillis() < expires }?.let { return it }
            val refresh = store.spotifyRefresh() ?: throw SpotifyException("Not signed in to Spotify", 401)
            tokenCall("grant_type=refresh_token&refresh_token=${enc(refresh)}&client_id=$CLIENT_ID")
            return access ?: throw SpotifyException("Spotify sign-in failed", 401)
        }
    }

    // --------------------------------------------------------------- calls

    /** One Web API call. Retries once after a token refresh or a short rate-limit wait. Blocking. */
    fun call(method: String, path: String, body: JSONObject? = null): Pair<Int, String> {
        var attempt = 0
        while (true) {
            val c = URL(API + path).openConnection() as HttpURLConnection
            c.connectTimeout = 10_000; c.readTimeout = 15_000
            c.requestMethod = method
            c.setRequestProperty("Authorization", "Bearer " + token())
            try {
                if (method == "PUT" || method == "POST") {
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/json")
                    c.outputStream.use { it.write((body?.toString() ?: "").toByteArray()) }
                }
                val code = c.responseCode
                val text = (if (code < 400) c.inputStream else c.errorStream)?.use { String(it.readBytes()) }.orEmpty()
                if (code == 401 && attempt == 0) { access = null; attempt++; continue }
                if (code == 429 && attempt == 0) {
                    val wait = c.getHeaderField("Retry-After")?.toLongOrNull() ?: 2
                    if (wait > 10) throw SpotifyException("Spotify is busy, try again shortly", 429)
                    Thread.sleep(wait * 1000); attempt++; continue
                }
                return code to text
            } finally { c.disconnect() }
        }
    }

    private fun error(code: Int, text: String): SpotifyException {
        val msg = runCatching { JSONObject(text).optJSONObject("error")?.optString("message") }.getOrNull()
        return SpotifyException(msg?.ifEmpty { null } ?: "Spotify error $code", code)
    }

    /** GET as JSON, from a 30-minute cache unless [fresh]. */
    suspend fun get(path: String, fresh: Boolean = false): JSONObject = withContext(Dispatchers.IO) {
        val now = System.currentTimeMillis()
        if (!fresh) synchronized(cache) { cache[path]?.let { (at, j) -> if (now - at < CACHE_MS) return@withContext j } }
        val (code, text) = call("GET", path)
        if (code == 204) return@withContext JSONObject()
        if (code !in 200..299) throw error(code, text)
        val j = runCatching { JSONObject(text) }.getOrElse { throw SpotifyException("Bad answer from Spotify") }
        if (!fresh) synchronized(cache) { cache[path] = now to j }
        j
    }

    private suspend fun send(method: String, path: String, body: JSONObject? = null) = withContext(Dispatchers.IO) {
        val (code, text) = call(method, path, body)
        if (code !in 200..299) throw error(code, text)
    }

    /** Drops cached lists under [prefix] (after a change). */
    fun invalidate(prefix: String) = synchronized(cache) { cache.keys.removeAll { it.startsWith(prefix) } }

    /**
     * A page of [path] (which has no limit/offset yet). Asks for 50 and, if this
     * account's app may not ask for that many (development mode caps some lists),
     * steps down and remembers the cap for that endpoint.
     */
    suspend fun page(path: String, from: String?, key: String? = null, wrapped: Boolean = false,
                     parse: (JSONObject?) -> SpItem?): SpPage {
        val family = path.substringBefore('?').replace(Regex("/[A-Za-z0-9]{22}"), "/{id}")
        val sep = if ('?' in path) "&" else "?"
        val cursor = from != null && from.toIntOrNull() == null
        var limit = limits[family] ?: 50
        while (true) {
            val q = path + sep + "limit=$limit" + when {
                from == null -> ""
                cursor -> "&after=" + enc(from)
                else -> "&offset=$from"
            }
            try {
                val j = get(q)
                val p = if (key != null) j.optJSONObject(key) else j
                return SpParse.page(p, parse, from?.toIntOrNull() ?: 0, wrapped)
            } catch (e: SpotifyException) {
                if (e.code == 400 && limit > 10 && "limit" in (e.message ?: "").lowercase()) {
                    limit = if (limit > 20) 20 else 10
                    limits[family] = limit
                    continue
                }
                throw e
            }
        }
    }

    // ------------------------------------------------------------ browsing

    suspend fun likedSongs(from: String?) = page("me/tracks", from, wrapped = true, parse = SpParse::track)
    suspend fun savedAlbums(from: String?) = page("me/albums", from, wrapped = true, parse = SpParse::album)
    suspend fun playlists(from: String?) = page("me/playlists", from, parse = SpParse::playlist)
    suspend fun followedArtists(from: String?) = page("me/following?type=artist", from, key = "artists", parse = SpParse::artist)

    /** Recently played tracks, newest first, without repeats. */
    suspend fun recent(): List<SpItem> {
        val j = get("me/player/recently-played?limit=50", fresh = true)
        return SpParse.page(j, SpParse::track, 0, wrapped = true).items.distinctBy { it.uri }
    }

    suspend fun albumTracks(id: String, from: String?) = page("albums/$id/tracks", from, parse = SpParse::track)
    suspend fun album(id: String): SpItem? = SpParse.album(get("albums/$id"))

    /** A playlist's tracks; Spotify calls this /items now, older accounts answer /tracks. */
    suspend fun playlistTracks(id: String, from: String?): SpPage = try {
        page("playlists/$id/items", from, wrapped = true, parse = SpParse::track)
    } catch (e: SpotifyException) {
        if (e.code == 404) page("playlists/$id/tracks", from, wrapped = true, parse = SpParse::track) else throw e
    }

    /** The account's user ID (for the Liked Songs context). */
    suspend fun userId(): String? = runCatching { get("me").optString("id").ifEmpty { null } }.getOrNull()

    suspend fun artist(id: String): SpItem? = SpParse.artist(get("artists/$id"))

    suspend fun topTracks(id: String): List<SpItem> {
        val market = country ?: runCatching { get("me").optString("country").ifEmpty { null } }.getOrNull().also { country = it } ?: "from_token"
        val arr = get("artists/$id/top-tracks?market=$market").optJSONArray("tracks") ?: return emptyList()
        return (0 until arr.length()).mapNotNull { SpParse.track(arr.optJSONObject(it)) }
    }

    /** An artist's albums and singles, up to [max]. */
    suspend fun artistAlbums(id: String, max: Int = 100): List<SpItem> {
        val out = ArrayList<SpItem>()
        var from: String? = null
        do {
            val p = page("artists/$id/albums?include_groups=album,single", from, parse = SpParse::album)
            out += p.items
            from = p.next
        } while (from != null && out.size < max && p.items.isNotEmpty())
        return out.distinctBy { it.id }
    }

    class Found(val albums: List<SpItem>, val artists: List<SpItem>, val tracks: List<SpItem>, val playlists: List<SpItem>)

    suspend fun search(q: String): Found {
        // Development-mode apps get at most 10 of each kind.
        val j = get("search?type=album,artist,track,playlist&limit=10&q=" + enc(q))
        fun list(key: String, parse: (JSONObject?) -> SpItem?) = SpParse.page(j.optJSONObject(key), parse, 0).items
        return Found(list("albums", SpParse::album), list("artists", SpParse::artist),
            list("tracks", SpParse::track), list("playlists", SpParse::playlist))
    }

    suspend fun isSaved(albumId: String): Boolean {
        val (code, text) = withContext(Dispatchers.IO) { call("GET", "me/albums/contains?ids=$albumId") }
        if (code != 200) throw error(code, text)
        return JSONArray(text).optBoolean(0)
    }

    suspend fun setSaved(albumId: String, saved: Boolean) {
        send(if (saved) "PUT" else "DELETE", "me/albums?ids=$albumId")
        invalidate("me/albums")
    }

    // ------------------------------------------------------------ playback

    suspend fun now(): SpNow? {
        val j = get("me/player", fresh = true)
        return if (j.length() == 0) null else SpParse.now(j)
    }

    suspend fun devices(): List<SpDevice> {
        val arr = get("me/player/devices", fresh = true).optJSONArray("devices") ?: return emptyList()
        return (0 until arr.length()).mapNotNull { SpParse.device(arr.optJSONObject(it)) }
    }

    /** The Spotify device ID first seen for [streamer], if any. */
    fun knownDevice(streamer: String): String? = prefs.getString("device:$streamer", null)

    /**
     * [streamer]'s Spotify Connect device. The first time, it's the device with the
     * streamer's name; after that only that device's ID counts, so another device
     * that takes the same name isn't picked by mistake.
     */
    suspend fun deviceFor(streamer: String): String {
        val list = devices()
        val known = knownDevice(streamer)
        if (known != null) {
            if (list.any { it.id == known }) return known
            if (list.any { it.name.equals(streamer, ignoreCase = true) })
                throw SpotifyException("Spotify lists a different “$streamer”")
            throw SpotifyException("$streamer isn't on Spotify")
        }
        val d = list.filter { it.name.equals(streamer, ignoreCase = true) }
        if (d.size != 1) throw SpotifyException(if (d.isEmpty()) "$streamer isn't on Spotify" else "Two Spotify devices are called $streamer")
        prefs.edit().putString("device:$streamer", d[0].id).apply()
        return d[0].id
    }

    /** Plays [context] (album, playlist, artist) from [offsetUri], or a list of [uris] from [start]. */
    suspend fun play(streamer: String, context: String? = null, offsetUri: String? = null,
                     uris: List<String>? = null, start: Int = 0) {
        val device = deviceFor(streamer)
        // An idle Connect device (librespot) may refuse a play command sent straight to it
        // ("Restriction violated"). Hand playback to it first, wait until Spotify says it's
        // active, then play.
        if (devices().firstOrNull { it.id == device }?.active != true) {
            send("PUT", "me/player", JSONObject().put("device_ids", JSONArray(listOf(device))).put("play", false))
            for (i in 0 until 10) {
                kotlinx.coroutines.delay(400)
                if (runCatching { now()?.device?.id }.getOrNull() == device) break
            }
        }
        val body = JSONObject()
        if (context != null) {
            body.put("context_uri", context)
            if (offsetUri != null) body.put("offset", JSONObject().put("uri", offsetUri))
        } else if (uris != null) {
            body.put("uris", JSONArray(uris))
            if (start > 0) body.put("offset", JSONObject().put("position", start))
        }
        try {
            send("PUT", "me/player/play?device_id=$device", body)
        } catch (e: SpotifyException) {
            if (e.code != 403 && e.code != 404) throw e
            kotlinx.coroutines.delay(1200)     // the device may still be taking over
            send("PUT", "me/player/play?device_id=$device", body)
        }
    }

    suspend fun resume(streamer: String) = send("PUT", "me/player/play?device_id=${deviceFor(streamer)}")
    suspend fun pause(streamer: String) = send("PUT", "me/player/pause?device_id=${deviceFor(streamer)}")
    suspend fun next(streamer: String) = send("POST", "me/player/next?device_id=${deviceFor(streamer)}")
    suspend fun previous(streamer: String) = send("POST", "me/player/previous?device_id=${deviceFor(streamer)}")
    suspend fun seek(streamer: String, ms: Int) = send("PUT", "me/player/seek?position_ms=$ms&device_id=${deviceFor(streamer)}")
    suspend fun enqueue(streamer: String, uri: String) = send("POST", "me/player/queue?uri=${enc(uri)}&device_id=${deviceFor(streamer)}")

    /** What Spotify will play next. */
    suspend fun queue(): List<SpItem> {
        val arr = get("me/player/queue", fresh = true).optJSONArray("queue") ?: return emptyList()
        return (0 until arr.length()).mapNotNull { SpParse.track(arr.optJSONObject(it)) }
    }

    companion object {
        /** Public PKCE client: there is no client secret, and there must never be one.
         *  Set at build time (android/app/build.gradle.kts); empty when the build has none. */
        val CLIENT_ID: String = BuildConfig.SPOTIFY_CLIENT_ID
        val configured: Boolean get() = CLIENT_ID.isNotEmpty()
        const val REDIRECT = "mucstream://spotify-callback"
        private const val AUTHORIZE = "https://accounts.spotify.com/authorize"
        private const val TOKEN = "https://accounts.spotify.com/api/token"
        private const val API = "https://api.spotify.com/v1/"
        private const val CACHE_MS = 30 * 60_000L
        private val SCOPES = listOf(
            "user-read-playback-state", "user-modify-playback-state", "user-read-currently-playing",
            "user-library-read", "user-library-modify", "playlist-read-private", "playlist-read-collaborative",
            "user-follow-read", "user-read-recently-played", "user-read-private",
        ).joinToString(" ")
        private val limits = java.util.concurrent.ConcurrentHashMap<String, Int>()
        private val cache = object : LinkedHashMap<String, Pair<Long, JSONObject>>(64, 0.75f, true) {
            override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Pair<Long, JSONObject>>?) = size > 300
        }
        private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
    }
}
