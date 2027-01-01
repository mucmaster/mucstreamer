package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Parsing against responses shaped like MiniDLNA's and upmpdcli's (names and addresses made up). */
class UpnpTest {
    private fun fixture(name: String) = javaClass.getResource("/upnp/$name")!!.readBytes()

    @Test fun mediaServerDescription() {
        val d = UpnpDevice.parse("http://192.0.2.61:8200/rootDesc.xml", fixture("minidlna-root.xml"))
        assertEquals("nas", d.name)
        assertEquals("uuid:4d696e69-444c-164e-9d41-020000000002", d.udn)
        assertEquals("http://192.0.2.61:8200/ctl/ContentDir",
            d.service("urn:schemas-upnp-org:service:ContentDirectory:")!!.controlUrl)
    }

    @Test fun rendererDescription() {
        val loc = "http://192.0.2.60:49152/uuid-c06087b8-5071-3bba-66b0-020000000001/description.xml"
        val d = UpnpDevice.parse(loc, fixture("upmpdcli-av.xml"))
        assertEquals("MucStream_AV", d.name)
        assertEquals("http://192.0.2.60:49152/uuid-c06087b8-5071-3bba-66b0-020000000001/ctl-urn-schemas-upnp-org-service-AVTransport-1",
            d.service("urn:schemas-upnp-org:service:AVTransport:")!!.controlUrl)
        assertNull(d.service("urn:av-openhome-org:service:Playlist:"))
    }

    @Test fun browseTracks() {
        val r = Soap.parseResponse(200, fixture("minidlna-album-tracks.xml"), "Browse")
        assertEquals("1", r["TotalMatches"])
        val e = Didl.parse(r["Result"]!!).single()
        assertEquals("Example Track", e.title)
        assertEquals("Example Artist", e.artist)
        assertEquals("Example Album", e.album)
        assertTrue(e.isAudio)
        assertEquals("http://192.0.2.61:8200/MediaItems/10950.mp3", e.res!!.url)
        assertEquals("audio/mpeg", e.res!!.mime)
        assertEquals(190, e.seconds)
        assertEquals("MP3 128", quality(e.res))
    }

    @Test fun searchAlbums() {
        val r = Soap.parseResponse(200, fixture("minidlna-search-albums.xml"), "Search")
        assertEquals("17", r["TotalMatches"])
        val albums = Didl.parse(r["Result"]!!)
        assertEquals(2, albums.size)
        assertTrue(albums.all { it.isAlbum && it.container && !it.isAudio })
        assertEquals("Artist A & Artist B", albums[0].artist)
        assertEquals(15, albums[1].childCount)
    }

    @Test fun itemMetadataRoundTrips() {
        val e = Didl.parse(Soap.parseResponse(200, fixture("minidlna-album-tracks.xml"), "Browse")["Result"]!!).single()
        val back = Didl.parse(Didl.item(e.copy(art = "http://x/a.jpg?a=1&b=2"))).single()
        assertEquals(e.title, back.title)
        assertEquals(e.artist, back.artist)
        assertEquals(e.res!!.url, back.res!!.url)
        assertEquals(e.res!!.protocolInfo, back.res!!.protocolInfo)
        assertEquals("http://x/a.jpg?a=1&b=2", back.art)
    }

    @Test fun soapFault() {
        val body = """<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>
            <faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">
            <errorCode>708</errorCode><errorDescription>Unsupported search criteria</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"""
        val e = runCatching { Soap.parseResponse(500, body.toByteArray(), "Search") }.exceptionOrNull() as UpnpException
        assertEquals(708, e.code)
    }

    @Test fun openHomeIds() {
        assertEquals(listOf(1L, 2L, 4294967295L), OpenHome.ids("AAAAAQAAAAL/////"))
        assertTrue(OpenHome.ids("").isEmpty())
    }

    @Test fun openHomeTrackList() {
        val meta = Xml.escape(Didl.item(Entry("1", "0", "Song & Dance", "object.item.audioItem.musicTrack", false,
            artist = "A", res = Res("http://n/1.flac", "http-get:*:audio/flac:*", "0:04:01", 96000, 24, null))))
        val xml = "<TrackList><Entry><Id>7</Id><Uri>http://n/1.flac</Uri><Metadata>$meta</Metadata></Entry></TrackList>"
        val q = OpenHome.trackList(xml).single()
        assertEquals(7L, q.id)
        assertEquals("Song & Dance", q.entry!!.title)
        assertEquals("FLAC 96/24", quality(q.entry!!.res))
        assertEquals(241, q.entry!!.seconds)
    }

    @Test fun searchQuoting() {
        assertEquals("upnp:class derivedfrom \"object.item.audioItem\" and dc:title contains \"say \\\"hi\\\"\"",
            MediaServer.tracks("say \"hi\""))
        assertFalse(MediaServer.albums("x").contains("audioItem"))
    }

    @Test fun durations() {
        assertEquals(3723, Didl.seconds("1:02:03.500"))
        assertEquals(59, Didl.seconds("0:00:59"))
        assertNull(Didl.seconds(""))
    }

    @Test fun indexEntry() {
        val o = org.json.JSONObject("""{"id":"1$7$299$0","parentId":"1$7$299","title":"Example Track","class":"object.item.audioItem.musicTrack",
            "container":false,"artist":"Example Artist","res":{"url":"http://192.0.2.61:8200/MediaItems/10950.mp3",
            "protocolInfo":"http-get:*:audio/mpeg:DLNA.ORG_PN=MP3","duration":"0:03:10.989","sampleRate":44100,"bitrate":128000}}""")
        val e = entryFromJson(o)
        assertTrue(e.isAudio)
        assertEquals("Example Artist", e.artist)
        assertNull(e.art)
        assertEquals(44100, e.res!!.sampleRate)
        assertEquals(190, e.seconds)
    }

    @Test fun totalWhenServerKnowsIt() {
        assertEquals(1257, MediaServer.total(1257, 0, 100, 100))
        assertEquals(1257, MediaServer.total(1257, 1200, 57, 100))
    }

    @Test fun totalWhenServerAnswersZero() {
        // some of upmpdcli's own servers: a short page is the end, so no extra (10 s) request for an empty one.
        assertEquals(506, MediaServer.total(0, 0, 506, 5000))
        assertEquals(306, MediaServer.total(0, 200, 106, 200))
        // A full page may have more after it.
        assertEquals(101, MediaServer.total(0, 0, 100, 100))
        assertEquals(100, MediaServer.total(0, 100, 0, 100))
        assertEquals(7, MediaServer.total(null, 0, 7, 100))
    }

    @Test fun artistListsAlbumsBeforeSimilarArtists() {
        fun box(id: String, cls: String) = Entry(id, "0", id, cls, container = true)
        val similar = box("0\$tunes\$/artist/12345/similar", "object.container.storageFolder")
        val albums = listOf(box("0\$tunes\$/album/a1", "object.container.album.musicAlbum"),
            box("0\$tunes\$/album/a2", "object.container.album.musicAlbum"))
        assertEquals(albums to listOf(similar), artistPage(listOf(similar) + albums))
        // No albums, or not an artist's page: shown as the server lists it.
        assertNull(artistPage(listOf(similar)))
        assertNull(artistPage(albums))
        assertNull(artistPage(emptyList()))
    }
}
