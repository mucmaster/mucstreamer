package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MoveTest {
    private val link = "http://192.0.2.65:49149/tunes/track/12345?x=1"

    @Test fun linkOnAnotherHost() {
        assertEquals("http://192.0.2.70:49149/tunes/track/12345?x=1", Move.onHost(link, "192.0.2.70"))
    }

    @Test fun ipv6HostGetsBrackets() {
        assertEquals("http://[fe80::1]:49149/tunes/track/12345?x=1", Move.onHost(link, "fe80::1"))
        assertEquals("http://[fe80::1]:49149/tunes/track/12345?x=1", Move.onHost(link, "[fe80::1]"))
    }

    @Test fun nasAndDropboxLinksAreUnchanged() {
        val nas = "http://192.0.2.61:8200/MediaItems/1234.flac"
        val dbx = "https://uc1234.dl.dropboxusercontent.com/cd/0/get/abc?dl=1#x"
        assertEquals(nas, Move.linkFor(nas, "192.0.2.70"))
        assertEquals(dbx, Move.linkFor(dbx, "192.0.2.70"))
    }

    @Test fun entryKeepsMetadata() {
        val nas = "http://192.0.2.61:8200/MediaItems/1234.flac"
        val e = Entry("1", "0", "Song", "object.item.audioItem.musicTrack", false, artist = "A",
            res = Res(nas, "http-get:*:audio/flac:*", "0:06:52", 44100, 16, null))
        val moved = Move.entryFor(QueueEntry(7, nas, e), "192.0.2.70")
        assertEquals("Song", moved.title)
        assertEquals("A", moved.artist)
        assertEquals(nas, moved.res!!.url)
        assertEquals("http-get:*:audio/flac:*", moved.res!!.protocolInfo)
    }

    @Test fun entryWithoutMetadataStillPlays() {
        val moved = Move.entryFor(QueueEntry(7, "http://nas/x.flac", null), "h")
        assertTrue(moved.isAudio)
        assertEquals("http://nas/x.flac", moved.res!!.url)
    }

    private val queue = listOf(QueueEntry(1, "http://nas/1", null), QueueEntry(2, "http://tunes/2", null),
        QueueEntry(3, "http://nas/3", null), QueueEntry(4, "http://radio/4", null), QueueEntry(5, "http://nas/5", null))
    private fun whyNot(uri: String) = when { "tunes" in uri -> "no Tunes"; "radio" in uri -> "no Radio"; else -> null }

    @Test fun unplayableTracksStayBehind() {
        assertEquals(listOf(1L, 3L, 5L), Move.playable(queue, 3) { whyNot(it) }.map { it.id })
        assertEquals(queue, Move.playable(queue, 2) { null })
    }

    @Test fun unplayableCurrentTrackSaysWhy() {
        assertEquals("no Tunes", assertThrows(IllegalStateException::class.java) { Move.playable(queue, 2) { whyNot(it) } }.message)
        assertEquals("no Radio", assertThrows(IllegalStateException::class.java) { Move.playable(queue, 4) { whyNot(it) } }.message)
    }

    @Test fun resumeAddsElapsedSeconds() {
        assertEquals(143, Move.resumeAt(143, 0))
        assertEquals(143, Move.resumeAt(143, 499))
        assertEquals(144, Move.resumeAt(143, 500))
        assertEquals(145, Move.resumeAt(143, 1700))
    }
}
