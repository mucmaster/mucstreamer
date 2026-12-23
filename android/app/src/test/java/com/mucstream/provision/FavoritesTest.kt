package com.mucstream.provision

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FavoritesTest {
    private fun track(url: String, id: String = "t1") = Entry(id, "p", "So What", "object.item.audioItem.musicTrack", false,
        artist = "Miles Davis", album = "Kind of Blue", res = Res(url, "http-get:*:audio/flac:*", "0:09:22.000", 44100, 16, null), track = 1)

    private fun album(id: String, artist: String? = "Miles Davis") =
        Entry(id, "p", "Kind of Blue", "object.container.album.musicAlbum", true, artist = artist)

    private fun same(a: Entry, b: Entry) = Favorites.keys(a, "uuid:nas").any { it in Favorites.keys(b, "uuid:nas") }

    @Test fun entrySurvivesTheTrip() {
        val e = track("http://nas:8200/MediaItems/1.flac")
        assertEquals(e, entryFromJson(JSONObject(entryToJson(e).toString())))
    }

    @Test fun qobuzTrackIsTheSameOnAnyAddress() {
        assertTrue(same(track("http://10.0.0.1:9090/qobuz/track/version/1/trackId/7"), track("http://10.0.0.2:9090/qobuz/track/version/1/trackId/7")))
        assertFalse(same(track("http://10.0.0.1:9090/qobuz/track/version/1/trackId/7"), track("http://10.0.0.1:9090/qobuz/track/version/1/trackId/8")))
        assertFalse(same(track("http://nas:8200/MediaItems/1.flac"), track("http://nas:8200/MediaItems/2.flac")))
    }

    @Test fun nasAlbumIsTheSameUnderItsArtist() {
        assertTrue(same(album("1\$7\$1"), album("1\$6\$3\$1")))
        assertFalse(same(album("1\$7\$1", null), album("1\$7\$2", null)))
        // Qobuz has several editions of one title: only the id counts.
        assertFalse(same(album("0\$qobuz\$album\$1"), album("0\$qobuz\$album\$2")))
    }

    @Test fun whatCanBeAFavorite() {
        assertTrue(Favorites.can(DbParse.entry(DbItem("/Live/Set.flac", "Set.flac", false))))
        assertTrue(Favorites.can(DbParse.album(DbItem("/Live", "Live", true))))
        assertFalse(Favorites.can(Entry("", "", "radio", "", false)))
    }

    @Test fun listFromTheStreamer() {
        val list = Favorites.parse(JSONObject("""{"favorites": [
            {"fav": "a1", "kind": "album", "container": true, "id": "x", "title": "Kind of Blue", "udn": "uuid:nas", "available": false},
            {"fav": "b2", "kind": "track", "container": false, "id": "dropbox:/a.flac", "title": "a", "udn": "", "available": true,
             "res": {"url": "", "protocolInfo": "http-get:*:audio/flac:*"}}]}"""))!!
        assertEquals(listOf("a1", "b2"), list.map { it.fav })
        assertTrue(list[0].album && !list[0].available && !list[0].dropbox)
        assertTrue(!list[1].album && list[1].dropbox)
    }

    @Test fun tabsFromTheStreamer() {
        assertTrue(Favorites.parseTabs(JSONObject("""{"favorites": []}""")).isEmpty())   // an older streamer
        val (id, name, items) = Favorites.parseTabs(JSONObject("""{"favorites": [], "tabs": [{"id": "t1", "name": "Mood music", "items": [
            {"fav": "c3", "kind": "track", "container": false, "id": "x", "title": "So What", "udn": "uuid:nas", "available": true,
             "res": {"url": "http://nas:8200/MediaItems/1.flac", "protocolInfo": "http-get:*:audio/flac:*"}}]}]}""")).single()
        assertEquals("t1" to "Mood music", id to name)
        val tab = Saved(id, name).apply { this.items.addAll(items) }
        assertEquals("c3", tab.of(track("http://nas:8200/MediaItems/1.flac"), "uuid:nas")?.fav)
        assertEquals(null, tab.of(track("http://nas:8200/MediaItems/2.flac"), "uuid:nas"))
    }

    @Test fun playedTodayFromTheStreamer() {
        assertEquals(null, Favorites.parse(JSONObject("""{"favorites": []}"""), "played"))   // an older streamer
        val f = Favorites.parse(JSONObject("""{"favorites": [], "tabs": [], "played": [
            {"fav": "d4", "kind": "track", "container": false, "id": "x", "title": "So What", "udn": "uuid:nas", "available": true, "saved": false,
             "res": {"url": "http://nas:8200/MediaItems/1.flac", "protocolInfo": "http-get:*:audio/flac:*"}}]}"""), "played")!!.single()
        assertEquals("d4" to "So What", f.fav to f.entry.title)
    }
}
