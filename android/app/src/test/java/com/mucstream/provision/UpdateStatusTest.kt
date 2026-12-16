package com.mucstream.provision

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

/** The UPDATES row reads GET /updates (mucstream_update.status). */
class UpdateStatusTest {
    private fun parse(s: String) = UpdateStatus.parse(JSONObject(s))

    @Test fun upToDate() {
        val u = parse("""{"settings":{"mode":"auto"},"level":"none","running":false,"lastCheck":1765800000,
            "pending":0,"securityPending":0,"waiting":"","result":"up to date"}""")
        assertEquals("auto", u.mode)
        assertEquals("Up to date", u.summary)
    }

    @Test fun neverChecked() {
        val u = parse("""{"settings":{"mode":"check"},"level":"none","lastCheck":null,"pending":0}""")
        assertEquals("Not checked yet", u.summary)
        assertFalse(u.running)
    }

    @Test fun waitingWithSecurity() {
        val u = parse("""{"settings":{"mode":"check"},"level":"security","lastCheck":1,"pending":4,"securityPending":1}""")
        assertEquals("security", u.level)
        assertEquals("4 waiting · 1 security", u.summary)
    }

    @Test fun waitingForPlayback() {
        val u = parse("""{"settings":{"mode":"auto"},"level":"routine","lastCheck":1,"pending":2,"waiting":"playing"}""")
        assertEquals("2 waiting · after playback", u.summary)
    }

    @Test fun runningWins() {
        assertEquals("Updating", parse("""{"running":true,"pending":3,"lastCheck":1}""").summary)
    }

    @Test fun failure() {
        assertEquals("Update failed: E: x", parse("""{"lastCheck":1,"result":"update failed: E: x"}""").summary)
    }

    @Test fun failureShownOverWaiting() {
        val u = parse("""{"lastCheck":1,"level":"routine","pending":3,"result":"update failed: E: x"}""")
        assertEquals("Update failed: E: x", u.summary)
        assertEquals("failed", u.dot)
    }

    @Test fun dotBlinksWhileUpdatingThenFollowsLevel() {
        assertEquals("updating", parse("""{"running":true,"level":"routine","pending":3,"lastCheck":1}""").dot)
        assertEquals("none", parse("""{"level":"none","lastCheck":1,"result":"updated"}""").dot)
        assertEquals("security", parse("""{"level":"security","pending":2,"lastCheck":1}""").dot)
    }

    @Test fun modesInOrder() {
        assertEquals(listOf("auto", "check", "off"), UpdateStatus.MODES.keys.toList())
    }
}
