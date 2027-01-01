package com.mucstream.provision

import android.content.Context
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import java.io.File
import java.security.MessageDigest

/** Album art: memory cache, then a disk cache, then the network. */
object ArtCache {
    private val memory = object : LruCache<String, ImageBitmap>(48 shl 20) {
        override fun sizeOf(key: String, value: ImageBitmap) = value.width * value.height * 4
    }
    /** NAS servers (MiniDLNA on a Pi-class box) choke on many parallel requests. */
    private val gate = Semaphore(4)
    private const val DISK_LIMIT = 150L shl 20

    fun cached(url: String, size: Int): ImageBitmap? = memory.get("$size|$url")

    suspend fun load(context: Context, url: String, size: Int): ImageBitmap? {
        val key = "$size|$url"
        memory.get(key)?.let { return it }
        return withContext(Dispatchers.IO) {
            val dir = File(context.cacheDir, "art").apply { mkdirs() }
            val file = File(dir, sha(url))
            val bytes = if (file.exists()) runCatching { file.readBytes() }.getOrNull().also { file.setLastModified(System.currentTimeMillis()) }
            else gate.withPermit {
                runCatching { Http.get(url, timeout = 8000, max = 8 shl 20) }.getOrNull()
            }?.also { b ->
                runCatching { file.writeBytes(b); trim(dir) }
            }
            bytes?.let { decode(it, size) }?.also { memory.put(key, it) }
        }
    }

    private fun decode(b: ByteArray, size: Int): ImageBitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(b, 0, b.size, bounds)
        if (bounds.outWidth <= 0) return null
        var sample = 1
        while (bounds.outWidth / (sample * 2) >= size && bounds.outHeight / (sample * 2) >= size) sample *= 2
        val opts = BitmapFactory.Options().apply { inSampleSize = sample }
        return BitmapFactory.decodeByteArray(b, 0, b.size, opts)?.asImageBitmap()
    }

    private fun trim(dir: File) {
        val files = dir.listFiles() ?: return
        var total = files.sumOf { it.length() }
        if (total <= DISK_LIMIT) return
        for (f in files.sortedBy { it.lastModified() }) {
            if (total <= DISK_LIMIT * 8 / 10) break
            total -= f.length(); f.delete()
        }
    }

    private fun sha(s: String) = MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }
}

/** Album art for [url], or a quiet placeholder. [px] is the decode size. [missing] is shown instead when there
 *  is none: no [url], or nothing could be loaded from it. */
@Composable
fun Art(url: String?, modifier: Modifier, shape: Shape, px: Int = 256, placeholder: Color = Color(0xFF17171A),
        missing: (@Composable () -> Unit)? = null) {
    val ctx = LocalContext.current
    // produceState keeps its value when the keys change, so reset it on every new url:
    // otherwise Now playing keeps the previous track's art (the old image is non-null,
    // so the new one was never loaded).
    var none by remember { mutableStateOf(url == null) }
    val img by produceState(url?.let { ArtCache.cached(it, px) }, url, px) {
        none = url == null
        value = url?.let { ArtCache.cached(it, px) }
        if (url != null && value == null) { value = ArtCache.load(ctx, url, px); none = value == null }
    }
    if (none && missing != null) { Box(modifier.clip(shape)) { missing() }; return }
    Box(modifier.clip(shape).background(placeholder)) {
        img?.let { Image(it, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize()) }
    }
}
