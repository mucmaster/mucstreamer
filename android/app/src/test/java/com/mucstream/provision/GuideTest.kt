package com.mucstream.provision

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class GuideTest {
    @Test fun blocks() {
        val b = parseGuide("""
            # Title

            <!-- web-only -->
            See the [README](../README.md).
            <!-- /web-only -->

            ## Start
            <!-- screenshot: later -->
            <p><img src="assets/app/a.webp" width="240" alt="One"> <img src="assets/app/b.webp" alt="Two"></p>

            A paragraph
            over two lines.

            - Outer
              still outer.
              - Inner
            1. First
        """.trimIndent())
        assertEquals(listOf(
            GuideBlock.Heading(1, "Title"),
            GuideBlock.Heading(2, "Start"),
            GuideBlock.Pictures(listOf(Picture("assets/app/a.webp", "One"), Picture("assets/app/b.webp", "Two"))),
            GuideBlock.Para("A paragraph over two lines."),
            GuideBlock.Item(0, null, "Outer still outer."),
            GuideBlock.Item(1, null, "Inner"),
            GuideBlock.Item(0, "1.", "First"),
        ), b)
    }

    @Test fun inline() {
        assertEquals(listOf(
            Run("Restart ", bold = true), Run("name", bold = true, italic = true),
            Run(" or "), Run("x.apk", code = true), Run(", "),
            Run("Releases", url = "https://example.com/r"), Run(" and "), Run("BUILDING.md"), Run("."),
        ), parseInline("**Restart *name*** or `x.apk`, [Releases](https://example.com/r) and [BUILDING.md](../BUILDING.md)."))
    }

    // The real guide: every picture it shows is a relative docs/assets path, and the README link stays out.
    @Test fun realGuide() {
        val md = File("../../docs/user-guide.md").readText()
        val blocks = parseGuide(md)
        val pics = blocks.filterIsInstance<GuideBlock.Pictures>().flatMap { it.pictures }
        assertTrue(pics.isNotEmpty())
        pics.forEach { assertTrue(it.src, File("../../docs/${it.src}").isFile) }
        assertFalse(blocks.toString().contains("README"))
    }

    // The setup tour's pictures are app screenshots in docs/assets/app, which the build copies.
    @Test fun setupTourPictures() {
        assertEquals(7, SETUP_TOUR.size)
        SETUP_TOUR.forEach {
            assertTrue(it.src, it.src.startsWith("assets/app/") && File("../../docs/${it.src}").isFile)
            if (it.tapX != null) assertTrue(it.tapX in 0f..1f && it.tapY!! in 0f..1f)
        }
    }
}
