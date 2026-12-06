package app.clipsync.android.adb

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.net.ServerSocket
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLServerSocket
import javax.net.ssl.SSLSocket
import kotlin.concurrent.thread

class PairingTest {
    /** A pairing server made of our pieces in the "bob" role, like adbd's. Returns the client's PeerInfo. */
    private fun serveOnce(server: SSLServerSocket, code: String, result: (Result<ByteArray>) -> Unit) = thread {
        result(
            runCatching {
                (server.accept() as SSLSocket).use { s ->
                    s.soTimeout = 15_000
                    s.startHandshake()
                    val mine = PairingProtocol.peerInfo(PairingProtocol.PEER_DEVICE_GUID, "adb-TESTGUID".toByteArray())
                    PairingProtocol.exchange(s, false, code.toByteArray(), TestTls.keyingMaterial, mine)
                }
            },
        )
    }

    @Test
    fun ourClientPairsWithOurServer() {
        val serverKey = AdbKey.generate()
        val clientKey = AdbKey.generate()
        TestTls.server(serverKey).use { server ->
            var got: Result<ByteArray>? = null
            val t = serveOnce(server, "482913") { got = it }
            val client = PairingClient(clientKey, AdbTls.context(clientKey, TestTls.provider), TestTls.keyingMaterial)
            val r = client.pair("127.0.0.1", server.localPort, "482913")
            t.join(10_000)
            got?.exceptionOrNull()?.printStackTrace()
            assertEquals(PairingResult.Success, r)
            val info = got!!.getOrThrow()
            assertEquals(PairingProtocol.PEER_RSA_PUB_KEY, info[0].toInt())
            assertTrue(String(info, 1, info.size - 1).trimEnd('\u0000') == clientKey.adbPublicKey())
        }
    }

    @Test
    fun aWrongCodeIsReportedAsWrongCode() {
        val serverKey = AdbKey.generate()
        val clientKey = AdbKey.generate()
        TestTls.server(serverKey).use { server ->
            // Like adbd: when our peer info does not decrypt, it just closes the connection.
            val t = serveOnce(server, "111111") { }
            val client = PairingClient(clientKey, AdbTls.context(clientKey, TestTls.provider), TestTls.keyingMaterial)
            val r = client.pair("127.0.0.1", server.localPort, "222222")
            t.join(10_000)
            assertEquals(PairingResult.WrongCode, r)
        }
    }

    @Test
    fun aClosedPairingPortIsReportedAsNotListening() {
        val port = ServerSocket(0).use { it.localPort }
        val key = AdbKey.generate()
        val r = PairingClient(key, AdbTls.context(key, TestTls.provider), TestTls.keyingMaterial).pair("127.0.0.1", port, "123456")
        assertEquals(PairingResult.NotListening, r)
    }

    /**
     * The real adb client (`adb pair`, laptop platform-tools) against a pairing server made of our
     * code. Runs only when CLIPSYNC_ADB_SANDBOX points at a throwaway directory (it becomes adb's
     * home, and its own adb server runs on CLIPSYNC_ADB_SERVER_PORT, default 5299), so the
     * normal test run stays hermetic and the user's adb server is untouched. Script:
     * scripts/adb_pair_check.sh.
     */
    @Test
    fun realAdbPairClientPairsWithOurServer() {
        val sandbox = System.getenv("CLIPSYNC_ADB_SANDBOX")
        assumeTrue("set CLIPSYNC_ADB_SANDBOX to run against the real adb", !sandbox.isNullOrBlank())
        val adbPort = System.getenv("CLIPSYNC_ADB_SERVER_PORT") ?: "5299"
        val serverKey = AdbKey.generate()
        TestTls.server(serverKey).use { server ->
            var got: Result<ByteArray>? = null
            val t = serveOnce(server, "905517") { got = it }
            val env = arrayOf("HOME=$sandbox", "ANDROID_USER_HOME=$sandbox", "PATH=" + System.getenv("PATH"))
            val p = Runtime.getRuntime().exec(arrayOf("adb", "-P", adbPort, "pair", "127.0.0.1:${server.localPort}", "905517"), env, File(sandbox))
            assertTrue("adb pair did not finish", p.waitFor(60, TimeUnit.SECONDS))
            val out = p.inputStream.bufferedReader().readText() + p.errorStream.bufferedReader().readText()
            t.join(10_000)
            Runtime.getRuntime().exec(arrayOf("adb", "-P", adbPort, "kill-server"), env, File(sandbox)).waitFor(20, TimeUnit.SECONDS)
            println("adb pair said: " + out.trim())
            val info = got!!.getOrThrow()
            assertEquals(PairingProtocol.PEER_RSA_PUB_KEY, info[0].toInt())
            assertTrue("adb did not report success: $out", out.contains("Successfully paired"))

            // Wrong code: the real adb must fail and our server must see the decrypt failure.
            var bad: Result<ByteArray>? = null
            val t2 = serveOnce(server, "905517") { bad = it }
            val p2 = Runtime.getRuntime().exec(arrayOf("adb", "-P", adbPort, "pair", "127.0.0.1:${server.localPort}", "000000"), env, File(sandbox))
            assertTrue(p2.waitFor(60, TimeUnit.SECONDS))
            val out2 = p2.inputStream.bufferedReader().readText() + p2.errorStream.bufferedReader().readText()
            t2.join(10_000)
            Runtime.getRuntime().exec(arrayOf("adb", "-P", adbPort, "kill-server"), env, File(sandbox)).waitFor(20, TimeUnit.SECONDS)
            println("adb pair (wrong code) said: " + out2.trim())
            assertTrue(bad!!.isFailure)
            assertTrue(!out2.contains("Successfully paired"))
        }
    }
}
