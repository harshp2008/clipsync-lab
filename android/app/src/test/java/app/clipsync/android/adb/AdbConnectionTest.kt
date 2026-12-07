package app.clipsync.android.adb

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.DataInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.security.KeyStore
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager
import kotlin.concurrent.thread

/** Our client against a fake adbd that follows adb.cpp's TLS order (CNXN, STLS, STLS, TLS, CNXN). */
class AdbConnectionTest {
    private val deviceKey = AdbKey.generate()

    private enum class Mode { OK, BARE_CLOSE, ALERT, NO_STLS }

    private fun fakeAdbd(mode: Mode, allowed: AdbKey?, commands: MutableList<String>): Pair<ServerSocket, Thread> {
        val server = ServerSocket(0, 2, InetAddress.getLoopbackAddress())
        val t = thread {
            runCatching {
                server.accept().use { plain ->
                    plain.soTimeout = 10_000
                    val pin = DataInputStream(plain.getInputStream())
                    val cnxn = AdbMessage.read(pin)
                    check(cnxn.command == AdbMessage.CNXN)
                    if (mode == Mode.NO_STLS) {
                        plain.getOutputStream().write(AdbMessage(AdbMessage.AUTH, 1, 0, ByteArray(20)).encode())
                        Thread.sleep(500)
                        return@use
                    }
                    plain.getOutputStream().write(AdbMessage(AdbMessage.STLS, AdbMessage.STLS_VERSION, 0).encode())
                    check(AdbMessage.read(pin).command == AdbMessage.STLS)
                    val tls = if (mode == Mode.ALERT) rejectingContext() else AdbTls.context(deviceKey, TestTls.provider)
                    val s = tls.socketFactory.createSocket(plain, "127.0.0.1", plain.port, true) as SSLSocket
                    s.useClientMode = false
                    s.needClientAuth = true
                    s.startHandshake()
                    val peerKey = s.session.peerCertificates[0].publicKey
                    if (mode == Mode.BARE_CLOSE || peerKey != allowed?.publicKey) {
                        s.close() // closes without a TLS alert
                        return@use
                    }
                    val input = DataInputStream(s.inputStream)
                    val out = s.outputStream
                    out.write(AdbMessage(AdbMessage.CNXN, AdbMessage.VERSION, 256 * 1024, "device::ro.product.model=Fake;features=shell_v2".toByteArray()).encode())
                    while (true) {
                        val m = AdbMessage.read(input)
                        if (m.command == AdbMessage.OPEN) {
                            val cmd = String(m.payload).trimEnd('\u0000')
                            commands += cmd
                            out.write(AdbMessage(AdbMessage.OKAY, 77, m.arg0).encode())
                            out.write(AdbMessage(AdbMessage.WRTE, 77, m.arg0, "grant=0\n".toByteArray()).encode())
                            check(AdbMessage.read(input).command == AdbMessage.OKAY)
                            out.write(AdbMessage(AdbMessage.WRTE, 77, m.arg0, "launched\n".toByteArray()).encode())
                            check(AdbMessage.read(input).command == AdbMessage.OKAY)
                            out.write(AdbMessage(AdbMessage.CLSE, 77, m.arg0).encode())
                            check(AdbMessage.read(input).command == AdbMessage.CLSE)
                            break
                        }
                    }
                }
            }
            server.close()
        }
        return server to t
    }

    /** A server that refuses the client certificate, so the client gets a TLS alert. */
    private fun rejectingContext(): SSLContext {
        val store = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null)
            setKeyEntry("adb", deviceKey.privateKey, CharArray(0), arrayOf(deviceKey.certificate))
        }
        val keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply { init(store, CharArray(0)) }
        val refuse = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = throw CertificateException("not paired")
            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        return SSLContext.getInstance("TLSv1.3", TestTls.provider).apply { init(keys.keyManagers, arrayOf(refuse), null) }
    }

    @Test
    fun connectsOverStlsAndRunsAShellCommand() {
        val key = AdbKey.generate()
        val commands = mutableListOf<String>()
        val (server, t) = fakeAdbd(Mode.OK, key, commands)
        AdbConnection.connect("127.0.0.1", server.localPort, key, AdbTls.context(key, TestTls.provider)).use { c ->
            assertTrue(c.deviceBanner.startsWith("device::"))
            assertEquals("grant=0\nlaunched\n", c.shell("echo hi"))
        }
        t.join(10_000)
        assertEquals(listOf("shell:echo hi"), commands)
    }

    private fun refusal(mode: Mode): AdbException.Reason {
        val key = AdbKey.generate()
        val (server, t) = fakeAdbd(mode, key, mutableListOf())
        try {
            AdbConnection.connect("127.0.0.1", server.localPort, key, AdbTls.context(key, TestTls.provider)).close()
            throw AssertionError("expected a refusal")
        } catch (e: AdbException) {
            return e.reason
        } finally {
            t.join(10_000)
        }
    }

    @Test
    fun aBareCloseAfterTlsIsNotAnAuthFailure() {
        assertEquals(AdbException.Reason.CLOSED_AFTER_TLS, refusal(Mode.BARE_CLOSE))
    }

    @Test
    fun aTlsAlertIsNotAuthorized() {
        assertEquals(AdbException.Reason.NOT_AUTHORIZED, refusal(Mode.ALERT))
    }

    @Test
    fun aPlainAdbdWithoutTlsIsAProtocolError() {
        val key = AdbKey.generate()
        val (server, t) = fakeAdbd(Mode.NO_STLS, key, mutableListOf())
        try {
            AdbConnection.connect("127.0.0.1", server.localPort, key, AdbTls.context(key, TestTls.provider))
            fail("expected a protocol error")
        } catch (e: AdbException) {
            assertEquals(AdbException.Reason.PROTOCOL, e.reason)
        }
        t.join(10_000)
    }

    @Test
    fun aClosedPortIsNotListening() {
        val port = ServerSocket(0).use { it.localPort }
        val key = AdbKey.generate()
        try {
            AdbConnection.connect("127.0.0.1", port, key, AdbTls.context(key, TestTls.provider))
            fail("expected not listening")
        } catch (e: AdbException) {
            assertEquals(AdbException.Reason.NOT_LISTENING, e.reason)
        }
    }

    @Test
    fun messageHeaderRoundTrips() {
        val m = AdbMessage(AdbMessage.WRTE, 3, 9, "abc".toByteArray())
        val back = AdbMessage.read(DataInputStream(m.encode().inputStream()))
        assertEquals(m, back)
        assertEquals("WRTE", AdbMessage.name(AdbMessage.WRTE))
        assertEquals("CNXN", AdbMessage.name(AdbMessage.CNXN))
        assertEquals("STLS", AdbMessage.name(AdbMessage.STLS))
    }
}
