package app.clipsync.android

import app.clipsync.android.clip.BlobKind
import app.clipsync.android.clip.BlobTypes
import app.clipsync.android.clip.ClipBlob
import app.clipsync.android.clip.ImageSniffer
import app.clipsync.android.clip.readAtMost
import app.clipsync.android.wire.Limits
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream

class BlobTest {
    private fun bytes(vararg values: Int) = ByteArray(values.size) { values[it].toByte() }
    private fun ascii(text: String, pad: Int = 32) = text.toByteArray(Charsets.US_ASCII) + ByteArray(pad)

    @Test
    fun sniffsTheCommonImageTypes() {
        assertEquals("image/png", ImageSniffer.mimeOf(bytes(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0)))
        assertEquals("image/jpeg", ImageSniffer.mimeOf(bytes(0xFF, 0xD8, 0xFF, 0xE0)))
        assertEquals("image/gif", ImageSniffer.mimeOf(ascii("GIF89a")))
        assertEquals("image/webp", ImageSniffer.mimeOf(ascii("RIFF\u0000\u0000\u0000\u0000WEBPVP8 ")))
        assertEquals("image/heic", ImageSniffer.mimeOf(ascii("\u0000\u0000\u0000\u0018ftypheic")))
        assertEquals("image/heif", ImageSniffer.mimeOf(ascii("\u0000\u0000\u0000\u0018ftypmif1")))
        assertEquals("image/avif", ImageSniffer.mimeOf(ascii("\u0000\u0000\u0000\u0018ftypavif")))
        assertEquals("image/bmp", ImageSniffer.mimeOf(ascii("BM")))
        assertNull(ImageSniffer.mimeOf(ascii("hello world")))
        assertNull(ImageSniffer.mimeOf(ByteArray(0)))
        assertNull(ImageSniffer.mimeOf(bytes(0xFF, 0xD8)))
    }

    @Test
    fun kindsAndExtensions() {
        assertEquals(BlobKind.IMAGE, BlobTypes.kindOf("image/png"))
        assertEquals(BlobKind.TEXT, BlobTypes.kindOf("text/plain"))
        // Since 2026-12-18 images go in their own format (HEIC and AVIF too); the receiver offers a PNG copy.
        assertEquals(BlobKind.IMAGE, BlobTypes.kindOf("image/heic"))
        assertEquals(BlobKind.IMAGE, BlobTypes.kindOf("image/avif"))
        assertNull(BlobTypes.kindOf("image/bmp")) // not a wire type: converted before sending
        assertNull(BlobTypes.kindOf("application/pdf")) // files: later
        assertNull(BlobTypes.kindOf("text/x-vcard")) // contacts: later
        assertTrue(BlobTypes.isImage("Image/HEIC"))
        assertFalse(BlobTypes.isImage("text/uri-list"))
        assertFalse(BlobTypes.isImage(null))
        for (mime in listOf("image/png", "image/jpeg", "image/webp", "image/gif")) {
            assertEquals(mime, BlobTypes.mimeForExtension(BlobTypes.extensionFor(mime)!!))
        }
        assertNull(BlobTypes.mimeForExtension("exe"))
    }

    @Test
    fun payloadsRespectTheImageLimit() {
        val atLimit = ClipBlob("image/png", ByteArray(Limits.MAX_IMAGE_BYTES) { 1 })
        assertNotNull(BlobTypes.toPayload(atLimit))
        assertNull(BlobTypes.toPayload(ClipBlob("image/png", ByteArray(Limits.MAX_IMAGE_BYTES + 1))))
        assertNull(BlobTypes.toPayload(ClipBlob("image/png", ByteArray(0))))
        assertNotNull(BlobTypes.toPayload(ClipBlob("image/heic", ByteArray(10))))
        assertNull(BlobTypes.toPayload(ClipBlob("image/bmp", ByteArray(10))))
        assertNull(BlobTypes.toPayload(ClipBlob("application/pdf", ByteArray(10), "a.pdf")))
        val text = BlobTypes.toPayload(ClipBlob("text/plain", "hi".toByteArray()))!!
        assertEquals("text", text.kind)
        assertEquals("hi", text.text)
        val image = BlobTypes.toPayload(ClipBlob("image/jpeg", byteArrayOf(1, 2, 3)))!!
        assertEquals("image" to "image/jpeg", image.kind to image.mime)
        assertArrayEquals(byteArrayOf(1, 2, 3), BlobTypes.fromPayload(image).bytes)
    }

    @Test
    fun readAtMostStopsAtTheLimit() {
        val data = ByteArray(200_000) { it.toByte() }
        assertArrayEquals(data, ByteArrayInputStream(data).readAtMost(200_000))
        assertNull(ByteArrayInputStream(data).readAtMost(199_999))
        assertArrayEquals(ByteArray(0), ByteArrayInputStream(ByteArray(0)).readAtMost(10))
    }
}
