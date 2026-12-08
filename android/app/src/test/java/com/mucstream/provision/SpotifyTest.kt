package com.mucstream.provision

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SpotifyTest {
    private val images = """[{"url":"https://i.scdn.co/640","width":640,"height":640},
        {"url":"https://i.scdn.co/300","width":300,"height":300},{"url":"https://i.scdn.co/64","width":64,"height":64}]"""

    @Test fun artPicksSmallestBigEnough() {
        val a = JSONObject("""{"images":$images}""").getJSONArray("images")
        assertEquals("https://i.scdn.co/300", SpParse.art(a, 160))
        assertEquals("https://i.scdn.co/640", SpParse.art(a, 600))
        assertEquals("https://i.scdn.co/640", SpParse.art(a, 2000))
    }

    @Test fun artRefusesPlainHttp() {
        val a = JSONObject("""{"i":[{"url":"http://i.scdn.co/640","width":640}]}""").getJSONArray("i")
        assertNull(SpParse.art(a))
    }

    @Test fun trackWithAlbum() {
        val t = SpParse.track(JSONObject("""{"type":"track","id":"t1","uri":"spotify:track:t1","name":"Song","duration_ms":201000,
            "track_number":3,"artists":[{"name":"A"},{"name":"B"}],
            "album":{"id":"al","uri":"spotify:album:al","name":"Record","images":$images}}"""))!!
        assertEquals("A, B", t.subtitle)
        assertEquals("spotify:album:al", t.albumUri)
        assertEquals("Record", t.albumTitle)
        assertEquals(3, t.trackNo)
        assertEquals("https://i.scdn.co/640", t.big)
    }

    @Test fun episodesAreSkipped() {
        assertNull(SpParse.track(JSONObject("""{"type":"episode","id":"e","name":"Pod"}""")))
    }

    @Test fun savedItemsPageWithOffsets() {
        val p = SpParse.page(JSONObject("""{"items":[{"added_at":"x","track":{"id":"a","name":"A"}},{"track":null},
            {"item":{"id":"b","name":"B"}}],"total":120,"next":"https://api.spotify.com/v1/me/tracks?offset=53"}"""),
            SpParse::track, 50, wrapped = true)
        assertEquals(listOf("a", "b"), p.items.map { it.id })
        assertEquals("53", p.next)
        assertEquals(120, p.total)
    }

    @Test fun cursorPageAndLastPage() {
        val p = SpParse.page(JSONObject("""{"items":[{"id":"x","name":"X"}],"next":"https://n","cursors":{"after":"x"}}"""),
            SpParse::artist, 0)
        assertEquals("x", p.next)
        val last = SpParse.page(JSONObject("""{"items":[{"id":"y","name":"Y"}],"next":null,"total":1}"""), SpParse::artist, 0)
        assertNull(last.next)
    }

    @Test fun nowPlaying() {
        val n = SpParse.now(JSONObject("""{"is_playing":true,"progress_ms":61500,"device":{"id":"d1","name":"mucstream","is_active":true},
            "context":{"uri":"spotify:album:al"},"item":{"type":"track","id":"t","name":"T","duration_ms":1000}}"""))
        assertEquals(true, n.playing)
        assertEquals("d1", n.device?.id)
        assertEquals(61500, n.progressMs)
        assertEquals("spotify:album:al", n.contextUri)
    }

    @Test fun pkceChallengeMatchesRfc7636Example() {
        // RFC 7636 appendix B.
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", Pkce.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"))
    }
}
