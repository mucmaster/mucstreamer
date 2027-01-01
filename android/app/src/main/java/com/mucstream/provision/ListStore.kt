package com.mucstream.provision

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

/**
 * The last copy of each library list (a container's children), kept on the phone so
 * a list shows at once, even after the app was closed, while a fresh copy loads.
 * Stored as the server's own DIDL-Lite pages; app files are excluded from backup.
 */
object ListStore {
    /** What was saved for one container: its DIDL-Lite pages, the total, and whether the server reports totals. */
    class Saved(val pages: List<String>, val total: Int, val totalsUnknown: Boolean)

    private var dir: File? = null
    private const val LIMIT = 20L shl 20

    fun init(context: Context) {
        if (dir == null) dir = File(context.filesDir, "lists").apply { mkdirs() }
    }

    /** Blocking. */
    fun read(key: String): Saved? {
        val f = file(key)?.takeIf { it.exists() } ?: file(key, slow = true)?.takeIf { it.exists() } ?: return null
        return runCatching {
            val j = JSONObject(f.readText())
            if (j.optString("key") != key) return null
            val a = j.getJSONArray("pages")
            f.setLastModified(System.currentTimeMillis())
            Saved(List(a.length()) { a.getString(it) }, j.getInt("total"), j.optBoolean("unknown"))
        }.getOrNull()
    }

    /** Blocking. [slow]: the server took long to send it, so it is worth refreshing ahead of time (see [slow]). */
    fun write(key: String, saved: Saved, slow: Boolean = false) {
        val f = file(key, slow) ?: return
        runCatching {
            file(key, !slow)?.delete()
            val j = JSONObject().put("key", key).put("total", saved.total).put("unknown", saved.totalsUnknown)
                .put("pages", JSONArray(saved.pages))
            val tmp = File(f.parentFile, f.name + ".tmp")
            tmp.writeText(j.toString())
            tmp.renameTo(f)
            trim()
        }
    }

    /** A whole list as the streamer's index sent it ({version, items}), or null. Blocking. */
    fun readWhole(key: String): JSONObject? {
        val f = file(key)?.takeIf { it.exists() } ?: return null
        return runCatching {
            val j = JSONObject(f.readText())
            if (j.optString("key") != key) return null
            f.setLastModified(System.currentTimeMillis())
            j.getJSONObject("whole")
        }.getOrNull()
    }

    /** Blocking. */
    fun writeWhole(key: String, whole: JSONObject) {
        val f = file(key) ?: return
        runCatching {
            val tmp = File(f.parentFile, f.name + ".tmp")
            tmp.writeText(JSONObject().put("key", key).put("whole", whole).toString())
            tmp.renameTo(f)
            trim()
        }
    }

    /** Deletes every saved list whose key starts with [prefix] (a server's udn and "|"). Blocking. */
    fun forget(prefix: String) {
        val files = dir?.listFiles() ?: return
        for (f in files) {
            val key = runCatching { JSONObject(f.readText()).optString("key") }.getOrNull() ?: continue
            if (key.startsWith(prefix)) f.delete()
        }
    }

    /** Lists bigger than this aren't saved: one huge list (all 30,000 tracks) would push out all the others. */
    const val MAX_SAVED = 4L shl 20

    /** Keys starting with [prefix] whose list was slow to load, most recently used first. Blocking. */
    fun slow(prefix: String, max: Int): List<String> {
        val files = dir?.listFiles { f -> f.name.endsWith(SLOW) } ?: return emptyList()
        return files.sortedByDescending { it.lastModified() }.mapNotNull { f ->
            runCatching { JSONObject(f.readText()).optString("key") }.getOrNull()?.takeIf { it.startsWith(prefix) }
        }.take(max)
    }

    private const val SLOW = ".slow"

    private fun file(key: String, slow: Boolean = false): File? = dir?.let { File(it, sha(key) + if (slow) SLOW else "") }

    private fun trim() {
        val files = dir?.listFiles() ?: return
        var total = files.sumOf { it.length() }
        if (total <= LIMIT) return
        for (f in files.sortedBy { it.lastModified() }) {
            if (total <= LIMIT * 8 / 10) break
            total -= f.length(); f.delete()
        }
    }

    private fun sha(s: String) = MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }
}
