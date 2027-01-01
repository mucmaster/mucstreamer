package com.mucstream.provision

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.net.URI

/**
 * Moving what one streamer plays to another: its queue, in order, without the tracks the receiver
 * can't play, and the current track from the same second. The receiver's queue is replaced; the
 * donor keeps its own, whole and stopped. Not a synchronised copy: the two never play together on purpose.
 */
object Move {
    /** Outlives the player screen, which closes as soon as the receiver is playing. */
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** Which side the next player's cover slides in from (1 right, -1 left, 0 none); read once. */
    @Volatile private var arrival = 0
    fun arriveFrom(side: Int) { arrival = side }
    fun takeArrival(): Int = arrival.also { arrival = 0 }

    /**
     * [uri] as the streamer at [host] should play it. An add-on's link ([Addon]) is pointed at
     * that streamer's own server (same port on every streamer), so it plays with its own sign-in and doesn't
     * depend on the donor staying up. NAS and Dropbox links are the same from every streamer.
     */
    fun linkFor(uri: String, host: String): String = if (Addon.ownsLink(uri)) onHost(uri, host) else uri

    /** [uri] with [host] in place of its own. */
    internal fun onHost(uri: String, host: String): String {
        val u = URI(uri)
        val h = if (':' in host && !host.startsWith("[")) "[$host]" else host
        return buildString {
            append(u.scheme).append("://").append(h)
            if (u.port != -1) append(':').append(u.port)
            append(u.rawPath)
            u.rawQuery?.let { append('?').append(it) }
        }
    }

    /** The queue entry ready to insert on the streamer at [host]. */
    fun entryFor(q: QueueEntry, host: String): Entry {
        val link = linkFor(q.uri, host)
        val e = q.entry ?: Entry("", "", q.uri.substringAfterLast('/'), "object.item.audioItem.musicTrack", false)
        return e.copy(res = e.res?.copy(url = link) ?: Res(link, "http-get:*:*:*", null, null, null, null))
    }

    /**
     * What of [queue] moves: all but the tracks [whyNot] gives a reason for (the receiver can't play them).
     * Without the current track there is no move: then it throws with that reason.
     */
    internal fun playable(queue: List<QueueEntry>, currentId: Long, whyNot: (String) -> String?): List<QueueEntry> {
        queue.firstOrNull { it.id == currentId }?.let { whyNot(it.uri) }?.let { throw IllegalStateException(it) }
        return queue.filter { whyNot(it.uri) == null }
    }

    /** Where playback resumes: the second read, plus the whole seconds that passed since (rounded). */
    fun resumeAt(seconds: Int, elapsedMs: Long): Int = seconds + ((elapsedMs + 500) / 1000).toInt()

    /**
     * Moves [from]'s queue and place to the streamer [to]. [started] runs on the main thread once [to]
     * plays (the rest of the queue fills in after it, one insert per track); [failed] gets a short reason.
     * [services]: what the queue's tracks need ([Addon.service]).
     */
    fun run(remote: Remote, from: OpenHome, to: String, services: Collection<String>, started: () -> Unit, failed: (String) -> Unit) = scope.launch {
        var stage = "Couldn't reach $to"
        try {
            // First, as it can take a while: the place in the track is read after it, and nothing has changed
            // if it says no. Asked twice, as a slow streamer can outlast one request's timeout.
            val reasons = HashMap<String, String?>()
            for (s in services) reasons[s] = Addon.refusal(remote, to, s)
            stage = "Couldn't read the queue"
            val t0 = System.currentTimeMillis()
            val time = from.time()
            val playing = from.transportState().let { it == "Playing" || it == "Buffering" }
            val currentId = from.currentId()
            val ids = from.idArray().second
            val byId = ids.chunked(40).flatMap { from.readList(it) }.associateBy { it.id }
            val queue = ids.mapNotNull { byId[it] }
            // Usually none: a service that came into the queue after it was last shown.
            for (s in queue.mapNotNull { Addon.service(it.uri) }.distinct()) if (s !in reasons) reasons[s] = Addon.refusal(remote, to, s)
            val list = playable(queue, currentId) { uri -> Addon.service(uri)?.let { reasons[it] }?.let { "$to: $it" } }.take(Music.MAX_INSERT)
            if (list.isEmpty()) throw IllegalStateException("Nothing to move")
            val at = list.indexOfFirst { it.id == currentId }.coerceAtLeast(0)

            stage = "Couldn't reach $to"
            val loc = remote.music(to)?.optJSONObject("renderer")?.optString("location").orEmpty()
            if (loc.isEmpty()) throw IllegalStateException("$to: player not running")
            val target = OpenHome(UpnpDevice.fetch(loc))
            val host = URI(loc).host
            fun entry(i: Int) = entryFor(list[i], host)

            stage = "$to didn't start"
            target.deleteAll()
            val startId = target.insert(0L, entry(at))
            target.seekId(startId)
            if (!playing) target.pause()
            val seconds = time?.seconds ?: 0
            if (seconds > 0) seekWhenReady(target) { resumeAt(seconds, if (playing) System.currentTimeMillis() - t0 else 0) }
            // A seek that timed out can leave mpd stopped: make sure it plays.
            if (playing && runCatching { target.transportState() }.getOrDefault("") == "Stopped") runCatching { target.seekId(startId) }
            // Stopped only now: a moment of both rather than a gap.
            if (playing) runCatching { from.stop() }
            withContext(Dispatchers.Main) { started() }

            stage = "Part of the queue didn't move"
            var after = startId
            for (i in at + 1 until list.size) after = target.insert(after, entry(i))
            after = 0L
            for (i in 0 until at) after = target.insert(after, entry(i))
        } catch (e: Exception) {
            val why = if (e is IllegalStateException) e.message ?: stage else stage
            withContext(Dispatchers.Main) { failed(why) }
        }
    }

    /**
     * Seeks once mpd has the track open. While mpd is still buffering the new stream, upmpdcli's
     * call to it times out and the Seek fails (seen on the streamers: "mpd_run_seek_pos failed:
     * Timeout", action error -911). So wait until the position starts counting, then seek, and
     * try again if it still times out. A seek that never succeeds doesn't stop the move.
     */
    private suspend fun seekWhenReady(oh: OpenHome, at: () -> Int) {
        // Up to ~20 s for the first second of playback.
        for (i in 0 until 100) {
            val t = runCatching { oh.time() }.getOrNull()
            val st = runCatching { oh.transportState() }.getOrDefault("")
            if ((t?.seconds ?: 0) > 0 || st == "Paused") break
            delay(200)
        }
        repeat(SEEK_TRIES) {
            val target = at()
            if (runCatching { oh.seekSeconds(target) }.isSuccess) return
            delay(1500)
            // The timed-out seek may still have gone through in mpd.
            val now = runCatching { oh.time()?.seconds }.getOrNull() ?: return@repeat
            if (kotlin.math.abs(now - at()) <= 2) return
        }
    }

    private const val SEEK_TRIES = 3
}
