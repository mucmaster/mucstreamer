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

    /** For moving a queue with the add-on's tracks. Asks the streamers [names] ahead of time whether they can play them. */
    suspend fun check(r: Remote, names: List<String>) {}

    /** Whether [name] can be chosen, from what [check] has heard so far. */
    fun offered(name: String): Boolean = true

    /** Why [name] can't play them, or null if it can. Throws when it can't be asked. */
    suspend fun refusal(r: Remote, name: String): String? = null
}
