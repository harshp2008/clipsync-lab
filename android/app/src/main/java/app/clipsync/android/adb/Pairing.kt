package app.clipsync.android.adb

import java.io.DataInputStream
import java.io.EOFException
import java.io.IOException
import java.io.OutputStream
import java.net.ConnectException
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSocket

/** How a pairing attempt ended. Never carries the code. */
sealed class PairingResult {
    object Success : PairingResult()
    /** The phone could not decrypt our message (or we theirs): a wrong or expired code. */
    object WrongCode : PairingResult()
    /** Nothing listens on the port: the pairing dialog was closed. */
    object NotListening : PairingResult()
    object Timeout : PairingResult()
    data class Failed(val reason: String) : PairingResult()
}

/**
 * adb Wireless-debugging pairing (packages/modules/adb pairing_connection.cpp / pairing_auth.cpp).
 * Role-agnostic so that a test can run the server side against the real `adb pair`.
 */
object PairingProtocol {
    const val EXPORTED_KEY_LABEL = "adb-label\u0000" // sizeof("adb-label") = 10 bytes
    const val EXPORTED_KEY_SIZE = 64
    val CLIENT_NAME = "adb pair client\u0000".toByteArray(Charsets.US_ASCII)
    val SERVER_NAME = "adb pair server\u0000".toByteArray(Charsets.US_ASCII)
    private const val HEADER_VERSION = 1
    const val TYPE_SPAKE2_MSG = 0
    const val TYPE_PEER_INFO = 1
    const val PEER_INFO_SIZE = 8192
    const val PEER_RSA_PUB_KEY = 0
    const val PEER_DEVICE_GUID = 1
    private const val MAX_PAYLOAD = PEER_INFO_SIZE * 2
    private val HKDF_INFO = "adb pairing_auth aes-128-gcm key".toByteArray(Charsets.US_ASCII)

    class DecryptFailed : IOException("peer info did not decrypt")

    /** A PeerInfo struct: type byte, then the data, NUL padded to 8192 bytes. */
    fun peerInfo(type: Int, data: ByteArray): ByteArray {
        require(data.size < PEER_INFO_SIZE - 1)
        return ByteArray(PEER_INFO_SIZE).also {
            it[0] = type.toByte()
            System.arraycopy(data, 0, it, 1, data.size)
        }
    }

    /**
     * Run the exchange on an established TLS socket. Returns the peer's decrypted PeerInfo.
     * [password] is the code bytes; the keying material is appended here.
     */
    fun exchange(
        socket: SSLSocket,
        isClient: Boolean,
        password: ByteArray,
        keyingMaterial: KeyingMaterial,
        myPeerInfo: ByteArray,
        spake: Spake2 = Spake2(
            if (isClient) Spake2.Role.ALICE else Spake2.Role.BOB,
            if (isClient) CLIENT_NAME else SERVER_NAME,
            if (isClient) SERVER_NAME else CLIENT_NAME,
        ),
    ): ByteArray {
        val ekm = keyingMaterial.export(socket, EXPORTED_KEY_LABEL, EXPORTED_KEY_SIZE)
        val input = DataInputStream(socket.inputStream)
        val output = socket.outputStream

        writePacket(output, TYPE_SPAKE2_MSG, spake.generateMessage(password + ekm))
        val theirMsg = readPacket(input, TYPE_SPAKE2_MSG)
        val cipher = PairingCipher(spake.processMessage(theirMsg))

        writePacket(output, TYPE_PEER_INFO, cipher.encrypt(myPeerInfo))
        val theirs = try {
            readPacket(input, TYPE_PEER_INFO)
        } catch (e: EOFException) {
            throw DecryptFailed() // the phone closes the connection when it cannot decrypt ours
        }
        val plain = cipher.decrypt(theirs) ?: throw DecryptFailed()
        if (plain.size != PEER_INFO_SIZE) throw IOException("peer info has size ${plain.size}")
        return plain
    }

    /** Write one pairing packet: header, then payload. */
    fun writePacket(output: OutputStream, type: Int, payload: ByteArray) {
        val header = ByteArray(6)
        header[0] = HEADER_VERSION.toByte()
        header[1] = type.toByte()
        val n = payload.size
        header[2] = (n ushr 24).toByte(); header[3] = (n ushr 16).toByte(); header[4] = (n ushr 8).toByte(); header[5] = n.toByte()
        output.write(header + payload)
        output.flush()
    }

    /** Read one pairing packet of [expectedType]; throw on anything else. */
    fun readPacket(input: DataInputStream, expectedType: Int): ByteArray {
        val header = ByteArray(6)
        input.readFully(header)
        if (header[0].toInt() != HEADER_VERSION) throw IOException("pairing header version ${header[0]}")
        if (header[1].toInt() != expectedType) throw IOException("pairing packet type ${header[1]}, wanted $expectedType")
        val n = ((header[2].toInt() and 0xff) shl 24) or ((header[3].toInt() and 0xff) shl 16) or
            ((header[4].toInt() and 0xff) shl 8) or (header[5].toInt() and 0xff)
        if (n <= 0 || n > MAX_PAYLOAD) throw IOException("pairing payload size $n")
        return ByteArray(n).also { input.readFully(it) }
    }

    /** AES-128-GCM with adb's key derivation and per-direction counters as nonces. */
    class PairingCipher(keyMaterial: ByteArray) {
        private val key = SecretKeySpec(hkdfSha256(keyMaterial, HKDF_INFO, 16), "AES")
        private var encSequence = 0L
        private var decSequence = 0L

        fun encrypt(plain: ByteArray): ByteArray =
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(128, nonce(encSequence++)))
                doFinal(plain)
            }

        fun decrypt(sealed: ByteArray): ByteArray? = try {
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, nonce(decSequence)))
                doFinal(sealed)
            }.also { decSequence++ }
        } catch (e: java.security.GeneralSecurityException) {
            null
        }

        private fun nonce(sequence: Long) = ByteArray(12).also {
            for (i in 0 until 8) it[i] = (sequence ushr (8 * i)).toByte()
        }
    }

    /** RFC 5869 with no salt (= HashLen zero bytes), output up to 32 bytes. */
    fun hkdfSha256(secret: ByteArray, info: ByteArray, length: Int): ByteArray {
        require(length <= 32)
        val extract = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(ByteArray(32), "HmacSHA256")) }
        val prk = extract.doFinal(secret)
        val expand = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(prk, "HmacSHA256")) }
        expand.update(info)
        expand.update(1.toByte())
        return expand.doFinal().copyOf(length)
    }
}

/** The app side: pair this app's key with the phone's adbd. */
class PairingClient(
    private val key: AdbKey,
    private val tls: SSLContext,
    private val keyingMaterial: KeyingMaterial,
) {
    /** Pair with adbd at [host]:[port] using the pairing [code] shown on the phone. */
    fun pair(host: String, port: Int, code: String, timeoutMs: Int = 15_000): PairingResult {
        val digits = code.filter { it.isDigit() }
        if (digits.isEmpty()) return PairingResult.WrongCode
        val plain = Socket()
        return try {
            plain.soTimeout = timeoutMs
            plain.connect(InetSocketAddress(host, port), timeoutMs)
            AdbTls.client(tls, plain, host, port).use { socket ->
                val mine = PairingProtocol.peerInfo(PairingProtocol.PEER_RSA_PUB_KEY, key.adbPublicKey().toByteArray())
                PairingProtocol.exchange(socket, true, digits.toByteArray(Charsets.US_ASCII), keyingMaterial, mine)
                PairingResult.Success
            }
        } catch (e: PairingProtocol.DecryptFailed) {
            PairingResult.WrongCode
        } catch (e: ConnectException) {
            PairingResult.NotListening
        } catch (e: SocketTimeoutException) {
            PairingResult.Timeout
        } catch (e: SSLException) {
            // After a wrong code the phone may also drop the TLS link mid-record.
            PairingResult.Failed("tls: ${e.javaClass.simpleName}")
        } catch (e: Exception) {
            PairingResult.Failed(e.javaClass.simpleName)
        } finally {
            runCatching { plain.close() }
        }
    }
}
