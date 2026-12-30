package app.clipsync.android.clip

import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Limits
import java.io.ByteArrayOutputStream
import java.io.InputStream

/**
 * One clipboard value as the app moves it around: bytes, a MIME type and, for kinds
 * added later (files, contacts), a display name. No Android types: unit tested on the JVM.
 *
 * Only text and images are sent today. Adding a kind means a [BlobKind] entry, a wire
 * payload (docs/design/android-wire-format.md §6, "later kinds") and a receiver on the
 * laptop; the helper, the pipe and the content provider already carry any MIME and name.
 */
class ClipBlob(val mime: String, val bytes: ByteArray, val name: String? = null) {
    val kind: BlobKind? get() = BlobTypes.kindOf(mime)
}

/** The kinds of non-text clip, with their wire name and size limit. */
enum class BlobKind(val wire: String, val maxBytes: Int) {
    TEXT("text", Limits.MAX_TEXT_BYTES),
    IMAGE("image", Limits.MAX_IMAGE_BYTES),
    // FILE and CONTACT come later (roadmap P8); they will carry ClipBlob.name.
}

/** MIME types and file extensions of the clips the app accepts. */
object BlobTypes {
    private val EXTENSIONS = linkedMapOf(
        "image/png" to "png",
        "image/jpeg" to "jpg",
        "image/webp" to "webp",
        "image/gif" to "gif",
        "image/heic" to "heic",
        "image/heif" to "heif",
        "image/avif" to "avif",
        "image/bmp" to "bmp",
        "text/plain" to "txt",
    )

    /**
     * Image types sent as they are. Anything else (BMP) is converted first. 2026-12-18: every
     * wire image type, so JPEG stays JPEG and AVIF stays AVIF; the receiver offers a PNG copy
     * in the same clipboard item. Undo: setOf("image/png", "image/jpeg").
     */
    val SENDABLE_IMAGES: Set<String> get() = Limits.IMAGE_MIMES

    /** Marks a clip read from our own provider: clipsync wrote it, so it is never sent back. */
    const val OWN_CLIP_NAME = "clipsync-own"
    /** The ClipData label of every clip clipsync writes from the group (Clipboard.write). */
    const val OWN_CLIP_LABEL = "clipsync"
    /**
     * Marks a clip read from a keyboard's clipboard provider (2026-12-18): Samsung Keyboard
     * re-posts every clip there, and Samsung's clipboard sync brings other Samsung devices'
     * copies the same way. SyncState.isKeyboardRepost decides whether it is our write coming back.
     */
    const val KEYBOARD_CLIP_NAME = "clipsync-keyboard"
    val KEYBOARD_PROVIDERS = setOf("com.samsung.android.honeyboard.provider")

    /** Most bytes the helper reads from another app before conversion shrinks them. */
    const val MAX_RAW_IMAGE_READ = 48 * 1024 * 1024

    /** The blob kind for a MIME type, or null if the app does not take it. */
    fun kindOf(mime: String): BlobKind? = when (mime) {
        in Limits.TEXT_MIMES -> BlobKind.TEXT
        in Limits.IMAGE_MIMES -> BlobKind.IMAGE
        else -> null
    }

    /** True for any `image/` MIME type. */
    fun isImage(mime: String?): Boolean = mime != null && mime.trim().lowercase().startsWith("image/")

    /** The file extension for a MIME type the app takes, or null. */
    fun extensionFor(mime: String): String? = EXTENSIONS[mime]

    /** The MIME type for a file extension, or null. */
    fun mimeForExtension(extension: String): String? =
        EXTENSIONS.entries.firstOrNull { it.value == extension }?.key

    /** The wire payload for a blob, or null if it is not a sendable kind or size. */
    fun toPayload(blob: ClipBlob): ClipPayload? {
        val kind = blob.kind ?: return null
        if (blob.bytes.isEmpty() || blob.bytes.size > kind.maxBytes) return null
        return ClipPayload.of(kind.wire, blob.mime, blob.bytes)
    }

    /** The blob carried by a received payload. */
    fun fromPayload(payload: ClipPayload) = ClipBlob(payload.mime, payload.body)
}

/** Reads the whole stream, or returns null if it is longer than [limit]. */
fun InputStream.readAtMost(limit: Int): ByteArray? {
    val out = ByteArrayOutputStream()
    val buffer = ByteArray(64 * 1024)
    while (true) {
        val count = read(buffer)
        if (count < 0) return out.toByteArray()
        if (out.size() + count > limit) return null
        out.write(buffer, 0, count)
    }
}

/** Image type from the first bytes. The bytes win over what a provider claims. */
object ImageSniffer {
    /** The image type from the bytes' magic number, or null. */
    fun mimeOf(b: ByteArray): String? = when {
        b.startsWithBytes(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A) -> "image/png"
        b.startsWithBytes(0xFF, 0xD8, 0xFF) -> "image/jpeg"
        b.startsWithAscii(0, "GIF87a") || b.startsWithAscii(0, "GIF89a") -> "image/gif"
        b.startsWithAscii(0, "RIFF") && b.startsWithAscii(8, "WEBP") -> "image/webp"
        b.startsWithAscii(4, "ftyp") -> when (b.ascii(8, 4)) {
            "heic", "heix", "heim", "heis", "hevc", "hevx" -> "image/heic"
            "mif1", "msf1" -> "image/heif"
            "avif", "avis" -> "image/avif"
            else -> null
        }
        b.startsWithAscii(0, "BM") && b.size > 26 -> "image/bmp"
        else -> null
    }

    /** Width and height from a PNG header, or null. */
    fun pngSize(b: ByteArray): Pair<Int, Int>? {
        if (mimeOf(b) != "image/png" || b.size < 24 || !b.startsWithAscii(12, "IHDR")) return null
        return b.int32(16) to b.int32(20)
    }

    private fun ByteArray.startsWithBytes(vararg values: Int) =
        size >= values.size && values.indices.all { (this[it].toInt() and 0xFF) == values[it] }

    private fun ByteArray.startsWithAscii(offset: Int, text: String) =
        size >= offset + text.length && text.indices.all { this[offset + it] == text[it].code.toByte() }

    private fun ByteArray.ascii(offset: Int, length: Int) =
        if (size < offset + length) "" else String(this, offset, length, Charsets.US_ASCII)

    private fun ByteArray.int32(offset: Int) =
        ((this[offset].toInt() and 0xFF) shl 24) or ((this[offset + 1].toInt() and 0xFF) shl 16) or
            ((this[offset + 2].toInt() and 0xFF) shl 8) or (this[offset + 3].toInt() and 0xFF)
}
