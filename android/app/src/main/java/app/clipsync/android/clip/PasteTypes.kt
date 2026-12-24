package app.clipsync.android.clip

/**
 * Which image types one received clipboard item offers to paste targets (2026-12-18). Mirrors
 * the laptop's clipsync.xowner: one item, never two, so the clipboard history shows one entry.
 *
 *  * [NATIVE]: the image as it was copied, plus a PNG copy made when an app asks for it.
 *  * [PNG], [JPEG]: the image is converted when it arrives and offered only in that type.
 *
 * No Android types: unit tested on the JVM.
 */
object PasteTypes {
    const val NATIVE = "native"
    const val PNG = "png"
    const val JPEG = "jpeg"
    val MODES = listOf(NATIVE, PNG, JPEG)

    /** The setting's value, or [NATIVE] for anything unknown. */
    fun mode(value: String?): String = value?.takeIf { it in MODES } ?: NATIVE

    /** The type stored for an image of [mime] under [mode]. */
    fun storedType(mime: String, mode: String): String = when (mode(mode)) {
        PNG -> "image/png"
        JPEG -> "image/jpeg"
        else -> mime
    }

    /** The types offered for a stored image of [stored] under [mode], stored type first. */
    fun offered(stored: String, mode: String): List<String> = when (mode(mode)) {
        NATIVE -> if (stored == "image/png") listOf(stored) else listOf(stored, "image/png")
        else -> listOf(stored)
    }

    // ClipDescription.compareMimeTypes without Android: a wildcard type or subtype matches.
    // (Kept as a line comment: a slash-star inside a KDoc block opens a nested comment.)
    fun matches(concrete: String, filter: String): Boolean {
        if (filter == "*/*") return true
        val (type, sub) = concrete.lowercase().split('/', limit = 2).let { it[0] to it.getOrElse(1) { "" } }
        val (ftype, fsub) = filter.lowercase().split('/', limit = 2).let { it[0] to it.getOrElse(1) { "" } }
        return (ftype == "*" || ftype == type) && (fsub == "*" || fsub == sub)
    }
}
