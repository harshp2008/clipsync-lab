package app.clipsync.android.adb

import app.clipsync.android.embedded.HelperLauncher
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.DataInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.SSLSocket
import kotlin.concurrent.thread

/** B45: the launch client must keep the connection open until the shell ends (fake adbd). */
class LaunchShellTest {
    private val deviceKey = AdbKey.generate()

    /** [steps]: (delay in ms, text to send) then CLSE unless [neverClose]. [clientHungUp] is set if the client's link died while we waited. */
    private fun fakeAdbd(steps: List<Pair<Long, String>>, neverClose: Boolean, clientKey: AdbKey, clientHungUp: AtomicBoolean): Pair<ServerSocket, Thread> {
        val server = ServerSocket(0, 2, InetAddress.getLoopbackAddress())
        val t = thread {
            runCatching {
                server.accept().use { plain ->
                    plain.soTimeout = 20_000
                    val pin = DataInputStream(plain.getInputStream())
                    check(AdbMessage.read(pin).command == AdbMessage.CNXN)
                    plain.getOutputStream().write(AdbMessage(AdbMessage.STLS, AdbMessage.STLS_VERSION, 0).encode())
                    check(AdbMessage.read(pin).command == AdbMessage.STLS)
                    val s = AdbTls.context(deviceKey, TestTls.provider).socketFactory.createSocket(plain, "127.0.0.1", plain.port, true) as SSLSocket
                    s.useClientMode = false
                    s.needClientAuth = true
                    s.startHandshake()
                    check(s.session.peerCertificates[0].publicKey == clientKey.publicKey)
                    val input = DataInputStream(s.inputStream)
                    val out = s.outputStream
                    out.write(AdbMessage(AdbMessage.CNXN, AdbMessage.VERSION, 256 * 1024, "device::features=shell_v2".toByteArray()).encode())
                    val open = generateSequence { AdbMessage.read(input) }.first { it.command == AdbMessage.OPEN }
                    out.write(AdbMessage(AdbMessage.OKAY, 77, open.arg0).encode())
                    for ((delay, text) in steps) {
                        Thread.sleep(delay)
                        out.write(AdbMessage(AdbMessage.WRTE, 77, open.arg0, text.toByteArray()).encode())
                        // A client that already hung up cannot answer with OKAY.
                        val ack = runCatching { AdbMessage.read(input) }.getOrNull()
                        if (ack?.command != AdbMessage.OKAY) { clientHungUp.set(true); return@use }
                    }
                    if (neverClose) {
                        Thread.sleep(3_000)
                    } else {
                        out.write(AdbMessage(AdbMessage.CLSE, 77, open.arg0).encode())
                        runCatching { AdbMessage.read(input) }
                    }
                }
            }
            server.close()
        }
        return server to t
    }

    @Test
    fun theClientWaitsForTheSlowOutputInsteadOfHangingUp() {
        val key = AdbKey.generate()
        val hungUp = AtomicBoolean(false)
        // pm grant is slow: the shell talks 400 ms, then 700 ms later again, then ends. (The real hang-up was 0.27 s.)
        val (server, t) = fakeAdbd(
            listOf(400L to "launched=1\n", 700L to "grant=0\nauthtime=0\ntlsport=4242\n"), neverClose = false, clientKey = key, clientHungUp = hungUp,
        )
        val report = AdbConnection.connect("127.0.0.1", server.localPort, key, AdbTls.context(key, TestTls.provider)).use { adb ->
            HelperLauncher.launch(adb, "irrelevant", timeoutMs = 10_000)
        }
        t.join(10_000)
        assertFalse("client hung up early", hungUp.get())
        assertTrue(report.launched)
        assertEquals(true, report.granted) // the part after the launch still arrived
        assertEquals(0L, report.authTimeoutMs)
    }

    @Test
    fun noLaunchedLineIsAFailureWithTheRedactedOutput() {
        val key = AdbKey.generate()
        val (server, t) = fakeAdbd(listOf(50L to "grant=0\ntoken=Zx81kPq0Lm2nB7vC4xR9tY6uI3oP5aSdFgHjKl0qWe\n"), false, key, AtomicBoolean())
        try {
            AdbConnection.connect("127.0.0.1", server.localPort, key, AdbTls.context(key, TestTls.provider)).use { adb ->
                HelperLauncher.launch(adb, "irrelevant", timeoutMs = 10_000)
            }
            fail("expected LaunchFailed")
        } catch (e: HelperLauncher.LaunchFailed) {
            assertTrue(e.message!!, e.message!!.contains("without launched=1"))
            assertTrue(e.output, e.output.contains("grant=0"))
            assertFalse("secret leaked: ${e.output}", e.output.contains("Zx81kPq0Lm2nB7vC4xR9tY6uI3oP5aSdFgHjKl0qWe"))
        }
        t.join(10_000)
    }

    @Test
    fun aShellThatNeverEndsTimesOutWithAClearMessage() {
        val key = AdbKey.generate()
        val (server, t) = fakeAdbd(listOf(50L to "grant=0\n"), neverClose = true, clientKey = key, clientHungUp = AtomicBoolean())
        val started = System.nanoTime()
        try {
            AdbConnection.connect("127.0.0.1", server.localPort, key, AdbTls.context(key, TestTls.provider)).use { adb ->
                HelperLauncher.launch(adb, "irrelevant", timeoutMs = 800)
            }
            fail("expected LaunchFailed")
        } catch (e: HelperLauncher.LaunchFailed) {
            assertTrue(e.message!!, e.message!!.contains("no launched=1 within"))
            assertTrue(e.output.contains("grant=0"))
        }
        val ms = (System.nanoTime() - started) / 1_000_000
        assertTrue("took $ms ms", ms < 2_500)
        t.join(10_000)
    }
}
