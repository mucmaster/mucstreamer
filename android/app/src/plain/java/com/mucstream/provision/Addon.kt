package com.mucstream.provision

import androidx.compose.runtime.Composable

/**
 * An optional add-on: one more music service, played through a server on the streamer itself (mucstream_ext.py).
 * There is none in this app, so everything here answers "nothing". A build whose copy of the source has
 * src/addon/java uses the Addon there instead of this one (build.gradle.kts).
 */
internal object Addon {
    /** What a factory reset clears of it, or null. */
    val resetClears: String? = null

    /** Whether [uri] is a track on a streamer's own add-on server: it plays with that streamer's sign-in, and the
     *  rate its server gives is the best the account allows, not the track's. */
    fun ownsLink(uri: String): Boolean = false

    /** Whether [id] is an object of the add-on's server. */
    fun ownsId(id: String): Boolean = false

    /** Called as the status page opens, and every few seconds while it is open. */
    fun load(r: Remote, name: String) {}

    /** Its row on the status page. */
    @Composable fun StatusRow(r: Remote, name: String) {}

    // For moving a queue to another streamer. A service is the name of a music service that a streamer must be
    // signed in to before it can play its tracks; each has its own answer.

    /** The service [uri] needs, or null if any streamer can play it. */
    fun service(uri: String): String? = null

    /** Asks the streamers [names] ahead of time whether they can play the tracks of [services]. */
    suspend fun check(r: Remote, names: List<String>, services: Collection<String>) {}

    /** Why [name] can't play [service], from what [check] has heard so far; null if it can, or hasn't answered yet. */
    fun whyNot(name: String, service: String): String? = null

    /** The same, asking [name] if need be: null if it can. Throws when it can't be asked. */
    suspend fun refusal(r: Remote, name: String, service: String): String? = null
}
