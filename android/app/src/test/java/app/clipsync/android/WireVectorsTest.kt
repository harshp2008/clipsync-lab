package app.clipsync.android

import app.clipsync.android.wire.ClipMessage
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Control
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.FernetException
import app.clipsync.android.wire.StateFrame
import app.clipsync.android.wire.StateVersion
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.util.Base64

private val vectors: JsonObject by lazy {
    val stream = WireVectorsTest::class.java.classLoader!!.getResourceAsStream("clipsync_wire_v1.json")!!
    JsonParser.parseString(stream.reader(Charsets.UTF_8).readText()).asJsonObject
}

private fun JsonObject.str(name: String) = get(name).asString
private fun JsonObject.bytes(name: String): ByteArray = Base64.getDecoder().decode(str(name))
private fun cases(name: String) = vectors.getAsJsonArray(name).map { it.asJsonObject }
private fun hexBytes(text: String) = text.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

class WireVectorsTest {
    @Test
    fun fernetMatchesPythonByteForByte() {
        for (case in cases("fernet")) {
            val fernet = Fernet(case.str("key"))
            val token = fernet.encrypt(case.bytes("plaintext_b64"), case.get("timestamp").asLong, hexBytes(case.str("nonce_hex")))
            assertEquals(case.str("name"), case.str("ciphertext"), String(token, Charsets.US_ASCII))
            assertArrayEquals(case.str("name"), case.bytes("plaintext_b64"), fernet.decrypt(token))
        }
    }

    @Test
    fun tamperedTokenAndWrongKeyAreRejected() {
        val case = cases("fernet")[1]
        val token = case.str("ciphertext").toByteArray()
        val tampered = token.copyOf().also { it[30] = if (it[30] == 'A'.code.toByte()) 'B'.code.toByte() else 'A'.code.toByte() }
        assertThrows(FernetException::class.java) { Fernet(case.str("key")).decrypt(tampered) }
        val other = Base64.getUrlEncoder().encodeToString(ByteArray(32) { 7 })
        assertThrows(FernetException::class.java) { Fernet(other).decrypt(token) }
    }

    @Test
    fun decodesPythonMessagesAndReencodesTheSameContent() {
        for (case in cases("messages")) {
            val message = ClipMessage.decode(case.bytes("frame_b64"))
            assertEquals(case.str("origin"), message.origin)
            assertEquals(case.get("seq").asLong, message.seq)
            assertEquals(case.str("msg_id"), message.msgId)
            assertEquals(case.str("mime"), message.payload.mime)
            assertArrayEquals(case.bytes("body_b64"), message.payload.body)
            assertEquals(case.str("content_hash"), message.payload.contentHash())
            val again = ClipMessage.decode(message.encode())
            assertEquals(message.payload.contentHash(), again.payload.contentHash())
            assertEquals(message.createdAt, again.createdAt, 0.0)
        }
    }

    @Test
    fun stateFramesDecodeDecryptAndRoundTrip() {
        for (case in cases("state_frames")) {
            val frame = StateFrame.decode(case.bytes("frame_b64"))
            assertEquals(case.str("key"), frame.key)
            assertEquals(
                StateVersion(case.get("wall_ms").asLong, case.get("counter").asLong, case.str("author")),
                frame.version,
            )
            assertEquals("phone", ClipMessage.decode(Fernet(case.str("fernet_key")).decrypt(frame.body)).origin)
            // The header has no free choices, so the bytes must match Python exactly.
            assertArrayEquals(case.bytes("frame_b64"), frame.encode())
        }
    }

    @Test
    fun controlFramesMatch() {
        val control = vectors.getAsJsonObject("control")
        assertEquals(control.str("hello_default_group"), Control.hello("phone", "Phone", "default"))
        assertEquals(control.str("hello_named_group"), Control.hello("phone", "Phone", "family-a"))
        assertEquals(control.str("state_sync"), Control.STATE_SYNC)
        assertEquals(control.str("leaving"), Control.LEAVING)
    }

    @Test
    fun versionsSortLikePython() {
        val expected = vectors.getAsJsonArray("versions_ascending").map {
            val v = it.asJsonArray
            StateVersion(v[0].asLong, v[1].asLong, v[2].asString)
        }
        assertEquals(expected, expected.reversed().sorted())
    }

    @Test
    fun oversizedOrUnknownPayloadsAreRefused() {
        assertThrows(Exception::class.java) { ClipPayload.text("") }
        assertThrows(Exception::class.java) { ClipPayload.text("x".repeat(1_000_001)) }
        assertThrows(Exception::class.java) { ClipPayload.image(ByteArray(10), "image/tiff") }
    }
}
