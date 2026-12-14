package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MoveTest {
    private val qobuz = "http://172.16.20.65:49149/qobuz/track/version/1/trackId/12345"

    @Test fun qobuzLinkPointsAtReceiversOwnServer() {
        assertTrue(Move.isQobuz(qobuz))
        assertEquals("http://172.16.20.70:49149/qobuz/track/version/1/trackId/12345", Move.linkFor(qobuz, "172.16.20.70"))
    }

    @Test fun ipv6HostGetsBrackets() {
        assertEquals("http://[fe80::1]:49149/qobuz/track/version/1/trackId/12345", Move.linkFor(qobuz, "fe80::1"))
        assertEquals("http://[fe80::1]:49149/qobuz/track/version/1/trackId/12345", Move.linkFor(qobuz, "[fe80::1]"))
    }

    @Test fun nasAndDropboxLinksAreUnchanged() {
        val nas = "http://192.168.253.61:8200/MediaItems/1234.flac"
        val dbx = "https://uc1234.dl.dropboxusercontent.com/cd/0/get/abc?dl=1#x"
        assertFalse(Move.isQobuz(nas))
        assertEquals(nas, Move.linkFor(nas, "172.16.20.70"))
        assertEquals(dbx, Move.linkFor(dbx, "172.16.20.70"))
    }

    @Test fun entryKeepsMetadataWithNewLink() {
        val e = Entry("1", "0", "Song", "object.item.audioItem.musicTrack", false, artist = "A",
            res = Res(qobuz, "http-get:*:audio/flac:*", "0:06:52", 44100, 16, null))
        val moved = Move.entryFor(QueueEntry(7, qobuz, e), "172.16.20.70")
        assertEquals("Song", moved.title)
        assertEquals("A", moved.artist)
        assertEquals("http://172.16.20.70:49149/qobuz/track/version/1/trackId/12345", moved.res!!.url)
        assertEquals("http-get:*:audio/flac:*", moved.res!!.protocolInfo)
    }

    @Test fun entryWithoutMetadataStillPlays() {
        val moved = Move.entryFor(QueueEntry(7, "http://nas/x.flac", null), "h")
        assertTrue(moved.isAudio)
        assertEquals("http://nas/x.flac", moved.res!!.url)
    }

    @Test fun resumeAddsElapsedSeconds() {
        assertEquals(143, Move.resumeAt(143, 0))
        assertEquals(143, Move.resumeAt(143, 499))
        assertEquals(144, Move.resumeAt(143, 500))
        assertEquals(145, Move.resumeAt(143, 1700))
    }
}
