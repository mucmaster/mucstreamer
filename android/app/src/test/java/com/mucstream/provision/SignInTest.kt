package com.mucstream.provision

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

/** Browsers waiting to sign in come in GET /status's "signin" (mucstream_browsers.pending). */
class SignInTest {
    @Test fun readsWaitingBrowsers() {
        val s = SignIn.parse(JSONObject("""{"name":"quintet","signin":[
            {"pin":"042917","name":"Firefox Linux","address":"172.16.20.5","expires":1765900000}]}"""))
        assertEquals(listOf(SignIn("042917", "Firefox Linux", "172.16.20.5", 1765900000)), s)
    }

    @Test fun olderStreamerHasNone() {
        assertEquals(emptyList<SignIn>(), SignIn.parse(JSONObject("""{"name":"triad"}""")))
        assertEquals(emptyList<SignIn>(), SignIn.parse(null))
    }

    @Test fun skipsMalformed() {
        val s = SignIn.parse(JSONObject("""{"signin":[{"pin":"12"},{"pin":"123456"}]}"""))
        assertEquals(listOf(SignIn("123456", "Browser", "", 0)), s)
    }
}
