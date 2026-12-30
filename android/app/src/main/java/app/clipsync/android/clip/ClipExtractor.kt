package app.clipsync.android.clip

import android.content.ClipData
import android.net.Uri
import app.clipsync.android.wire.Limits
import java.io.InputStream

/** How a process reads content URIs. The helper and the app do it differently. */
interface StreamOpener {
    /** The provider's type for [uri], or null. May throw; the caller logs it. */
    fun type(uri: Uri): String?

    /** Open a content URI for reading. */
    fun open(uri: Uri): InputStream
}

/**
 * Turns a ClipData into one [ClipBlob]: an image (raw, not yet converted) or text.
 * Every way out logs a content-free reason, so a clip is never dropped silently (the
 * 2026-12-05 Samsung Notes image copies left no line at all).
 */
class ClipExtractor(
    private val opener: StreamOpener,
    /**
     * Our own provider's authority (app.clipsync.android.clips). A clip read from it with our
     * label ([BlobTypes.OWN_CLIP_LABEL]) was written by clipsync from the group and comes back
     * named [BlobTypes.OWN_CLIP_NAME], so it is never sent back (2026-12-18 echo test). The
     * debug activity serves test images from the same provider under another label, so those
     * are still sent. Null: no marking.
     */
    private val ownAuthority: String? = null,
    private val log: (String) -> Unit,
) {
    /** One blob from the clip (an image, not yet converted, or text), or null; every way out logs why. */
    fun extract(clip: ClipData): ClipBlob? {
        val description = clip.description
        val types = (0 until description.mimeTypeCount).map { description.getMimeType(it) }
        val items = (0 until clip.itemCount).map {
            val item = clip.getItemAt(it)
            ItemInfo(item.text, item.htmlText, item.uri?.toString())
        }
        log("clip seen: " + ClipPick.describe(types, items))
        val ourLabel = description.label?.toString() == BlobTypes.OWN_CLIP_LABEL
        for (candidate in ClipPick.candidates(types, items)) {
            when (candidate) {
                is Candidate.Stream -> readImage(candidate, ourLabel)?.let { return it }
                is Candidate.Text -> {
                    val bytes = candidate.text.toByteArray(Charsets.UTF_8)
                    if (bytes.size > Limits.MAX_TEXT_BYTES) {
                        log("nothing to forward: text is ${bytes.size} bytes, over the limit")
                        return null
                    }
                    return ClipBlob("text/plain", bytes)
                }
            }
        }
        log("nothing to forward: no readable image and no text")
        return null
    }

    private fun readImage(candidate: Candidate.Stream, ourLabel: Boolean): ClipBlob? {
        val uri = Uri.parse(candidate.uri)
        val where = ClipPick.authorityOf(candidate.uri) + if (candidate.fromHtml) " (from html)" else ""
        val providerType = try {
            opener.type(uri)
        } catch (e: Exception) {
            log("type lookup failed: $where ${ClipPick.describeError(e)}")
            null
        }
        if (providerType != null && !BlobTypes.isImage(providerType) && candidate.hint == null) {
            log("skipped $where: type $providerType is not an image (files come later)")
            return null
        }
        val bytes = try {
            opener.open(uri).use { it.readAtMost(BlobTypes.MAX_RAW_IMAGE_READ) }
        } catch (e: Exception) {
            log("image read failed: $where ${ClipPick.describeError(e)}")
            return null
        }
        if (bytes == null) {
            log("image read failed: $where over ${BlobTypes.MAX_RAW_IMAGE_READ} bytes")
            return null
        }
        val sniffed = ImageSniffer.mimeOf(bytes)
        val mime = sniffed ?: providerType?.takeIf(BlobTypes::isImage) ?: candidate.hint
        log("image read: $where provider type ${providerType ?: "none"}, sniffed ${sniffed ?: "none"}, ${bytes.size} bytes")
        if (mime == null || bytes.isEmpty()) {
            log("skipped $where: not an image")
            return null
        }
        val authority = ClipPick.authorityOf(candidate.uri)
        val own = ourLabel && ownAuthority != null && authority == "content://$ownAuthority"
        val keyboard = BlobTypes.KEYBOARD_PROVIDERS.any { authority == "content://$it" }
        val name = when {
            own -> BlobTypes.OWN_CLIP_NAME
            keyboard -> BlobTypes.KEYBOARD_CLIP_NAME
            else -> null
        }
        return ClipBlob(mime.lowercase(), bytes, name)
    }
}
