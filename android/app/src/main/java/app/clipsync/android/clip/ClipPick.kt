package app.clipsync.android.clip

/** What one ClipData item holds, copied out so the choice can be unit tested. */
data class ItemInfo(val text: CharSequence?, val html: String?, val uri: String?)

/** What to read from a clip item: a content URI or plain text. */
sealed class Candidate {
    /** A content URI to read. [hint] is an image type named by the clip description. */
    data class Stream(val uri: String, val hint: String?, val fromHtml: Boolean) : Candidate()

    data class Text(val text: String) : Candidate()
}

/**
 * Which parts of a clip to try, in order. Images win over text, like the laptop's
 * choose_mime: a copied image often comes with a caption or an HTML wrapper.
 *
 * Shapes seen or expected:
 *  * Chrome "Copy image", Gallery, screenshots: one item with a content:// URI.
 *  * Samsung Notes (2026-12-05 log): description text/html, image inside the HTML.
 *  * Plain text copies: one item with text.
 */
object ClipPick {
    private val IMG_SRC = Regex("""<img\b[^>]*?\bsrc\s*=\s*(["'])(content://[^"']+)\1""", RegexOption.IGNORE_CASE)

    /** What to try, in order, for a clip with these types and items. */
    fun candidates(types: List<String>, items: List<ItemInfo>): List<Candidate> {
        val hint = types.map { it.lowercase() }.firstOrNull { BlobTypes.isImage(it) && it != "image/*" }
        val out = mutableListOf<Candidate>()
        val seen = HashSet<String>()
        for (item in items) {
            val uri = item.uri ?: continue
            if (uri.startsWith("content://") && seen.add(uri)) out += Candidate.Stream(uri, hint, fromHtml = false)
        }
        for (item in items) {
            for (src in htmlImageSources(item.html ?: continue)) {
                if (seen.add(src)) out += Candidate.Stream(src, hint, fromHtml = true)
            }
        }
        items.firstOrNull { !it.text.isNullOrEmpty() }?.let { out += Candidate.Text(it.text.toString()) }
        return out
    }

    /** The `src` URLs of the images in an HTML fragment. */
    fun htmlImageSources(html: String): List<String> =
        IMG_SRC.findAll(html).map { it.groupValues[2].replace("&amp;", "&") }.toList()

    /** content://authority only: the path can name the file, which counts as content. */
    fun authorityOf(uri: String): String {
        val rest = uri.substringAfter("://", "")
        val scheme = uri.substringBefore("://", "?")
        return "$scheme://" + rest.substringBefore('/').substringAfter('@')
    }

    /** One log line about a clip's shape. Never content: types, counts, sizes, authorities. */
    fun describe(types: List<String>, items: List<ItemInfo>): String = buildString {
        append("items=${items.size} types=").append(types.joinToString(",", "[", "]"))
        items.forEachIndexed { i, item ->
            append(" #$i{")
            append("uri=").append(item.uri?.let(::authorityOf) ?: "none")
            append(" text=").append(item.text?.let { "${it.length}ch" } ?: "no")
            append(" html=")
            val html = item.html
            if (html == null) append("no") else append("${html.length}ch img=${htmlImageSources(html).size}")
            append("}")
        }
    }

    /** An exception for the log: class and message, with any URI cut to its authority. */
    fun describeError(e: Throwable): String {
        val message = (e.message ?: "").replace(Regex("""\b(content|file)://[^\s,;)\]}"']+""")) {
            authorityOf(it.value) + "/…"
        }.take(240)
        return if (message.isEmpty()) e.javaClass.simpleName else "${e.javaClass.simpleName}: $message"
    }
}
