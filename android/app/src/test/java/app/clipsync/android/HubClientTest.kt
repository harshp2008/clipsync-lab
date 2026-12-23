package app.clipsync.android

import app.clipsync.android.net.HubClient
import app.clipsync.android.net.HubConfig
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.util.Base64
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Just enough of a WebSocket server: it answers the upgrade and keeps the socket. */
private class FakeHub(port: Int = 0) : AutoCloseable {
    private val server = ServerSocket(port, 10, InetAddress.getLoopbackAddress())
    val port get() = server.localPort
    val accepted = LinkedBlockingQueue<Socket>()

    init {
        thread(isDaemon = true) {
            while (!server.isClosed) {
                val socket = runCatching { server.accept() }.getOrNull() ?: break
                val head = StringBuilder()
                while (!head.endsWith("\r\n\r\n")) head.append(socket.getInputStream().read().toChar())
                val key = head.lines().first { it.startsWith("Sec-WebSocket-Key:", true) }.substringAfter(':').trim()
                val digest = MessageDigest.getInstance("SHA-1")
                    .digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray())
                socket.getOutputStream().write(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
                            "Sec-WebSocket-Accept: ${Base64.getEncoder().encodeToString(digest)}\r\n\r\n"
                        ).toByteArray(),
                )
                accepted.add(socket)
            }
        }
    }

    override fun close() = server.close()
}

/** A close frame with status 1001, as a hub that stops serving sends it. */
private fun Socket.sayGoodbye() = getOutputStream().write(byteArrayOf(0x88.toByte(), 2, 0x03, 0xE9.toByte()))

class HubClientTest {
    @Test
    fun aDroppedLinkTriesThePreferredAddressFirst() {
        val preferredPort = FakeHub().use { it.port } // nothing listens there yet
        FakeHub().use { fallback ->
            val urls = listOf("ws://127.0.0.1:$preferredPort/", "ws://127.0.0.1:${fallback.port}/")
            val key = Base64.getUrlEncoder().encodeToString(ByteArray(32))
            val client = HubClient(
                HubConfig(urls, "t", key, "phone", "Phone", "g"),
                SyncState("phone", Fernet(key)),
                onRemoteClip = {},
            )
            try {
                client.start()
                val onFallback = fallback.accepted.poll(15, TimeUnit.SECONDS)
                assertNotNull("did not move to the fallback", onFallback)
                Thread.sleep(300) // let the client see the upgrade
                FakeHub(preferredPort).use { preferred ->
                    onFallback!!.sayGoodbye()
                    // The fallback still accepts: only the order of the attempts helps (B30).
                    assertNotNull("went back to the address that dropped it", preferred.accepted.poll(15, TimeUnit.SECONDS))
                }
            } finally {
                client.close()
            }
        }
    }

    private fun client(port: Int): HubClient {
        val key = Base64.getUrlEncoder().encodeToString(ByteArray(32))
        return HubClient(
            HubConfig(listOf("ws://127.0.0.1:$port/"), "t", key, "phone", "Phone", "g"),
            SyncState("phone", Fernet(key)),
            onRemoteClip = {},
        )
    }

    /** B53: the old connection still looks alive, so only a new one brings a held clip at once. */
    @Test
    fun aChangedNetworkMeansANewConnection() {
        FakeHub().use { hub ->
            val client = client(hub.port)
            try {
                client.start()
                assertNotNull(hub.accepted.poll(15, TimeUnit.SECONDS))
                Thread.sleep(300) // let the client see the upgrade
                client.retryNow() // a connection that is up stays
                assertNull(hub.accepted.poll(500, TimeUnit.MILLISECONDS))
                client.networkChanged()
                assertNotNull("kept the old connection", hub.accepted.poll(5, TimeUnit.SECONDS))
            } finally {
                client.close()
            }
        }
    }

    /** B67: a hub (or a path) that takes the connection and never answers the upgrade. */
    @Test
    fun anUnansweredHandshakeIsGivenUp() {
        ServerSocket(0, 10, InetAddress.getLoopbackAddress()).use { silent ->
            val client = client(silent.localPort)
            try {
                silent.soTimeout = 20_000
                client.start()
                silent.accept().use {
                    silent.accept().close() // throws if the client never tries again
                }
            } finally {
                client.close()
            }
        }
    }
}
