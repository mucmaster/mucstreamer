package com.mucstream.provision

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.yield
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SearchingTest {
    @Test fun onUntilTheSearchEnds() = runBlocking {
        val s = Searching()
        assertFalse(s.on)
        s.during { assertTrue(s.on) }
        assertFalse(s.on)
        runCatching { s.during { error("no reply") } }
        assertFalse(s.on)
    }

    @Test fun overtakenSearchDoesNotEndTheNewerOne() = runBlocking {
        val s = Searching()
        val oldReply = CompletableDeferred<Unit>()
        val newReply = CompletableDeferred<Unit>()
        // Cancelled by more typing, but its request can't be called back.
        val old = launch(start = CoroutineStart.UNDISPATCHED) { s.during { withContext(NonCancellable) { oldReply.await() } } }
        old.cancel()
        val new = launch(start = CoroutineStart.UNDISPATCHED) { s.during { newReply.await() } }
        oldReply.complete(Unit); old.join(); yield()
        assertTrue(s.on)
        newReply.complete(Unit); new.join()
        assertFalse(s.on)
    }
}
