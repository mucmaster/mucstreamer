package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class PkceTest {
    @Test fun challengeMatchesRfc7636Example() {
        // RFC 7636 appendix B.
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", Pkce.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"))
    }

    @Test fun randomIsUrlSafeAndFresh() {
        val a = Pkce.random(48)
        assertEquals(64, a.length)
        assert(a.matches(Regex("[A-Za-z0-9_-]+")))
        assertNotEquals(a, Pkce.random(48))
    }
}
