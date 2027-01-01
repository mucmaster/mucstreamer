package com.mucstream.provision

import org.w3c.dom.Document
import org.w3c.dom.Element
import org.w3c.dom.Node
import java.io.ByteArrayInputStream
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.util.Base64
import javax.xml.parsers.DocumentBuilderFactory

/*
 * A small UPnP control point: SOAP actions, device descriptions, DIDL-Lite,
 * ContentDirectory (browse/search a media server) and the OpenHome services
 * upmpdcli offers (Playlist, Time, Info, Product). Blocking calls: run them
 * off the main thread.
 */

class UpnpException(val code: Int, message: String) : Exception(message)

object Xml {
    private val factory = DocumentBuilderFactory.newInstance().apply {
        isNamespaceAware = true
        // No DTDs or external entities from the network.
        runCatching { setFeature("http://apache.org/xml/features/disallow-doctype-decl", true) }
        isExpandEntityReferences = false
    }

    fun parse(bytes: ByteArray): Document = synchronized(factory) { factory.newDocumentBuilder() }
        .parse(ByteArrayInputStream(bytes))

    fun parse(text: String): Document = parse(text.toByteArray(Charsets.UTF_8))

    fun escape(s: String): String = buildString(s.length) {
        for (c in s) when (c) {
            '&' -> append("&amp;"); '<' -> append("&lt;"); '>' -> append("&gt;")
            '"' -> append("&quot;"); '\'' -> append("&apos;")
            else -> append(c)
        }
    }

    /** Direct child elements with this local name. */
    fun children(e: Element, local: String): List<Element> {
        val out = ArrayList<Element>()
        var n = e.firstChild
        while (n != null) {
            if (n is Element && (n.localName ?: n.nodeName) == local) out += n
            n = n.nextSibling
        }
        return out
    }

    fun child(e: Element, local: String): Element? = children(e, local).firstOrNull()

    fun text(e: Element, local: String): String? = child(e, local)?.textContent?.trim()

    /** All descendant elements with this local name, any namespace. */
    fun all(n: Node, local: String): List<Element> {
        val list = when (n) {
            is Document -> n.getElementsByTagNameNS("*", local)
            is Element -> n.getElementsByTagNameNS("*", local)
            else -> return emptyList()
        }
        return List(list.length) { list.item(it) as Element }
    }
}

object Http {
    fun get(url: String, timeout: Int = 5000, max: Int = 2 shl 20): ByteArray {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = timeout; c.readTimeout = timeout
        c.setRequestProperty("User-Agent", "MUCstreamer")
        try {
            if (c.responseCode !in 200..299) throw UpnpException(c.responseCode, "HTTP ${c.responseCode} from $url")
            return c.inputStream.use { it.readNBytes(max) }
        } finally {
            c.disconnect()
        }
    }
}

object Soap {
    fun call(controlUrl: String, service: String, action: String, args: List<Pair<String, String>> = emptyList(),
             timeout: Int = 8000): Map<String, String> {
        val body = buildString {
            append("""<?xml version="1.0" encoding="utf-8"?>""")
            append("""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>""")
            append("<u:$action xmlns:u=\"$service\">")
            for ((k, v) in args) append("<$k>").append(Xml.escape(v)).append("</$k>")
            append("</u:$action></s:Body></s:Envelope>")
        }.toByteArray(Charsets.UTF_8)
        val c = URL(controlUrl).openConnection() as HttpURLConnection
        c.connectTimeout = timeout; c.readTimeout = timeout
        c.requestMethod = "POST"
        c.doOutput = true
        c.setRequestProperty("Content-Type", "text/xml; charset=\"utf-8\"")
        c.setRequestProperty("SOAPACTION", "\"$service#$action\"")
        c.setRequestProperty("User-Agent", "MUCstreamer")
        try {
            c.outputStream.use { it.write(body) }
            val code = c.responseCode
            val bytes = (if (code < 400) c.inputStream else c.errorStream)?.use { it.readBytes() } ?: ByteArray(0)
            return parseResponse(code, bytes, action)
        } finally {
            c.disconnect()
        }
    }

    fun parseResponse(code: Int, bytes: ByteArray, action: String): Map<String, String> {
        val doc = runCatching { Xml.parse(bytes) }.getOrNull()
            ?: throw UpnpException(code, "$action: bad response (HTTP $code)")
        Xml.all(doc, "UPnPError").firstOrNull()?.let {
            val ec = Xml.text(it, "errorCode")?.toIntOrNull() ?: code
            throw UpnpException(ec, "$action: ${Xml.text(it, "errorDescription") ?: "error $ec"}")
        }
        if (code >= 400) throw UpnpException(code, "$action: HTTP $code")
        val resp = Xml.all(doc, "${action}Response").firstOrNull()
            ?: throw UpnpException(code, "$action: no response element")
        val out = LinkedHashMap<String, String>()
        var n = resp.firstChild
        while (n != null) {
            if (n is Element) out[n.localName ?: n.nodeName] = n.textContent
            n = n.nextSibling
        }
        return out
    }
}

data class UpnpService(val type: String, val controlUrl: String)

data class UpnpDevice(val name: String, val udn: String, val type: String, val location: String, val services: List<UpnpService>) {
    /** First service whose type starts with [prefix] (version-agnostic). */
    fun service(prefix: String): UpnpService? = services.firstOrNull { it.type.startsWith(prefix) }

    companion object {
        fun fetch(location: String): UpnpDevice = parse(location, Http.get(location))

        fun parse(location: String, bytes: ByteArray): UpnpDevice {
            val doc = Xml.parse(bytes)
            val root = doc.documentElement
            val base = Xml.text(root, "URLBase")?.takeIf { it.isNotEmpty() } ?: location
            val dev = Xml.child(root, "device") ?: throw UpnpException(0, "no device in $location")
            val services = Xml.all(dev, "service").map {
                UpnpService(Xml.text(it, "serviceType").orEmpty(), resolve(base, Xml.text(it, "controlURL").orEmpty()))
            }
            return UpnpDevice(
                Xml.text(dev, "friendlyName").orEmpty(), Xml.text(dev, "UDN").orEmpty(),
                Xml.text(dev, "deviceType").orEmpty(), location, services,
            )
        }

        fun resolve(base: String, path: String): String =
            runCatching { URI(base).resolve(path.replace(" ", "%20")).toString() }.getOrDefault(path)
    }
}

// ------------------------------------------------------------- DIDL-Lite

data class Res(val url: String, val protocolInfo: String, val duration: String?, val sampleRate: Int?, val bitsPerSample: Int?, val bitrate: Int?) {
    val mime: String get() = protocolInfo.split(':').getOrNull(2).orEmpty()
}

/** One container or item from a media server (or an OpenHome playlist entry). */
data class Entry(
    val id: String,
    val parentId: String,
    val title: String,
    val upnpClass: String,
    val container: Boolean,
    val artist: String? = null,
    val album: String? = null,
    val art: String? = null,
    val res: Res? = null,
    val track: Int? = null,
    val childCount: Int? = null,
) {
    val isAudio: Boolean get() = !container && upnpClass.startsWith("object.item.audioItem") && res != null
    val isAlbum: Boolean get() = container && upnpClass.startsWith("object.container.album")
    val isArtist: Boolean get() = container && upnpClass.startsWith("object.container.person")
    val seconds: Int? get() = res?.duration?.let { Didl.seconds(it) }
    /** The "Similar Artists" link that some servers put first on an artist's page. */
    val isSimilarArtists: Boolean get() = container && SIMILAR.containsMatchIn(id)

    private companion object { val SIMILAR = Regex("/artist/[^/]+/similar$") }
}

/** Such an artist's page as shown: the albums, then the link to similar artists. Null for any other list. */
internal fun artistPage(items: List<Entry>): Pair<List<Entry>, List<Entry>>? {
    val (similar, albums) = items.partition { it.isSimilarArtists }
    return if (similar.isEmpty() || albums.isEmpty()) null else albums to similar
}

object Didl {
    private const val HEAD = """<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">"""

    fun parse(xml: String, base: String? = null): List<Entry> {
        if (xml.isBlank()) return emptyList()
        val doc = Xml.parse(xml)
        val root = doc.documentElement
        val out = ArrayList<Entry>()
        var n = root.firstChild
        while (n != null) {
            if (n is Element) {
                val kind = n.localName ?: n.nodeName
                if (kind == "container" || kind == "item") out += entry(n, kind == "container", base)
            }
            n = n.nextSibling
        }
        return out
    }

    private fun entry(e: Element, container: Boolean, base: String?): Entry {
        val res = Xml.children(e, "res").map { r ->
            Res(
                url = fix(r.textContent.trim(), base),
                protocolInfo = r.getAttribute("protocolInfo"),
                duration = r.getAttribute("duration").ifEmpty { null },
                sampleRate = r.getAttribute("sampleFrequency").toIntOrNull(),
                bitsPerSample = r.getAttribute("bitsPerSample").toIntOrNull(),
                bitrate = r.getAttribute("bitrate").toIntOrNull(),
            )
        }
        // Prefer an http-get resource; among those, the richest one.
        val best = res.filter { it.protocolInfo.startsWith("http-get") && it.url.startsWith("http") }
            .maxByOrNull { (it.sampleRate ?: 0) * 100 + (it.bitsPerSample ?: 0) }
            ?: res.firstOrNull()
        val artist = Xml.children(e, "artist").firstOrNull { it.getAttribute("role").isEmpty() || it.getAttribute("role") == "AlbumArtist" }
            ?: Xml.child(e, "artist")
        return Entry(
            id = e.getAttribute("id"),
            parentId = e.getAttribute("parentID"),
            title = Xml.text(e, "title").orEmpty(),
            upnpClass = Xml.text(e, "class").orEmpty(),
            container = container,
            artist = (artist?.textContent?.trim() ?: Xml.text(e, "creator"))?.ifEmpty { null },
            album = Xml.text(e, "album")?.ifEmpty { null },
            art = Xml.text(e, "albumArtURI")?.ifEmpty { null }?.let { fix(it, base) },
            res = best,
            track = Xml.text(e, "originalTrackNumber")?.toIntOrNull(),
            childCount = e.getAttribute("childCount").toIntOrNull(),
        )
    }

    private fun fix(url: String, base: String?) =
        if (base == null || url.startsWith("http")) url else UpnpDevice.resolve(base, url)

    /** Metadata for one track, as OpenHome Insert wants it. */
    fun item(e: Entry): String = buildString {
        append(HEAD)
        append("<item id=\"").append(Xml.escape(e.id)).append("\" parentID=\"").append(Xml.escape(e.parentId))
            .append("\" restricted=\"1\">")
        append("<dc:title>").append(Xml.escape(e.title)).append("</dc:title>")
        e.artist?.let { append("<upnp:artist>").append(Xml.escape(it)).append("</upnp:artist>") }
        e.artist?.let { append("<dc:creator>").append(Xml.escape(it)).append("</dc:creator>") }
        e.album?.let { append("<upnp:album>").append(Xml.escape(it)).append("</upnp:album>") }
        e.art?.let { append("<upnp:albumArtURI>").append(Xml.escape(it)).append("</upnp:albumArtURI>") }
        e.track?.let { append("<upnp:originalTrackNumber>").append(it).append("</upnp:originalTrackNumber>") }
        append("<upnp:class>").append(Xml.escape(e.upnpClass.ifEmpty { "object.item.audioItem.musicTrack" })).append("</upnp:class>")
        e.res?.let { r ->
            append("<res protocolInfo=\"").append(Xml.escape(r.protocolInfo)).append('"')
            r.duration?.let { append(" duration=\"").append(Xml.escape(it)).append('"') }
            r.sampleRate?.let { append(" sampleFrequency=\"").append(it).append('"') }
            r.bitsPerSample?.let { append(" bitsPerSample=\"").append(it).append('"') }
            append('>').append(Xml.escape(r.url)).append("</res>")
        }
        append("</item></DIDL-Lite>")
    }

    /** "H:MM:SS(.fff)" -> seconds. */
    fun seconds(d: String): Int? {
        val p = d.substringBefore('.').split(':').mapNotNull { it.toIntOrNull() }
        if (p.isEmpty()) return null
        return p.fold(0) { acc, v -> acc * 60 + v }
    }
}

// ------------------------------------------------------ ContentDirectory

/** One page of a container's children. [raw] is the server's DIDL-Lite, kept so the list can be saved. */
class Page(val entries: List<Entry>, val total: Int, val raw: List<String> = emptyList())

class MediaServer(val device: UpnpDevice) {
    private val cd = device.service("urn:schemas-upnp-org:service:ContentDirectory:")
        ?: throw UpnpException(0, "${device.name} has no ContentDirectory")
    val name: String get() = device.name

    /** The server answers TotalMatches 0 (some of upmpdcli's own). It then builds the whole list for
     *  every request, whatever part is asked for (~10 s for 500 favourite tracks), so ask for all of it at once. */
    @Volatile var totalsUnknown = false; private set

    /** How many children to ask for per request. */
    val pageSize: Int get() = if (totalsUnknown) WHOLE else 100

    /** [fresh] skips the in-memory copy (it still updates it). */
    fun browse(id: String, start: Int = 0, count: Int = 100, sort: String = "", fresh: Boolean = false): Page =
        cached("B|$id|$start|$count|$sort", fresh) {
            val r = Soap.call(cd.controlUrl, cd.type, "Browse", listOf(
                "ObjectID" to id, "BrowseFlag" to "BrowseDirectChildren", "Filter" to "*",
                "StartingIndex" to start.toString(), "RequestedCount" to count.toString(), "SortCriteria" to sort,
            ), timeout = SERVER_TIMEOUT)
            page(r, start, count)
        }

    fun search(criteria: String, container: String = "0", start: Int = 0, count: Int = 50): Page = cached("S|$criteria|$container|$start|$count") {
        val r = Soap.call(cd.controlUrl, cd.type, "Search", listOf(
            "ContainerID" to container, "SearchCriteria" to criteria, "Filter" to "*",
            "StartingIndex" to start.toString(), "RequestedCount" to count.toString(), "SortCriteria" to "",
        ), timeout = SERVER_TIMEOUT)
        page(r, start, count)
    }

    /** A fresh copy of the first [atLeast] children of [id] (at least one request), as one page. Blocking. */
    fun browseFirst(id: String, atLeast: Int): Page {
        val entries = ArrayList<Entry>()
        val raw = ArrayList<String>()
        var total: Int
        do {
            val p = browse(id, entries.size, pageSize, fresh = true)
            entries += p.entries; raw += p.raw; total = p.total
        } while (p.entries.isNotEmpty() && entries.size < total && entries.size < atLeast)
        return Page(entries, total, raw)
    }

    /** The children of [id] saved on the phone last time, or null. Blocking. */
    fun saved(id: String): Page? {
        val s = ListStore.read(storeKey(id)) ?: return null
        if (s.totalsUnknown) totalsUnknown = true
        val entries = runCatching { s.pages.flatMap { Didl.parse(it, device.location) } }.getOrNull() ?: return null
        return Page(entries, s.total, s.pages)
    }

    /** Saves the children of [id] loaded so far; [ms] is how long the server took to send them. Blocking. */
    fun save(id: String, page: Page, ms: Long = 0) {
        if (page.raw.sumOf { it.length.toLong() } > ListStore.MAX_SAVED) return
        ListStore.write(storeKey(id), ListStore.Saved(page.raw, page.total, totalsUnknown), slow = ms >= SLOW_MS)
    }

    /** Where the whole list for container [id] from the streamer's index is saved. */
    fun wholeKey(id: String) = device.udn + "|whole|" + id

    /** Containers of this server that were slow to load last time, most recently used first. Blocking. */
    fun slowLists(max: Int): List<String> = ListStore.slow(device.udn + "|", max).map { it.removePrefix(device.udn + "|") }

    private fun storeKey(id: String) = device.udn + "|" + id

    /** Recent answers, so going back, reopening an album or repeating a search is instant
     *  (some of upmpdcli's own servers take seconds per list). Kept for the app's lifetime, per server. */
    private fun cached(key: String, fresh: Boolean = false, load: () -> Page): Page {
        val k = device.udn + "|" + key
        val now = System.currentTimeMillis()
        if (!fresh) synchronized(cache) { cache[k]?.let { (at, page) -> if (now - at < CACHE_MS) return page } }
        val page = load()
        synchronized(cache) { cache[k] = now to page }
        return page
    }

    private fun page(r: Map<String, String>, start: Int, count: Int): Page {
        val xml = r["Result"].orEmpty()
        val entries = Didl.parse(xml, device.location)
        val reported = r["TotalMatches"]?.toIntOrNull()
        if (reported == 0 && entries.isNotEmpty()) totalsUnknown = true
        return Page(entries, total(reported, start, entries.size, count), listOf(xml))
    }

    companion object {
        /** upmpdcli's own servers: the first call after a restart signs in and fetches whole lists (~30 s); upmpdcli itself gives up at 60 s. */
        const val SERVER_TIMEOUT = 60_000
        const val CACHE_MS = 30 * 60_000L
        /** "Everything" for servers that don't say how much there is. */
        const val WHOLE = 5000
        /** A list that took this long is refreshed ahead of time when the player opens. */
        const val SLOW_MS = 3000L
        private val cache = object : LinkedHashMap<String, Pair<Long, Page>>(64, 0.75f, true) {
            override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Pair<Long, Page>>) = size > 400
        }

        /** The container's size from a reply: TotalMatches when the server knows it. Without it
         *  (some of upmpdcli's own servers answer 0), a short page is the end; a full one may have more. */
        fun total(reported: Int?, start: Int, got: Int, asked: Int): Int {
            val seen = start + got
            if (reported != null && reported > 0 && reported >= seen) return reported
            return if (got == 0 || got < asked) seen else seen + 1
        }

        fun quote(q: String) = "\"" + q.replace("\\", "\\\\").replace("\"", "\\\"") + "\""
        fun albums(q: String) = "upnp:class derivedfrom \"object.container.album.musicAlbum\" and dc:title contains ${quote(q)}"
        fun artists(q: String) = "upnp:class derivedfrom \"object.container.person.musicArtist\" and dc:title contains ${quote(q)}"
        fun tracks(q: String) = "upnp:class derivedfrom \"object.item.audioItem\" and dc:title contains ${quote(q)}"
    }
}

// ---------------------------------------------------------------- OpenHome

data class QueueEntry(val id: Long, val uri: String, val entry: Entry?)

data class TimeInfo(val seconds: Int, val duration: Int, val trackCount: Long)

/** The OpenHome side of upmpdcli: the queue (Playlist), position (Time), current track (Info). */
class OpenHome(val device: UpnpDevice) {
    private val pl = device.service("urn:av-openhome-org:service:Playlist:") ?: throw UpnpException(0, "${device.name} has no OpenHome Playlist")
    private val time = device.service("urn:av-openhome-org:service:Time:")
    private val info = device.service("urn:av-openhome-org:service:Info:")
    private val product = device.service("urn:av-openhome-org:service:Product:")

    private fun p(action: String, vararg args: Pair<String, String>) = Soap.call(pl.controlUrl, pl.type, action, args.toList())

    fun play() { usePlaylist(); p("Play") }
    fun pause() { p("Pause") }
    fun stop() { p("Stop") }
    fun next() { p("Next") }
    fun previous() { p("Previous") }
    fun seekSeconds(s: Int) { p("SeekSecondAbsolute", "Value" to s.toString()) }
    fun seekId(id: Long) { usePlaylist(); p("SeekId", "Value" to id.toString()) }
    fun transportState(): String = p("TransportState")["Value"].orEmpty()
    fun currentId(): Long = p("Id")["Value"]?.toLongOrNull() ?: 0
    fun deleteId(id: Long) { p("DeleteId", "Value" to id.toString()) }
    fun deleteAll() { p("DeleteAll") }

    /** (token, ids) */
    fun idArray(): Pair<Long, List<Long>> {
        val r = p("IdArray")
        return (r["Token"]?.toLongOrNull() ?: 0) to ids(r["Array"].orEmpty())
    }

    fun insert(afterId: Long, e: Entry): Long {
        val r = p("Insert", "AfterId" to afterId.toString(), "Uri" to e.res!!.url, "Metadata" to Didl.item(e))
        return r["NewId"]?.toLongOrNull() ?: 0
    }

    fun readList(ids: List<Long>): List<QueueEntry> {
        if (ids.isEmpty()) return emptyList()
        return trackList(p("ReadList", "IdList" to ids.joinToString(" "))["TrackList"].orEmpty())
    }

    fun time(): TimeInfo? = time?.let {
        val r = Soap.call(it.controlUrl, it.type, "Time")
        TimeInfo(r["Seconds"]?.toIntOrNull() ?: 0, r["Duration"]?.toIntOrNull() ?: 0, r["TrackCount"]?.toLongOrNull() ?: 0)
    }

    /** What is playing now, whatever the source (also another app through AVTransport). */
    fun track(): Entry? = info?.let {
        val r = Soap.call(it.controlUrl, it.type, "Track")
        Didl.parse(r["Metadata"].orEmpty()).firstOrNull()
            ?: r["Uri"]?.takeIf { u -> u.isNotEmpty() }?.let { u -> Entry("", "", u.substringAfterLast('/'), "", false) }
    }

    private var sourceTypes: List<String>? = null

    /** Whether the Playlist is the active source: false while another app plays through AV; null if unknown. */
    fun playlistActive(): Boolean? {
        val pr = product ?: return null
        val types = sourceTypes ?: Xml.all(Xml.parse(Soap.call(pr.controlUrl, pr.type, "SourceXml")["Value"].orEmpty()), "Source")
            .map { Xml.text(it, "Type").orEmpty() }.also { sourceTypes = it }
        val index = Soap.call(pr.controlUrl, pr.type, "SourceIndex")["Value"]?.toIntOrNull() ?: return null
        return types.getOrNull(index)?.equals("Playlist", ignoreCase = true)
    }

    /** Make the Playlist the active source (after another control point used AV). */
    private fun usePlaylist() {
        val pr = product ?: return
        runCatching { Soap.call(pr.controlUrl, pr.type, "SetSourceIndexByName", listOf("Value" to "Playlist")) }
    }

    companion object {
        fun ids(b64: String): List<Long> {
            if (b64.isBlank()) return emptyList()
            val raw = Base64.getMimeDecoder().decode(b64.trim())
            return List(raw.size / 4) { i ->
                ((raw[4 * i].toLong() and 0xff) shl 24) or ((raw[4 * i + 1].toLong() and 0xff) shl 16) or
                    ((raw[4 * i + 2].toLong() and 0xff) shl 8) or (raw[4 * i + 3].toLong() and 0xff)
            }
        }

        fun trackList(xml: String): List<QueueEntry> {
            if (xml.isBlank()) return emptyList()
            val doc = Xml.parse(xml)
            return Xml.all(doc, "Entry").map { e ->
                QueueEntry(
                    Xml.text(e, "Id")?.toLongOrNull() ?: 0,
                    Xml.text(e, "Uri").orEmpty(),
                    runCatching { Didl.parse(Xml.child(e, "Metadata")?.textContent.orEmpty()).firstOrNull() }.getOrNull(),
                )
            }
        }
    }
}
