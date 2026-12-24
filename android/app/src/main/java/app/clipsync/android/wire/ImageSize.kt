package app.clipsync.android.wire

/**
 * Pixel size read from an image's header, with no decoding and no Android classes (so the JVM
 * unit tests can use it). PNG, JPEG, GIF and WebP; anything else, or a header it can't read,
 * gives null. Used by [SyncState.isKeyboardRepost] to tell a re-post of the image clipsync just
 * wrote (same picture, maybe another format) from a different image (review S4, 2026-12-18).
 */
data class ImageSize(val width: Int, val height: Int) {
    /** Same picture size, either way round (one side may have applied the EXIF rotation). */
    fun sameAs(other: ImageSize) =
        (width == other.width && height == other.height) || (width == other.height && height == other.width)

    companion object {
        fun of(bytes: ByteArray): ImageSize? = runCatching { read(bytes) }.getOrNull()?.takeIf {
            it.width > 0 && it.height > 0
        }

        private fun u8(b: ByteArray, i: Int) = b[i].toInt() and 0xFF
        private fun be16(b: ByteArray, i: Int) = (u8(b, i) shl 8) or u8(b, i + 1)
        private fun le16(b: ByteArray, i: Int) = u8(b, i) or (u8(b, i + 1) shl 8)
        private fun le24(b: ByteArray, i: Int) = le16(b, i) or (u8(b, i + 2) shl 16)
        private fun be32(b: ByteArray, i: Int) = (be16(b, i) shl 16) or be16(b, i + 2)

        private fun read(b: ByteArray): ImageSize? = when {
            b.size >= 24 && u8(b, 0) == 0x89 && b[1] == 'P'.code.toByte() && b[12] == 'I'.code.toByte() ->
                ImageSize(be32(b, 16), be32(b, 20))
            b.size >= 10 && b[0] == 'G'.code.toByte() && b[1] == 'I'.code.toByte() && b[2] == 'F'.code.toByte() ->
                ImageSize(le16(b, 6), le16(b, 8))
            b.size >= 30 && String(b, 0, 4, Charsets.US_ASCII) == "RIFF" && String(b, 8, 4, Charsets.US_ASCII) == "WEBP" ->
                webp(b)
            b.size >= 4 && u8(b, 0) == 0xFF && u8(b, 1) == 0xD8 -> jpeg(b)
            else -> null
        }

        private fun webp(b: ByteArray): ImageSize? = when (String(b, 12, 4, Charsets.US_ASCII)) {
            "VP8 " -> ImageSize(le16(b, 26) and 0x3FFF, le16(b, 28) and 0x3FFF)
            "VP8L" -> {
                val bits = u8(b, 21) or (u8(b, 22) shl 8) or (u8(b, 23) shl 16) or (u8(b, 24) shl 24)
                ImageSize((bits and 0x3FFF) + 1, ((bits ushr 14) and 0x3FFF) + 1)
            }
            "VP8X" -> ImageSize(le24(b, 24) + 1, le24(b, 27) + 1)
            else -> null
        }

        /** Walk the JPEG markers to the first start-of-frame (SOF0..SOF15, not DHT/JPG/DAC). */
        private fun jpeg(b: ByteArray): ImageSize? {
            var i = 2
            while (i + 9 < b.size) {
                if (u8(b, i) != 0xFF) return null
                val marker = u8(b, i + 1)
                if (marker == 0xFF) { i++; continue }
                if (marker == 0xD8 || marker == 0x01 || marker in 0xD0..0xD7) { i += 2; continue }
                if (marker == 0xD9 || marker == 0xDA) return null
                val length = be16(b, i + 2)
                if (marker in 0xC0..0xCF && marker != 0xC4 && marker != 0xC8 && marker != 0xCC) {
                    return ImageSize(be16(b, i + 7), be16(b, i + 5))
                }
                if (length < 2) return null
                i += 2 + length
            }
            return null
        }
    }
}
