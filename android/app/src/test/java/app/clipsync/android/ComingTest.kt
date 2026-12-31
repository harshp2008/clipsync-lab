package app.clipsync.android

import app.clipsync.android.net.HubClient
import app.clipsync.android.net.HubConfig
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Coming
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.StateFrame
import app.clipsync.android.wire.StateVersion
import app.clipsync.android.wire.SyncState
import com.google.gson.JsonParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.DataInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.util.Base64
import java.util.concurrent.TimeUnit

/** The early signal (clipsync-lab docs/design/incoming-status-feed.md, PR #4 question Q3). */
class ComingTest {
    @Test
    fun theAnnounceCarriesOnlyTheHeaderFields() {
        val frame = StateFrame("clipboard", StateVersion(1766640000100, 2, "tablet-1"), ByteArray(5000), "image/png").encode()
        val root = JsonParser.parseString(Coming.announce(frame)!!).asJsonObject
        assertEquals("state_coming", root.get("type").asString)
        assertEquals(1, root.get("v").asInt)
        assertEquals("clipboard", root.get("key").asString)
        assertEquals("sending", root.get("phase").asString)
        assertEquals("image/png", root.get("mime").asString)
        assertEquals(frame.size, root.get("wire_bytes").asInt)
        val ver = root.getAsJsonArray("ver")
        assertEquals(listOf("1766640000100", "2", "tablet-1"), ver.map { it.asString })
        assertEquals(setOf("type", "v", "key", "ver", "wire_bytes", "mime", "phase"), root.keySet())
        assertNull("not a state frame", Coming.announce(ByteArray(10)))
    }

    @Test
    fun theMimeTravelsInTheClearHeaderAndAFrameWithoutOneStillDecodes() {
        val v = StateVersion(1, 0, "phone")
        assertEquals("image/jpeg", StateFrame.decode(StateFrame("clipboard", v, ByteArray(3), "image/jpeg").encode()).mime)
        assertNull(StateFrame.decode(StateFrame("clipboard", v, ByteArray(3)).encode()).mime)
    }

    @Test
    fun readyIsRecognised() {
        assertTrue(Coming.isReady("""{"type":"coming_ready","v":1}"""))
        assertTrue(Coming.isReady("""{"type":"coming_ready","v":2}"""))
        assertFalse(Coming.isReady("""{"type":"ack_ready","v":1}"""))
        assertFalse(Coming.isReady("""{"type":"coming_ready"}"""))
        assertFalse(Coming.isReady("not json"))
    }

    @Test
    fun aClientAnnouncesItsUploadsOnlyAfterComingReady() {
        ServerSocket(0, 10, InetAddress.getLoopbackAddress()).use { server ->
            val key = Base64.getUrlEncoder().encodeToString(ByteArray(32))
            val client = HubClient(
                HubConfig(listOf("ws://127.0.0.1:${server.localPort}/"), "t", key, "tablet", "Tablet", "g"),
                SyncState("tablet", Fernet(key)),
                onRemoteClip = {},
            )
            try {
                server.soTimeout = 15_000
                client.start()
                server.accept().use { hub ->
                    hub.soTimeout = 15_000
                    upgrade(hub)
                    val input = DataInputStream(hub.getInputStream())
                    val opening = List(3) { readFrame(input) }.map { it.second }
                    assertTrue(opening[0].contains("\"hello\""))
                    assertTrue("subscribes", opening.any { it == Coming.SUB })
                    waitConnected(client)

                    // Before coming_ready: the frame goes alone.
                    assertTrue(client.publish(ClipPayload.text("first")))
                    val alone = readFrame(input)
                    assertEquals("binary first", 2, alone.first)

                    sendText(hub, """{"type":"coming_ready","v":1}""")
                    Thread.sleep(300)
                    assertTrue(client.publish(ClipPayload.text("second")))
                    val (op1, text) = readFrame(input)
                    val (op2, _) = readFrame(input)
                    assertEquals(1, op1)
                    assertEquals(2, op2)
                    val announce = JsonParser.parseString(text).asJsonObject
                    assertEquals("state_coming", announce.get("type").asString)
                    assertEquals("text/plain", announce.get("mime").asString)
                    assertEquals("tablet", announce.getAsJsonArray("ver")[2].asString)
                }
            } finally {
                client.close()
            }
        }
    }

    private fun waitConnected(client: HubClient) {
        val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(10)
        while (!client.connected) {
            assertTrue("never connected", System.nanoTime() < end)
            Thread.sleep(20)
        }
    }

    private fun upgrade(socket: Socket) {
        val head = StringBuilder()
        while (!head.endsWith("\r\n\r\n")) head.append(socket.getInputStream().read().toChar())
        val wsKey = head.lines().first { it.startsWith("Sec-WebSocket-Key:", true) }.substringAfter(':').trim()
        val digest = MessageDigest.getInstance("SHA-1").digest((wsKey + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray())
        socket.getOutputStream().write(
            (
                "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
                    "Sec-WebSocket-Accept: ${Base64.getEncoder().encodeToString(digest)}\r\n\r\n"
                ).toByteArray(),
        )
    }

    /** One client frame (masked): its opcode and, for text, the text. Pings are skipped. */
    private fun readFrame(input: DataInputStream): Pair<Int, String> {
        while (true) {
            val b0 = input.readUnsignedByte()
            val b1 = input.readUnsignedByte()
            var length = (b1 and 0x7f).toLong()
            if (length == 126L) length = input.readUnsignedShort().toLong()
            if (length == 127L) length = input.readLong()
            val mask = ByteArray(4).also { input.readFully(it) }
            val payload = ByteArray(length.toInt()).also { input.readFully(it) }
            for (i in payload.indices) payload[i] = (payload[i].toInt() xor mask[i % 4].toInt()).toByte()
            val opcode = b0 and 0x0f
            if (opcode == 9 || opcode == 10) continue
            return opcode to if (opcode == 1) String(payload, Charsets.UTF_8) else ""
        }
    }

    private fun sendText(socket: Socket, text: String) {
        val bytes = text.toByteArray()
        require(bytes.size < 126)
        socket.getOutputStream().write(byteArrayOf(0x81.toByte(), bytes.size.toByte()) + bytes)
        socket.getOutputStream().flush()
    }
}
