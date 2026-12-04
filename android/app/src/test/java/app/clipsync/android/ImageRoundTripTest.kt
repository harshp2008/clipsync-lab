package app.clipsync.android

import app.clipsync.android.clip.BlobTypes
import app.clipsync.android.clip.ClipBlob
import app.clipsync.android.clip.ImageSniffer
import app.clipsync.android.wire.ClipMessage
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.Limits
import app.clipsync.android.wire.StateFrame
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.util.Base64
import java.util.zip.CRC32
import java.util.zip.Deflater

/**
 * Real PNG bytes (encoded here: android.jar hides javax.imageio from unit tests) and
 * JPEG-shaped bytes through encrypt, frame, decrypt. The protocol never decodes pixels.
 */
class ImageRoundTripTest {
    private val key = Base64.getUrlEncoder().encodeToString(ByteArray(32) { (it * 7).toByte() })
    private var clock = 1_796_400_000_000L

    private fun image(format: String, width: Int, height: Int): ByteArray =
        if (format == "png") png(width, height) else jpegShaped(width * height)

    private fun png(width: Int, height: Int): ByteArray {
        val raw = ByteArrayOutputStream()
        for (y in 0 until height) {
            raw.write(0)
            for (x in 0 until width) {
                raw.write(x * 3); raw.write(y * 5); raw.write(x + y)
            }
        }
        val deflater = Deflater().apply { setInput(raw.toByteArray()); finish() }
        val idat = ByteArrayOutputStream()
        val buffer = ByteArray(8192)
        while (!deflater.finished()) idat.write(buffer, 0, deflater.deflate(buffer))
        val out = ByteArrayOutputStream()
        out.write(byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A))
        fun chunk(type: String, data: ByteArray) {
            out.write(ByteBuffer.allocate(4).putInt(data.size).array())
            val typed = type.toByteArray(Charsets.US_ASCII) + data
            out.write(typed)
            out.write(ByteBuffer.allocate(4).putInt(CRC32().apply { update(typed) }.value.toInt()).array())
        }
        chunk("IHDR", ByteBuffer.allocate(13).putInt(width).putInt(height).put(8).put(2).put(0).put(0).put(0).array())
        chunk("IDAT", idat.toByteArray())
        chunk("IEND", ByteArray(0))
        return out.toByteArray()
    }

    /** SOI + APP0 "JFIF" + filler + EOI: enough for the sniffer and the wire. */
    private fun jpegShaped(size: Int): ByteArray {
        val head = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0xE0.toByte(), 0, 16) + "JFIF".toByteArray()
        return head + ByteArray(size) { (it * 11).toByte() } + byteArrayOf(0xFF.toByte(), 0xD9.toByte())
    }

    private fun phone() = SyncState("phone", Fernet(key)) { clock }
    private fun laptop() = SyncState("laptop", Fernet(key)) { clock }

    @Test
    fun pngAndJpegCrossUnchanged() {
        for ((format, mime) in listOf("png" to "image/png", "jpg" to "image/jpeg")) {
            val bytes = image(format, 320, 200)
            assertEquals(mime, ImageSniffer.mimeOf(bytes))
            if (mime == "image/png") assertEquals(320 to 200, ImageSniffer.pngSize(bytes))
            val payload = BlobTypes.toPayload(ClipBlob(mime, bytes))!!
            clock += 1000
            val frame = phone().onLocalCopy(payload)!!
            val got = laptop().onFrame(frame)!!
            assertEquals("image", got.kind)
            assertEquals(mime, got.mime)
            assertArrayEquals(bytes, got.body)
            assertEquals(payload.contentHash(), got.contentHash())
        }
    }

    @Test
    fun theWireCarriesBase64InsideFernetNotRawBytes() {
        val bytes = image("png", 64, 64)
        val frame = phone().onLocalCopy(ClipPayload.image(bytes, "image/png"))!!
        val token = StateFrame.decode(frame).body
        val plain = Fernet(key).decrypt(token)
        assertTrue(String(plain, Charsets.UTF_8).contains(Base64.getEncoder().encodeToString(bytes)))
        // Without the key nothing decrypts.
        val other = Fernet(Base64.getUrlEncoder().encodeToString(ByteArray(32) { 9 }))
        assertNull(SyncState("laptop", other) { clock }.onFrame(frame))
        assertEquals("phone", ClipMessage.decode(plain).origin)
    }

    @Test
    fun theImageLimitIsTheMeshLimit() {
        // 6,000,000 raw bytes still fit one 8 MiB state value after base64 and JSON.
        val atLimit = ByteArray(Limits.MAX_IMAGE_BYTES) { (it * 13).toByte() }
        val frame = phone().onLocalCopy(ClipPayload.image(atLimit, "image/png"))
        assertNotNull(frame)
        val plain = Fernet(key).decrypt(StateFrame.decode(frame!!).body)
        assertTrue(plain.size <= Limits.MAX_STATE_PAYLOAD_BYTES)
        assertArrayEquals(atLimit, laptop().onFrame(frame)!!.body)
        // One byte more is not sent; the converter must shrink it first.
        assertNull(phone().onLocalCopy(ClipPayload.image(ByteArray(Limits.MAX_IMAGE_BYTES + 1), "image/png")))
        assertNull(BlobTypes.toPayload(ClipBlob("image/png", ByteArray(Limits.MAX_IMAGE_BYTES + 1))))
    }

    @Test
    fun aReceivedImageWrittenToTheClipboardDoesNotGoBack() {
        val bytes = image("png", 100, 100)
        clock += 1000
        val frame = laptop().onLocalCopy(ClipPayload.image(bytes, "image/png"))!!
        val state = phone()
        val received = state.onFrame(frame)!!
        // The helper reads the same bytes back from our provider: echo, not sent.
        assertNull(state.onLocalCopy(ClipPayload.image(received.body, "image/png")))
        // A different image afterwards is sent.
        clock += 1000
        assertNotNull(state.onLocalCopy(ClipPayload.image(image("png", 101, 100), "image/png")))
    }
}
