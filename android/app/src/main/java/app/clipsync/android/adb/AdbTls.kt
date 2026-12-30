package app.clipsync.android.adb

import java.net.Socket
import java.security.Principal
import java.security.PrivateKey
import java.security.Provider
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLEngine
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509ExtendedKeyManager
import javax.net.ssl.X509ExtendedTrustManager

/** Exports TLS keying material (RFC 5705). Android: `SSLSockets`; JVM tests: Conscrypt. */
fun interface KeyingMaterial {
    /** [length] bytes of keying material for [label] from the TLS session. */
    fun export(socket: SSLSocket, label: String, length: Int): ByteArray
}

/**
 * TLS 1.3 set-up for adb: always offer our one certificate (adbd's CA-name hint is ignored),
 * and do not verify the other side. Why that is acceptable: in pairing, SPAKE2 authenticates
 * both sides; in connect, adbd authenticates us, and we send it nothing secret (a fixed shell
 * command). A fake service on 127.0.0.1 could at worst learn our public key.
 */
object AdbTls {
    private const val ALIAS = "adb"

    /** A TLS 1.3 context that presents [key] and accepts adbd's self-signed certificate. */
    fun context(key: AdbKey, provider: Provider? = null): SSLContext {
        val context = if (provider != null) SSLContext.getInstance("TLSv1.3", provider) else SSLContext.getInstance("TLSv1.3")
        context.init(arrayOf(OneKey(key)), arrayOf(TrustAll), null)
        return context
    }

    /** Wrap an already-connected socket as the TLS client (adb connect after STLS, or pairing). */
    fun client(context: SSLContext, plain: Socket, host: String, port: Int): SSLSocket =
        (context.socketFactory.createSocket(plain, host, port, true) as SSLSocket).apply {
            useClientMode = true
            enabledProtocols = arrayOf("TLSv1.3")
            startHandshake()
        }

    private class OneKey(private val key: AdbKey) : X509ExtendedKeyManager() {
        override fun getClientAliases(keyType: String?, issuers: Array<out Principal>?) = arrayOf(ALIAS)
        override fun chooseClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, socket: Socket?) = ALIAS
        override fun chooseEngineClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, engine: SSLEngine?) = ALIAS
        override fun getServerAliases(keyType: String?, issuers: Array<out Principal>?) = arrayOf(ALIAS)
        override fun chooseServerAlias(keyType: String?, issuers: Array<out Principal>?, socket: Socket?) = ALIAS
        override fun chooseEngineServerAlias(keyType: String?, issuers: Array<out Principal>?, engine: SSLEngine?) = ALIAS
        override fun getCertificateChain(alias: String?): Array<X509Certificate> = arrayOf(key.certificate)
        override fun getPrivateKey(alias: String?): PrivateKey = key.privateKey
    }

    @Suppress("CustomX509TrustManager", "TrustAllX509TrustManager")
    private object TrustAll : X509ExtendedTrustManager() {
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?, socket: Socket?) = Unit
        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?, socket: Socket?) = Unit
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?, engine: SSLEngine?) = Unit
        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?, engine: SSLEngine?) = Unit
        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }
}
