package com.mucstream.provision

import android.graphics.ImageDecoder
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

// The user guide, read from docs/user-guide.md, which the build copies into the APK (assets/guide/) with the
// pictures it shows. Only the Markdown the guide uses is understood: headings, paragraphs, - and 1. lists
// (nested by indent), **bold**, *italic*, `code`, [links](...), and a line of <p><img src=...></p> pictures.
// Text between <!-- web-only --> and <!-- /web-only --> (links to the README and other repository files)
// is left out here; links to repository files show as plain text.

private const val GUIDE_DIR = "guide"

internal sealed class GuideBlock {
    data class Heading(val level: Int, val text: String) : GuideBlock()
    data class Para(val text: String) : GuideBlock()
    /** [depth] 0 is the outer list; [marker] is "1." etc. for a numbered item, null for a bullet. */
    data class Item(val depth: Int, val marker: String?, val text: String) : GuideBlock()
    data class Pictures(val pictures: List<Picture>) : GuideBlock()
}

internal data class Picture(val src: String, val alt: String)

internal fun parseGuide(md: String): List<GuideBlock> {
    val out = mutableListOf<GuideBlock>()
    var para: StringBuilder? = null
    var item: Triple<Int, String?, StringBuilder>? = null
    var webOnly = false
    fun flush() {
        para?.let { out += GuideBlock.Para(it.toString()) }
        item?.let { (d, m, t) -> out += GuideBlock.Item(d, m, t.toString()) }
        para = null; item = null
    }
    val bullet = Regex("""^(\s*)([-*]|\d+\.)\s+(.*)$""")
    val img = Regex("""<img\s[^>]*?src="([^"]+)"[^>]*>""")
    val alt = Regex("""alt="([^"]*)"""")
    for (raw in md.lines()) {
        val line = raw.trimEnd()
        val t = line.trim()
        if (t == "<!-- web-only -->") { flush(); webOnly = true; continue }
        if (t == "<!-- /web-only -->") { webOnly = false; continue }
        if (webOnly) continue
        if (t.startsWith("<!--") && t.endsWith("-->")) continue
        if (t.isEmpty()) { flush(); continue }
        if (t.startsWith("#")) {
            flush()
            val level = t.takeWhile { it == '#' }.length
            out += GuideBlock.Heading(level, t.drop(level).trim())
            continue
        }
        if (t.startsWith("<p><img") || t.startsWith("<img")) {
            flush()
            out += GuideBlock.Pictures(img.findAll(t).map {
                Picture(it.groupValues[1], alt.find(it.value)?.groupValues?.get(1).orEmpty())
            }.toList())
            continue
        }
        val b = bullet.matchEntire(line)
        if (b != null) {
            flush()
            val (indent, mark, text) = b.destructured
            item = Triple(indent.length / 2, mark.takeIf { it[0].isDigit() }, StringBuilder(text))
            continue
        }
        // A continuation line: joins the item or paragraph above it.
        item?.third?.append(' ')?.append(t) ?: run { para = (para ?: StringBuilder()).also { if (it.isNotEmpty()) it.append(' '); it.append(t) } }
    }
    flush()
    return out
}

/** A run of inline text, its style, and for a link that leaves the app, its address. */
internal data class Run(
    val text: String, val bold: Boolean = false, val italic: Boolean = false,
    val code: Boolean = false, val url: String? = null,
)

private val inlineToken = Regex("""\*\*(.+?)\*\*(?!\*)|`([^`]+)`|\[([^\]]+)]\(([^)\s]+)\)|\*([^*\s][^*]*?)\*""")

/** Splits **bold** (which may hold *italic*), *italic*, `code` and [text](url) apart. Links to repository
 *  files (relative ones) lose their link. */
internal fun parseInline(s: String, bold: Boolean = false): List<Run> {
    val out = mutableListOf<Run>()
    var at = 0
    for (m in inlineToken.findAll(s)) {
        if (m.range.first > at) out += Run(s.substring(at, m.range.first), bold = bold)
        val g = m.groupValues
        when {
            g[1].isNotEmpty() -> out += parseInline(g[1], bold = true)
            g[2].isNotEmpty() -> out += Run(g[2], bold = bold, code = true)
            g[3].isNotEmpty() -> out += Run(g[3], bold = bold,
                url = g[4].takeIf { it.startsWith("https://") || it.startsWith("http://") })
            else -> out += Run(g[5], bold = bold, italic = true)
        }
        at = m.range.last + 1
    }
    if (at < s.length) out += Run(s.substring(at), bold = bold)
    return out
}

private fun styled(s: String): AnnotatedString = buildAnnotatedString {
    for (r in parseInline(s)) {
        val style = SpanStyle(
            fontWeight = if (r.bold) FontWeight.SemiBold else null,
            fontStyle = if (r.italic) FontStyle.Italic else null,
            fontFamily = if (r.code) Mono else null,
            fontSize = if (r.code) 13.sp else androidx.compose.ui.unit.TextUnit.Unspecified,
            background = if (r.code) Surface else androidx.compose.ui.graphics.Color.Unspecified,
        )
        if (r.url != null) withLink(LinkAnnotation.Url(r.url, TextLinkStyles(style.copy(color = Brass)))) { append(r.text) }
        else withStyle(style) { append(r.text) }
    }
}

@Composable
internal fun GuideScreen(onClose: () -> Unit) {
    BackHandler { onClose() }
    val ctx = LocalContext.current
    val blocks = remember {
        runCatching { ctx.assets.open("$GUIDE_DIR/user-guide.md").bufferedReader().use { it.readText() } }
            .map(::parseGuide).getOrDefault(emptyList())
    }
    val text = Body.copy(lineHeight = 22.sp)
    Column(Modifier.fillMaxSize().padding(top = 16.dp)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 24.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose, modifier = Modifier.semantics { contentDescription = "Back" }) {
                Chevron(color = Ink, back = true)
            }
        }
        LazyColumn(
            Modifier.fillMaxSize().padding(horizontal = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(top = 12.dp, bottom = 32.dp),
        ) {
            itemsIndexed(blocks) { _, b ->
                when (b) {
                    is GuideBlock.Heading -> Text(
                        styled(b.text),
                        style = when (b.level) {
                            1 -> Body.copy(fontSize = 22.sp, fontWeight = FontWeight.SemiBold)
                            2 -> Body.copy(fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
                            else -> Body.copy(fontWeight = FontWeight.SemiBold, color = Brass)
                        },
                        modifier = Modifier.padding(top = if (b.level <= 2) 16.dp else 8.dp),
                    )
                    is GuideBlock.Para -> Text(styled(b.text), style = text)
                    is GuideBlock.Item -> Row(Modifier.padding(start = (b.depth * 18).dp)) {
                        Text(b.marker ?: "•", style = text.copy(color = Muted), modifier = Modifier.width(20.dp))
                        Text(styled(b.text), style = text)
                    }
                    is GuideBlock.Pictures -> Row(
                        Modifier.fillMaxWidth().padding(vertical = 4.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        // Room for three across, so one or two pictures stay phone-sized.
                        repeat(3) { i ->
                            Box(Modifier.weight(1f)) { b.pictures.getOrNull(i)?.let { GuidePicture(it) } }
                        }
                    }
                }
            }
        }
    }
}

/** A guide picture, decoded at the size it is shown rather than at full size. */
@Composable
private fun GuidePicture(pic: Picture) {
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val bitmap = rememberGuideBitmap(pic.src, with(LocalDensity.current) { maxWidth.roundToPx() })
        // Until it is decoded, a blank of the guide's usual phone-screenshot shape holds its place.
        val ratio = bitmap?.let { it.width.toFloat() / it.height } ?: SCREENSHOT_RATIO
        val frame = Modifier.fillMaxWidth().aspectRatio(ratio).clip(Shape).border(1.dp, Line, Shape)
        bitmap?.let { Image(it, contentDescription = pic.alt, contentScale = ContentScale.Fit, modifier = frame) }
            ?: Box(frame.background(Surface))
    }
}

/** The app screenshots' shape (540 x 1212). */
internal const val SCREENSHOT_RATIO = 540f / 1212f

/** A picture from the APK's guide/ assets ([src] as the guide names it), decoded [widthPx] wide at most. */
@Composable
internal fun rememberGuideBitmap(src: String, widthPx: Int): ImageBitmap? {
    val ctx = LocalContext.current
    val bitmap by produceState<ImageBitmap?>(null, src, widthPx) {
        value = withContext(Dispatchers.IO) {
            runCatching {
                val source = ImageDecoder.createSource(ctx.assets, "$GUIDE_DIR/$src")
                ImageDecoder.decodeBitmap(source) { decoder, info, _ ->
                    val w = minOf(widthPx, info.size.width).coerceAtLeast(1)
                    decoder.setTargetSize(w, (info.size.height.toLong() * w / info.size.width).toInt().coerceAtLeast(1))
                }.asImageBitmap()
            }.getOrNull()
        }
    }
    return bitmap
}
