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
        val f = file(key) ?: return null
        if (!f.exists()) return null
        return runCatching {
            val j = JSONObject(f.readText())
            if (j.optString("key") != key) return null
            val a = j.getJSONArray("pages")
            f.setLastModified(System.currentTimeMillis())
            Saved(List(a.length()) { a.getString(it) }, j.getInt("total"), j.optBoolean("unknown"))
        }.getOrNull()
    }

    /** Blocking. */
    fun write(key: String, saved: Saved) {
        val f = file(key) ?: return
        runCatching {
            val j = JSONObject().put("key", key).put("total", saved.total).put("unknown", saved.totalsUnknown)
                .put("pages", JSONArray(saved.pages))
            val tmp = File(f.parentFile, f.name + ".tmp")
            tmp.writeText(j.toString())
            tmp.renameTo(f)
            trim()
        }
    }

    private fun file(key: String): File? = dir?.let { File(it, sha(key)) }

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
