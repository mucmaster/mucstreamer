package com.mucstream.provision

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/** Whether a search is under way. Only the latest counts: an older one, overtaken by more typing, may
 *  still be waiting for its reply, and its end doesn't end the newer one's. */
internal class Searching {
    private var latest by mutableStateOf<Any?>(null)
    val on: Boolean get() = latest != null

    suspend fun during(search: suspend () -> Unit) {
        val me = Any()
        latest = me
        try { search() } finally { if (latest === me) latest = null }
    }
}
