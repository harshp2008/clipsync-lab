package app.clipsync.android

import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.ImageSize
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

/** Fix run 2026-12-18, review S4: a keyboard re-post must be the same picture to be skipped. */
class RepostSizeTest {
    private val key = Base64.getUrlEncoder().encodeToString(ByteArray(32) { it.toByte() })
    private var now = 1_796_400_000_000L
    private fun device(id: String) = SyncState(id, Fernet(key)) { now }

    // Real headers, hand-built (the unit-test classpath has no java.awt or ImageIO), then filler.
    private fun bytes(vararg v: Int) = ByteArray(v.size) { v[it].toByte() }
    private fun be16(n: Int) = bytes(n shr 8 and 0xFF, n and 0xFF)
    private fun be32(n: Int) = be16(n shr 16) + be16(n and 0xFFFF)
    private fun le16(n: Int) = bytes(n and 0xFF, n shr 8 and 0xFF)
    private val filler = ByteArray(200) { 9 }

    private fun image(format: String, width: Int, height: Int): ByteArray = when (format) {
        "png" -> bytes(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A) + be32(13) + "IHDR".toByteArray() +
            be32(width) + be32(height) + bytes(8, 6, 0, 0, 0) + filler
        // SOI, an APP0 segment to walk past, then SOF0 (length, precision, height, width).
        "jpg" -> bytes(0xFF, 0xD8, 0xFF, 0xE0) + be16(16) + ByteArray(14) { 1 } +
            bytes(0xFF, 0xC0) + be16(17) + bytes(8) + be16(height) + be16(width) + bytes(3) + filler
        "gif" -> "GIF89a".toByteArray() + le16(width) + le16(height) + filler
        else -> error(format)
    }

    @Test
    fun headersGiveThePixelSize() {
        assertEquals(ImageSize(640, 480), ImageSize.of(image("png", 640, 480)))
        assertEquals(ImageSize(321, 123), ImageSize.of(image("jpg", 321, 123)))
        assertEquals(ImageSize(40, 30), ImageSize.of(image("gif", 40, 30)))
        assertNull(ImageSize.of(ByteArray(500) { 3 }))
        assertNull(ImageSize.of(image("png", 10, 10).copyOf(12)))
        assertTrue(ImageSize(640, 480).sameAs(ImageSize(480, 640))) // EXIF rotation applied
    }

    @Test
    fun theSamePictureInAnotherFormatSoonAfterIsStillARepost() {
        val laptop = device("laptop")
        val tablet = device("tablet")
        val jpeg = image("jpg", 400, 300)
        val incoming = tablet.receive(laptop.onLocalCopy(ClipPayload.image(jpeg, "image/jpeg"))!!)!!
        tablet.wrote(incoming.payload!!)
        now += 800
        assertTrue(tablet.isKeyboardRepost("image/png", image("png", 400, 300)))
    }

    @Test
    fun theShrunkCopyOfAnAnnouncedImageIsKnown() {
        // B60: the phone shrank a 16 MB photo to 7.6 MB and announced that; Samsung's sync gave
        // the tablet the 16 MB original, which the tablet shrank to the same 7.6 MB.
        val tablet = device("tablet")
        val shrunk = ClipPayload.image(image("jpg", 4000, 4000), "image/jpeg")
        val original = image("jpg", 4000, 4000) + ByteArray(1000) { 2 }
        tablet.announced(shrunk.contentHash())
        now += 1_500
        assertFalse(tablet.isKeyboardRepost("image/jpeg", original))
        assertTrue(tablet.wasAnnouncedImage("image/jpeg", shrunk.body))
        assertFalse(tablet.wasAnnouncedImage("image/jpeg", original))
    }

    @Test
    fun aDifferentPictureSoonAfterIsTheUsersCopy() {
        // An image lands from the laptop; within 5 s the user picks an older, different image
        // from Samsung Keyboard's history. It is sent, and not remembered as ours.
        val laptop = device("laptop")
        val tablet = device("tablet")
        val incoming = tablet.receive(laptop.onLocalCopy(ClipPayload.image(image("jpg", 400, 300), "image/jpeg"))!!)!!
        tablet.wrote(incoming.payload!!)
        now += 800
        val older = image("png", 1080, 2340)
        assertFalse(tablet.isKeyboardRepost("image/png", older))
        assertFalse(tablet.isSameImage("image/png", older))
        assertNotNull(tablet.onLocalCopy(ClipPayload.image(older, "image/png")))
    }
}
