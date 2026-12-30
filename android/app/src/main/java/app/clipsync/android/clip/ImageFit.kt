package app.clipsync.android.clip

import kotlin.math.roundToInt

/** The formats the app encodes images to. */
enum class ImageFormat(val mime: String) { PNG("image/png"), JPEG("image/jpeg") }

/** One encoding to try: format, quality and output size. */
data class EncodeAttempt(val format: ImageFormat, val quality: Int, val width: Int, val height: Int)

/** An image that fits the limit, with the encoding that made it fit. */
class FittedImage(val mime: String, val bytes: ByteArray, val attempt: EncodeAttempt)

/**
 * Decides how an image is made sendable: PNG or JPEG, at most [limit] bytes. The pixel
 * work is injected, so the policy is unit tested on the JVM.
 */
object ImageFit {
    val JPEG_QUALITIES = intArrayOf(90, 80, 70)
    const val SCALED_JPEG_QUALITY = 80
    const val SCALE_STEP = 0.75
    const val MIN_SIDE = 64
    private const val MAX_SCALE_STEPS = 16

    private val PHOTO_TYPES = setOf("image/jpeg", "image/heic", "image/heif", "image/avif")

    /** PNG and JPEG within the limit go as they are: same bytes, same hash, no loop. */
    fun needsReencode(mime: String, size: Int, limit: Int): Boolean =
        !(mime in BlobTypes.SENDABLE_IMAGES && size in 1..limit)

    /**
     * In order: PNG at full size (not for photos: it would only grow), JPEG at full size
     * with falling quality, then JPEG at 3/4 of the previous size until a side would drop
     * below [MIN_SIDE].
     */
    fun attempts(sourceMime: String, width: Int, height: Int): List<EncodeAttempt> {
        require(width > 0 && height > 0) { "bad image size" }
        val list = mutableListOf<EncodeAttempt>()
        if (sourceMime !in PHOTO_TYPES) list += EncodeAttempt(ImageFormat.PNG, 100, width, height)
        for (q in JPEG_QUALITIES) list += EncodeAttempt(ImageFormat.JPEG, q, width, height)
        var scale = 1.0
        repeat(MAX_SCALE_STEPS) {
            scale *= SCALE_STEP
            val w = (width * scale).roundToInt()
            val h = (height * scale).roundToInt()
            if (minOf(w, h) < MIN_SIDE) return list
            list += EncodeAttempt(ImageFormat.JPEG, SCALED_JPEG_QUALITY, w, h)
        }
        return list
    }

    /** The first attempt whose output fits, or null. */
    fun fit(
        sourceMime: String,
        width: Int,
        height: Int,
        limit: Int,
        encode: (EncodeAttempt) -> ByteArray?,
    ): FittedImage? {
        for (attempt in attempts(sourceMime, width, height)) {
            val out = encode(attempt) ?: continue
            if (out.size in 1..limit) return FittedImage(attempt.format.mime, out, attempt)
        }
        return null
    }
}
