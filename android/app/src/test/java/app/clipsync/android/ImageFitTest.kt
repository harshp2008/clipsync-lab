package app.clipsync.android

import app.clipsync.android.clip.EncodeAttempt
import app.clipsync.android.clip.ImageFit
import app.clipsync.android.clip.ImageFormat
import app.clipsync.android.wire.Limits
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ImageFitTest {
    private val limit = Limits.MAX_IMAGE_BYTES

    @Test
    fun pngAndJpegThatFitAreLeftAlone() {
        assertFalse(ImageFit.needsReencode("image/png", limit, limit))
        assertFalse(ImageFit.needsReencode("image/jpeg", 1, limit))
        assertTrue(ImageFit.needsReencode("image/png", limit + 1, limit))
        // Native format since 2026-12-18: every wire type that fits goes as it is.
        assertFalse(ImageFit.needsReencode("image/webp", 10, limit))
        assertFalse(ImageFit.needsReencode("image/gif", 10, limit))
        assertFalse(ImageFit.needsReencode("image/heic", 10, limit))
        assertFalse(ImageFit.needsReencode("image/avif", 10, limit))
        assertTrue(ImageFit.needsReencode("image/bmp", 10, limit))
        assertTrue(ImageFit.needsReencode("image/heic", limit + 1, limit))
        assertTrue(ImageFit.needsReencode("image/png", 0, limit))
    }

    @Test
    fun screenshotsTryPngFirstPhotosNever() {
        val png = ImageFit.attempts("image/webp", 1080, 2340)
        assertEquals(EncodeAttempt(ImageFormat.PNG, 100, 1080, 2340), png.first())
        assertEquals(listOf(90, 80, 70), png.drop(1).take(3).map { it.quality })
        val photo = ImageFit.attempts("image/heic", 4000, 3000)
        assertTrue(photo.none { it.format == ImageFormat.PNG })
        assertEquals(EncodeAttempt(ImageFormat.JPEG, 90, 4000, 3000), photo.first())
    }

    @Test
    fun scaledStepsShrinkAndStopAtTheMinimumSide() {
        val list = ImageFit.attempts("image/png", 4000, 100)
        val scaled = list.filter { it.width < 4000 }
        assertEquals(EncodeAttempt(ImageFormat.JPEG, 80, 3000, 75), scaled.first())
        assertTrue(scaled.all { minOf(it.width, it.height) >= ImageFit.MIN_SIDE })
        assertTrue(scaled.zipWithNext().all { (a, b) -> b.width < a.width })
        // A tiny image gets no scaled steps at all.
        assertTrue(ImageFit.attempts("image/gif", 70, 70).all { it.width == 70 })
    }

    @Test
    fun fitReturnsTheFirstAttemptThatIsSmallEnough() {
        // Fake encoder: output size is proportional to pixels, PNG twice JPEG.
        val encode = { a: EncodeAttempt ->
            val perPixel = if (a.format == ImageFormat.PNG) 2.0 else a.quality / 100.0
            ByteArray((a.width.toLong() * a.height * perPixel).toInt())
        }
        val small = ImageFit.fit("image/webp", 1000, 1000, limit, encode)!!
        assertEquals("image/png", small.mime)
        assertEquals(2_000_000, small.bytes.size)

        val big = ImageFit.fit("image/webp", 3600, 3600, limit, encode)!!
        assertEquals("image/jpeg", big.mime)
        assertEquals(EncodeAttempt(ImageFormat.JPEG, 80, 2700, 2700), big.attempt)
        assertTrue(big.bytes.size <= limit)

        val huge = ImageFit.fit("image/jpeg", 12000, 9000, limit, encode)
        assertNotNull(huge)
        assertTrue(huge!!.bytes.size <= limit && huge.attempt.width < 12000)
    }

    @Test
    fun fitGivesUpWhenNothingFitsOrTheEncoderFails() {
        assertNull(ImageFit.fit("image/png", 500, 500, limit) { ByteArray(limit + 1) })
        assertNull(ImageFit.fit("image/png", 500, 500, limit) { null })
        assertNull(ImageFit.fit("image/png", 500, 500, limit) { ByteArray(0) })
    }
}
