package com.mucstream.provision

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RecordLabelTest {
    @Test fun figuresAsTheStreamerSendsThem() {
        val f = RecordFigures.parse(JSONObject("""{"lines": {"left": [[["CPU ", null, null], ["12 %", "#a0c8b0", null]]],
            "right": [[["mpd", null, "#7fbf8e"]]], "title": "QUINTET", "sub": "(quintet.local)",
            "net": [["ETHERNET", null, null]], "link": [["Link", "#eee4d4", null]], "rim": [["1.37.1", null, null]]},
            "phrases": ["joy", "music"]}"""))!!
        assertEquals(listOf(Piece("CPU "), Piece("12 %", 0xFFA0C8B0.toInt())), f.lines.left[0])
        assertEquals(0xFF7FBF8E.toInt(), f.lines.right[0][0].dot)
        assertEquals(listOf("joy", "music"), f.phrases)
        assertTrue(f.lines.spoken().startsWith("MUCstreamer, QUINTET, CPU 12 %, mpd"))
    }

    @Test fun theSongWhenThereIsNothingToPlay() {
        val f = RecordFigures.parse(JSONObject("""{"lines": {"left": [], "right": [], "title": "", "sub": "", "net": [], "link": [], "rim": []},
            "phrases": ["joy"], "song": {"title": "Été", "artist": "", "album": "Hush"}}"""))!!
        assertEquals(SongCredit("Été", "", "Hush"), f.song)
        assertEquals("Hush", f.song!!.sub)
        assertEquals("MUCstreamer · Between Songs", SongCredit.OURS.sub)
    }

    @Test fun anOlderStreamerHasNoLabel() = assertNull(RecordFigures.parse(JSONObject("{}")))

    @Test fun phrasesAreAsciiBits() =
        assertEquals("01101010", Rec.phraseBits("joy").take(8).joinToString("") { if (it) "1" else "0" })

    @Test fun theLineRunsLeftToRight() {
        for (t in listOf(0.0, 0.3, 7.77, 90_000.2)) {
            val xs = ArrayList<Double>()
            val ys = ArrayList<Double>()
            Rec.line(Rec.phraseBits("joy"), t) { x, y -> xs += x; ys += y }
            assertEquals(Rec.BITS[0].toDouble(), xs.first(), 0.001)
            assertTrue(xs.last() > Rec.END - 4)
            assertTrue(xs.zipWithNext().all { (a, b) -> b >= a - 1e-6 })
            assertTrue(ys.all { it in Rec.MID - 175..Rec.MID + 175 })
        }
    }
}
