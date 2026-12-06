package app.clipsync.android.adb

import org.conscrypt.Conscrypt
import java.net.InetAddress
import java.security.Provider
import javax.net.ssl.SSLServerSocket

/** Conscrypt on the laptop JVM: same TLS engine family as the phone, plus keying-material export. */
object TestTls {
    val provider: Provider by lazy { Conscrypt.newProvider() }

    val keyingMaterial = KeyingMaterial { socket, label, length ->
        Conscrypt.exportKeyingMaterial(socket, label, null, length)
    }

    fun server(key: AdbKey, port: Int = 0): SSLServerSocket =
        (AdbTls.context(key, provider).serverSocketFactory.createServerSocket(port, 4, InetAddress.getLoopbackAddress()) as SSLServerSocket).apply {
            needClientAuth = true
            enabledProtocols = arrayOf("TLSv1.3")
        }
}
