package com.mucstream.provision

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DropboxTest {
    private val listing = JSONObject("""{"entries":[
        {".tag":"file","name":"e005 What is Art-Rock.mp3","path_display":"/The Long Track/e005 What is Art-Rock.mp3","size":57269912},
        {".tag":"folder","name":"live","path_display":"/The Long Track/live"},
        {".tag":"file","name":"notes.pdf","path_display":"/The Long Track/notes.pdf","size":10},
        {".tag":"file","name":"cover.jpg","path_display":"/The Long Track/cover.jpg","size":10},
        {".tag":"file","name":"A.FLAC","path_display":"/The Long Track/A.FLAC","size":5},
        {".tag":"folder","name":"Bonus","path_display":"/The Long Track/Bonus"},
        {".tag":"deleted","name":"gone.flac","path_display":"/The Long Track/gone.flac"}],
        "has_more":false}""")

    @Test fun parsesFilesAndFoldersOnly() {
        val items = DbParse.items(listing.getJSONArray("entries"))
        assertEquals(6, items.size)                               // the deleted entry is dropped
        assertTrue(items.first { it.name == "live" }.folder)
        assertEquals(57269912L, items.first().size)
    }

    @Test fun showsFoldersThenPlayableFilesByName() {
        val shown = DbParse.shown(DbParse.items(listing.getJSONArray("entries")))
        assertEquals(listOf("Bonus", "live", "A.FLAC", "e005 What is Art-Rock.mp3"), shown.map { it.name })
    }

    @Test fun mimeFromExtension() {
        // Dropbox's temporary links have no file extension: the streamer goes by this.
        assertEquals("audio/flac", DbParse.mime("A.FLAC"))
        assertEquals("audio/mpeg", DbParse.mime("x.mp3"))
        assertEquals("audio/wav", DbParse.mime("x.wav"))
        assertEquals("audio/aiff", DbParse.mime("x.aif"))
        assertFalse(DbParse.isAudio("cover.jpg"))
        assertFalse(DbParse.isAudio("README"))
    }

    @Test fun trackCarriesItsPathForRenewal() {
        val f = DbItem("/The Long Track/A.FLAC", "A.FLAC", false, 5)
        val e = DbParse.entry(f, art = "https://art")
        assertEquals("A", e.title)
        assertTrue(e.isAudio)
        assertEquals("http-get:*:audio/flac:*", e.res!!.protocolInfo)
        assertEquals("/The Long Track/A.FLAC", DbParse.pathOf(e))
        assertEquals("dropbox:/The Long Track", e.parentId)
        // The id survives the round trip through the streamer's queue (DIDL-Lite).
        val back = Didl.parse(Didl.item(e.copy(res = e.res!!.copy(url = "https://x.dl.dropboxusercontent.com/cd/0/get/abc")))).single()
        assertEquals("/The Long Track/A.FLAC", DbParse.pathOf(back))
        assertNull(DbParse.pathOf(e.copy(id = "0\$qobuz\$1")))
    }

    @Test fun searchMatchShape() {
        val m = JSONObject("""{"match_type":{".tag":"filename"},"metadata":{".tag":"metadata","metadata":
            {".tag":"file","name":"b.wav","path_display":"/x/b.wav","size":3}}}""")
        assertEquals("/x/b.wav", DbParse.item(m.getJSONObject("metadata").getJSONObject("metadata"))?.path)
    }

    @Test fun acceptsOnlyKeyShapedText() {
        assertEquals("abc123def456", DbKey.valid(" abc123def456\n"))
        assertNull(DbKey.valid(null))
        assertNull(DbKey.valid(""))
        assertNull(DbKey.valid("short"))                          // under 10
        assertNull(DbKey.valid("ABC123DEF456"))                   // Dropbox keys are lower case
        assertNull(DbKey.valid("abc123def456&x=1"))
        assertNull(DbKey.valid("a".repeat(33)))
    }

    @Test fun keyLinkIsTheAppsScheme() {
        assertEquals("mucstream://dropbox-key?k=abc123def456", DbKey.link("abc123def456"))
    }
}
