package app.clipsync.android

import app.clipsync.android.clip.ImageSniffer
import app.clipsync.android.wire.ClipMessage
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.StateFrame
import app.clipsync.android.wire.StateVersion
import app.clipsync.android.wire.SyncState
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test
import java.security.MessageDigest
import java.util.Base64
import java.util.zip.Inflater

/** Python made a real PNG and sent it through the whole chain; Kotlin must agree exactly. */
class ImageVectorTest {
    private val cases: List<JsonObject> by lazy {
        val stream = javaClass.classLoader!!.getResourceAsStream("clipsync_wire_v1.json")!!
        JsonParser.parseString(stream.reader(Charsets.UTF_8).readText()).asJsonObject
            .getAsJsonArray("image_blobs").map { it.asJsonObject }
    }

    private fun JsonObject.str(name: String) = get(name).asString
    private fun JsonObject.bytes(name: String): ByteArray = Base64.getDecoder().decode(str(name))
    private fun hexBytes(text: String) = text.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    @Test
    fun pythonImageDecryptsToTheSamePng() {
        check(cases.isNotEmpty())
        for (case in cases) {
            val frame = StateFrame.decode(case.bytes("state_frame_b64"))
            assertEquals("clipboard", frame.key)
            assertEquals(StateVersion(case.get("wall_ms").asLong, case.get("counter").asLong, case.str("author")), frame.version)
            assertEquals(case.str("token"), String(frame.body, Charsets.US_ASCII))

            val fernet = Fernet(case.str("fernet_key"))
            val plaintext = fernet.decrypt(frame.body)
            assertArrayEquals(case.bytes("frame_b64"), plaintext)
            // Same key, IV and time: Kotlin's token must be byte for byte Python's.
            val again = fernet.encrypt(plaintext, case.get("timestamp").asLong, hexBytes(case.str("nonce_hex")))
            assertEquals(case.str("token"), String(again, Charsets.US_ASCII))

            val message = ClipMessage.decode(plaintext)
            val png = message.payload.body
            assertEquals("image", message.payload.kind)
            assertEquals(case.str("mime"), message.payload.mime)
            assertEquals(case.str("content_hash"), message.payload.contentHash())
            assertArrayEquals(case.bytes("body_b64"), png)
            val sha = MessageDigest.getInstance("SHA-256").digest(png).joinToString("") { "%02x".format(it) }
            assertEquals(case.str("sha256"), sha)
            assertEquals("image/png", ImageSniffer.mimeOf(png))
            assertEquals(case.get("width").asInt to case.get("height").asInt, ImageSniffer.pngSize(png))
            assertEquals(case.get("height").asInt * (1 + 3 * case.get("width").asInt), inflatedIdat(png).size)
            // Re-encoding the message keeps the content (key order etc. may differ).
            assertEquals(message.payload.contentHash(), ClipMessage.decode(message.encode()).payload.contentHash())
        }
    }

    @Test
    fun thePhoneAcceptsThePythonImageFrame() {
        for (case in cases) {
            val state = SyncState("phone", Fernet(case.str("fernet_key"))) { case.get("wall_ms").asLong }
            val payload = state.onFrame(case.bytes("state_frame_b64"))
            assertNotNull(payload)
            assertArrayEquals(case.bytes("body_b64"), payload!!.body)
            // Writing it to the clipboard fires the helper; that echo must not go back.
            assertEquals(null, state.onLocalCopy(payload))
        }
    }

    private fun inflatedIdat(png: ByteArray): ByteArray {
        var pos = 8
        val idat = java.io.ByteArrayOutputStream()
        while (pos + 8 <= png.size) {
            val length = java.nio.ByteBuffer.wrap(png, pos, 4).int
            val kind = String(png, pos + 4, 4, Charsets.US_ASCII)
            if (kind == "IDAT") idat.write(png, pos + 8, length)
            pos += 12 + length
        }
        val inflater = Inflater().apply { setInput(idat.toByteArray()) }
        val out = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(8192)
        while (!inflater.finished()) {
            val n = inflater.inflate(buffer)
            if (n == 0 && inflater.needsInput()) break
            out.write(buffer, 0, n)
        }
        return out.toByteArray()
    }
}
