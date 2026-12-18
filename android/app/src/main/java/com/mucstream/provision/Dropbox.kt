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
import java.util.concurrent.ConcurrentHashMap

/** One file or folder in the person's Dropbox. [path] is Dropbox's display path ("/Music/Live/a.flac"). */
data class DbItem(val path: String, val name: String, val folder: Boolean, val size: Long = 0)

/** Pure helpers for Dropbox answers and the tracks made from them (unit tested). */
object DbParse {
    /** Playable files by extension, and the MIME type the streamer is told (mpd picks its decoder by it:
     *  Dropbox's temporary links have no file extension). */
    private val AUDIO = mapOf(
        "flac" to "audio/flac", "wav" to "audio/wav", "aif" to "audio/aiff", "aiff" to "audio/aiff",
        "m4a" to "audio/mp4", "mp3" to "audio/mpeg", "ogg" to "audio/ogg", "opus" to "audio/ogg",
        "dsf" to "audio/x-dsf", "dff" to "audio/x-dff",
    )
    /** A folder's picture, if it has one. */
    val ART = listOf("cover.jpg", "folder.jpg", "front.jpg", "cover.png", "folder.png")
    /** Queue entries made here carry the Dropbox path in their id, so the link can be renewed later. */
    const val ID = "dropbox:"

    fun ext(name: String) = name.substringAfterLast('.', "").lowercase()
    fun isAudio(name: String) = ext(name) in AUDIO
    fun mime(name: String): String = AUDIO[ext(name)] ?: "application/octet-stream"
    fun title(name: String) = if ('.' in name) name.substringBeforeLast('.') else name
    fun parent(path: String) = path.substringBeforeLast('/', "")

    fun item(o: JSONObject?): DbItem? {
        if (o == null) return null
        val tag = o.optString(".tag")
        if (tag != "file" && tag != "folder") return null
        val path = o.optString("path_display").ifEmpty { return null }
        return DbItem(path, o.optString("name").ifEmpty { path.substringAfterLast('/') }, tag == "folder", o.optLong("size"))
    }

    fun items(entries: JSONArray?): List<DbItem> =
        if (entries == null) emptyList() else (0 until entries.length()).mapNotNull { item(entries.optJSONObject(it)) }

    /** What a folder page shows: folders, then playable files, each by name; nothing else. */
    fun shown(items: List<DbItem>): List<DbItem> {
        val byName = compareBy<DbItem, String>(String.CASE_INSENSITIVE_ORDER) { it.name }
        return items.filter { it.folder }.sortedWith(byName) + items.filter { !it.folder && isAudio(it.name) }.sortedWith(byName)
    }

    /** A track for the queue. Its link is filled in just before it is queued (Dropbox.prepare). */
    fun entry(f: DbItem, art: String? = null) = Entry(
        id = ID + f.path, parentId = ID + parent(f.path), title = title(f.name),
        upnpClass = "object.item.audioItem.musicTrack", container = false, art = art,
        res = Res("", "http-get:*:${mime(f.name)}:*", null, null, null, null),
    )

    fun pathOf(e: Entry?): String? = e?.id?.takeIf { it.startsWith(ID) }?.removePrefix(ID)
}

/**
 * The phone's Dropbox account: PKCE sign-in, read-only listing, and temporary links.
 *
 * Each person signs in to their own Dropbox in the app on their own phone. The refresh token is kept
 * encrypted with the phone's keystore key and never leaves the phone: the streamer is only ever given
 * a temporary link to one file (Dropbox: valid four hours), which mpd fetches straight from Dropbox.
 */
class Dropbox(context: Context, private val store: StreamerStore) {
    private val main = Handler(Looper.getMainLooper())
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** The Dropbox App key in use: the build's own, else one given by link; "" = no Dropbox in the app. */
    var appKey by mutableStateOf(BUILT_IN.ifEmpty { store.dropboxKey().orEmpty() }); private set
    val available: Boolean get() = appKey.isNotEmpty()
    /** A key from a tapped link, waiting for the person to accept it. */
    var offered by mutableStateOf<String?>(null); private set

    var signedIn by mutableStateOf(store.dropboxRefresh() != null); private set
    /** Short problem text from sign-in, "" when fine. */
    var problem by mutableStateOf(""); private set

    @Volatile private var access: String? = null
    @Volatile private var expires = 0L
    private val tokenLock = Any()
    /** path -> (link, made at), reused while young; link -> made at, to know when a queued one gets old. */
    private val links = ConcurrentHashMap<String, Pair<String, Long>>()
    private val made = ConcurrentHashMap<String, Long>()
    private val folders = object : LinkedHashMap<String, Pair<Long, List<DbItem>>>(32, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Pair<Long, List<DbItem>>>?) = size > 100
    }

    // ------------------------------------------------------------ sign-in

    /** The authorize page to open in a Custom Tab. Remembers verifier and state until the callback. */
    fun signInUri(): Uri {
        val verifier = Pkce.random(48)
        val state = Pkce.random(16)
        store.saveDropboxPending(JSONObject().put("v", verifier).put("s", state).put("t", System.currentTimeMillis()).toString())
        problem = ""
        return Uri.parse(AUTHORIZE).buildUpon()
            .appendQueryParameter("client_id", appKey)
            .appendQueryParameter("response_type", "code")
            .appendQueryParameter("redirect_uri", REDIRECT)
            .appendQueryParameter("code_challenge_method", "S256")
            .appendQueryParameter("code_challenge", Pkce.challenge(verifier))
            .appendQueryParameter("state", state)
            .appendQueryParameter("token_access_type", "offline")   // a refresh token, not just 4 hours
            .appendQueryParameter("scope", SCOPES)
            .build()
    }

    /** Handles mucstream://dropbox-callback. Ignores anything this app did not start. */
    fun onRedirect(uri: Uri) {
        if (uri.scheme != "mucstream" || uri.host != "dropbox-callback") return
        val pending = store.dropboxPending()?.let { runCatching { JSONObject(it) }.getOrNull() } ?: return
        val state = uri.getQueryParameter("state")
        if (state == null || state != pending.optString("s")) return
        store.saveDropboxPending(null)     // single use
        if (System.currentTimeMillis() - pending.optLong("t") > 15 * 60_000L) { problem = "Sign-in took too long"; return }
        uri.getQueryParameter("error")?.let { problem = if (it == "access_denied") "" else "Dropbox sign-in failed"; return }
        val code = uri.getQueryParameter("code") ?: return
        scope.launch {
            runCatching {
                withContext(Dispatchers.IO) {
                    tokenCall("grant_type=authorization_code&code=${enc(code)}&redirect_uri=${enc(REDIRECT)}" +
                        "&client_id=$appKey&code_verifier=${enc(pending.optString("v"))}")
                }
            }.onSuccess { signedIn = true; problem = "" }
             .onFailure { problem = "Dropbox sign-in failed" }
        }
    }

    // ------------------------------------------------------------ the key

    /** Handles mucstream://dropbox-key?k=KEY: offers the key, unless this build has its own. */
    fun onKeyLink(uri: Uri) {
        if (uri.scheme != "mucstream" || uri.host != "dropbox-key") return
        val k = DbKey.valid(uri.getQueryParameter("k")) ?: run { problem = "That Dropbox key link is broken"; return }
        if (BUILT_IN.isNotEmpty() || k == appKey) return
        offered = k
    }

    fun dismissOffer() { offered = null }

    /** Uses the offered key. */
    fun acceptOffer() {
        val k = offered ?: return
        offered = null
        useKey(k)
    }

    /** Uses a key typed on the Dropbox screen; false if it isn't shaped like a Dropbox App key. */
    fun enterKey(typed: String): Boolean {
        val k = DbKey.valid(typed.lowercase()) ?: return false
        if (BUILT_IN.isEmpty() && k != appKey) useKey(k)
        return true
    }

    /** A sign-in belongs to one Dropbox app, so any old one goes and SIGN IN shows again. */
    private fun useKey(k: String) {
        signOut()
        store.saveDropboxKey(k)
        appKey = k
        problem = ""
    }

    /** Forgets a key given by link, and the sign-in made with it; Dropbox leaves the Library. */
    fun removeKey() {
        if (BUILT_IN.isNotEmpty()) return
        signOut()
        store.saveDropboxKey(null)
        appKey = ""
        problem = ""
    }

    /** Forgets the sign-in on this phone and asks Dropbox to revoke it. */
    fun signOut() {
        val token = access
        store.saveDropboxRefresh(null)
        store.saveDropboxPending(null)
        access = null; expires = 0
        links.clear(); made.clear()
        synchronized(folders) { folders.clear() }
        signedIn = false
        if (token != null) scope.launch(Dispatchers.IO) { runCatching { post(API + "auth/token/revoke", null, token) } }
    }

    private fun lostSignIn(why: String = "Signed out of Dropbox") = main.post {
        store.saveDropboxRefresh(null)
        access = null
        signedIn = false
        problem = why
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
                if (j?.optString("error") == "invalid_grant") { lostSignIn(); throw DropboxException("Signed out of Dropbox", 401) }
                if (j?.optString("error") == "invalid_client") {
                    // The Dropbox app behind this key is gone or switched off.
                    val msg = if (BUILT_IN.isEmpty()) DEAD_KEY else "Dropbox sign-in failed"
                    lostSignIn(msg); throw DropboxException(msg, code)
                }
                throw DropboxException("Dropbox sign-in failed", code)
            }
            access = j.getString("access_token")
            expires = System.currentTimeMillis() + (j.optLong("expires_in", 14_400) - 60) * 1000
            j.optString("refresh_token").ifEmpty { null }?.let { store.saveDropboxRefresh(it) }
        } finally { c.disconnect() }
    }

    private fun token(): String {
        synchronized(tokenLock) {
            access?.takeIf { System.currentTimeMillis() < expires }?.let { return it }
            val refresh = store.dropboxRefresh() ?: throw DropboxException("Not signed in to Dropbox", 401)
            // A PKCE app refreshes with its app key alone: there is no app secret, and there must never be one.
            tokenCall("grant_type=refresh_token&refresh_token=${enc(refresh)}&client_id=$appKey")
            return access ?: throw DropboxException("Dropbox sign-in failed", 401)
        }
    }

    // --------------------------------------------------------------- calls

    private fun post(url: String, body: JSONObject?, bearer: String): Pair<Int, String> {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 10_000; c.readTimeout = 20_000
        c.requestMethod = "POST"
        c.setRequestProperty("Authorization", "Bearer $bearer")
        try {
            if (body != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = c.responseCode
            val text = (if (code < 400) c.inputStream else c.errorStream)?.use { String(it.readBytes()) }.orEmpty()
            if (code == 429) throw DropboxException("Dropbox is busy, try again shortly", 429)
            return code to text
        } finally { c.disconnect() }
    }

    /** One API call; once more after a fresh token if Dropbox says the old one expired. Blocking. */
    private fun rpc(endpoint: String, body: JSONObject): JSONObject {
        var (code, text) = post(API + endpoint, body, token())
        if (code == 401) { access = null; post(API + endpoint, body, token()).let { code = it.first; text = it.second } }
        if (code == 401) { lostSignIn(); throw DropboxException("Signed out of Dropbox", 401) }
        if (code != 200) {
            val summary = runCatching { JSONObject(text).optString("error_summary") }.getOrNull().orEmpty()
            throw DropboxException(if (summary.startsWith("path/not_found")) "Not in Dropbox any more" else "Dropbox error $code", code)
        }
        return runCatching { JSONObject(text) }.getOrElse { throw DropboxException("Bad answer from Dropbox") }
    }

    /** A folder's entries ("" = the top), every page; recursive for Play on a folder. Cached for 5 minutes. */
    suspend fun list(path: String, recursive: Boolean = false, fresh: Boolean = false): List<DbItem> = withContext(Dispatchers.IO) {
        val key = (if (recursive) "R|" else "|") + path.lowercase()
        val now = System.currentTimeMillis()
        if (!fresh) synchronized(folders) { folders[key]?.let { (at, l) -> if (now - at < CACHE_MS) return@withContext l } }
        val out = ArrayList<DbItem>()
        var j = rpc("files/list_folder", JSONObject().put("path", path).put("recursive", recursive).put("limit", 2000))
        while (true) {
            out += DbParse.items(j.optJSONArray("entries"))
            if (!j.optBoolean("has_more") || out.size >= MAX_LIST) break
            j = rpc("files/list_folder/continue", JSONObject().put("cursor", j.optString("cursor")))
        }
        synchronized(folders) { folders[key] = now to out }
        out
    }

    /** Playable files whose name matches [q], anywhere in the Dropbox. */
    suspend fun search(q: String): List<DbItem> = withContext(Dispatchers.IO) {
        val j = rpc("files/search_v2", JSONObject().put("query", q).put("options",
            JSONObject().put("file_categories", JSONArray().put("audio")).put("max_results", 100).put("filename_only", true)))
        val m = j.optJSONArray("matches") ?: return@withContext emptyList()
        (0 until m.length()).mapNotNull { DbParse.item(m.optJSONObject(it)?.optJSONObject("metadata")?.optJSONObject("metadata")) }
            .filter { !it.folder && DbParse.isAudio(it.name) }
    }

    /** A temporary link to one file, reused while it is less than an hour old. Blocking. */
    fun link(path: String): String {
        val now = System.currentTimeMillis()
        links[path.lowercase()]?.let { (url, at) -> if (now - at < REUSE_MS) return url }
        val url = rpc("files/get_temporary_link", JSONObject().put("path", path)).optString("link")
            .ifEmpty { throw DropboxException("No link from Dropbox") }
        links[path.lowercase()] = url to now
        made[url] = now
        return url
    }

    /** The track with a fresh link, just before it goes in the streamer's queue. Other tracks pass through. Blocking. */
    fun prepare(e: Entry): Entry {
        val path = DbParse.pathOf(e) ?: return e
        return e.copy(res = e.res?.copy(url = link(path)))
    }

    /** A queued Dropbox track whose link is old (or from before the app last started): renew it. */
    fun stale(e: Entry, url: String): Boolean {
        if (DbParse.pathOf(e) == null) return false
        val at = made[url] ?: return true
        return System.currentTimeMillis() - at > RENEW_MS
    }

    /** The folder's picture (cover.jpg, folder.jpg …) as a temporary link, if it has one. */
    suspend fun art(items: List<DbItem>): String? = withContext(Dispatchers.IO) {
        val pic = items.filter { !it.folder }.minByOrNull { f -> DbParse.ART.indexOf(f.name.lowercase()).let { if (it < 0) 99 else it } }
            ?.takeIf { it.name.lowercase() in DbParse.ART } ?: return@withContext null
        runCatching { link(pic.path) }.getOrNull()
    }

    companion object {
        /**
         * The builder's own Dropbox app key, a build setting (dropboxAppKey / DROPBOX_APP_KEY; see
         * BUILDING.md), never kept in the source. Public, PKCE: there is no app secret, and there must
         * never be one. Empty: Dropbox appears only once someone is given a key by link.
         */
        private val BUILT_IN: String = DbKey.valid(BuildConfig.DROPBOX_APP_KEY).orEmpty()
        /** This build carries its own key, so a key link is not needed and the key can't be removed. */
        val builtIn: Boolean get() = BUILT_IN.isNotEmpty()
        const val DEAD_KEY = "This Dropbox key no longer works. Ask for a new one."
        const val REDIRECT = "mucstream://dropbox-callback"
        private const val AUTHORIZE = "https://www.dropbox.com/oauth2/authorize"
        private const val TOKEN = "https://api.dropboxapi.com/oauth2/token"
        private const val API = "https://api.dropboxapi.com/2/"
        private const val SCOPES = "files.metadata.read files.content.read"
        private const val CACHE_MS = 5 * 60_000L
        /** Links last four hours: reuse one for an hour, renew queued ones after three. */
        private const val REUSE_MS = 60 * 60_000L
        const val RENEW_MS = 3 * 60 * 60_000L
        private const val MAX_LIST = 20_000
        private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
    }
}

/** Dropbox App keys as given by link. */
object DbKey {
    private val SHAPE = Regex("^[a-z0-9]{10,32}$")

    /** The key, trimmed, if it looks like a Dropbox App key (lower-case letters and digits); else null. */
    fun valid(k: String?): String? = k?.trim()?.takeIf { SHAPE.matches(it) }

    /** The link that hands [key] to the app. */
    fun link(key: String) = "mucstream://dropbox-key?k=$key"
}

class DropboxException(message: String, val code: Int = 0) : Exception(message)
