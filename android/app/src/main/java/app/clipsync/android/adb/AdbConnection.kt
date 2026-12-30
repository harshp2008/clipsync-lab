package app.clipsync.android.adb

import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.DataInputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.ConnectException
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException

/** One adb packet (adb/protocol.txt): 24-byte little-endian header plus payload. */
data class AdbMessage(val command: Int, val arg0: Int, val arg1: Int, val payload: ByteArray = ByteArray(0)) {
    /** The message as adb wire bytes (header, then payload). */
    fun encode(): ByteArray {
        val out = ByteArray(HEADER + payload.size)
        put(out, 0, command); put(out, 4, arg0); put(out, 8, arg1); put(out, 12, payload.size)
        put(out, 16, payload.fold(0) { acc, b -> acc + (b.toInt() and 0xff) })
        put(out, 20, command.inv())
        System.arraycopy(payload, 0, out, HEADER, payload.size)
        return out
    }

    override fun equals(other: Any?) = other is AdbMessage && command == other.command && arg0 == other.arg0 &&
        arg1 == other.arg1 && payload.contentEquals(other.payload)

    override fun hashCode() = command * 31 + payload.contentHashCode()

    companion object {
        const val HEADER = 24
        const val CNXN = 0x4e584e43
        const val STLS = 0x534c5453
        const val AUTH = 0x48545541
        const val OPEN = 0x4e45504f
        const val OKAY = 0x59414b4f
        const val WRTE = 0x45545257
        const val CLSE = 0x45534c43
        const val VERSION = 0x01000001
        const val STLS_VERSION = 0x01000000
        const val MAX_PAYLOAD = 1024 * 1024

        fun read(input: DataInputStream, maxPayload: Int = MAX_PAYLOAD): AdbMessage {
            val header = ByteArray(HEADER)
            input.readFully(header)
            val command = get(header, 0)
            if (get(header, 20) != command.inv()) throw IOException("bad adb magic")
            val length = get(header, 12)
            if (length < 0 || length > maxPayload) throw IOException("adb payload size $length")
            val payload = ByteArray(length).also { input.readFully(it) }
            return AdbMessage(command, get(header, 4), get(header, 8), payload)
        }

        fun name(command: Int): String = String(ByteArray(4) { (command ushr (8 * it)).toByte() }, Charsets.US_ASCII)

        private fun put(b: ByteArray, at: Int, v: Int) {
            for (i in 0 until 4) b[at + i] = (v ushr (8 * i)).toByte()
        }

        private fun get(b: ByteArray, at: Int): Int =
            (0 until 4).fold(0) { acc, i -> acc or ((b[at + i].toInt() and 0xff) shl (8 * i)) }
    }
}

/** Why a connection to adbd did not work. Content-free, maps to a wizard message. */
class AdbException(val reason: Reason, message: String) : IOException(message) {
    enum class Reason {
        /** Nothing listens on that port (Wireless debugging off, or the port changed). */
        NOT_LISTENING,
        /** adbd answered but did not accept our key over TLS (not paired, or revoked). */
        NOT_AUTHORIZED,
        /** The link closed around TLS without a TLS alert. Transient until it keeps happening. */
        CLOSED_AFTER_TLS,
        /** The other side is not a Wireless-debugging adbd (no STLS). */
        PROTOCOL,
        TIMEOUT,
        IO,
    }
}

/**
 * The client half of adb over Wireless debugging: CNXN, STLS, TLS 1.3 with our certificate, then
 * `shell:` streams. Enough to run one command; no sync, no forwarding.
 */
class AdbConnection private constructor(
    private val socket: Socket,
    private val input: DataInputStream,
    private val output: OutputStream,
    val deviceBanner: String,
    private val maxPayload: Int,
) : Closeable {
    private var nextLocalId = 1

    /** What a shell stream gave back. [closed] is false when we stopped at the deadline. */
    class ShellResult(val output: String, val closed: Boolean)

    /** Run `command` with `sh -c` as the shell user; returns stdout+stderr (for our own fixed commands). */
    fun shell(command: String, maxOutput: Int = 64 * 1024): String = shellWithin(command, null, maxOutput).output

    /**
     * Like [shell], but never hangs up early: it keeps the connection open and reads until the
     * remote side closes the stream (EOF) or [timeoutMs] has passed. adbd kills the shell when
     * the connection goes away, so closing before the command finished loses its tail (B45).
     * The caller decides from [ShellResult.output] whether the command did what it must.
     */
    fun shellWithin(command: String, timeoutMs: Long?, maxOutput: Int = 64 * 1024): ShellResult {
        val localId = nextLocalId++
        val deadline = timeoutMs?.let { System.nanoTime() + it * 1_000_000 }
        send(AdbMessage(AdbMessage.OPEN, localId, 0, ("shell:$command").toByteArray() + 0))
        val out = ByteArrayOutputStream()
        var remoteId = 0
        while (true) {
            val m = try {
                if (deadline != null) {
                    val left = (deadline - System.nanoTime()) / 1_000_000
                    if (left <= 0) return ShellResult(out.toString(Charsets.UTF_8.name()), false)
                    socket.soTimeout = left.coerceIn(1, Int.MAX_VALUE.toLong()).toInt()
                }
                read()
            } catch (e: AdbException) {
                if (e.reason == AdbException.Reason.TIMEOUT && deadline != null) {
                    return ShellResult(out.toString(Charsets.UTF_8.name()), false)
                }
                throw e
            }
            when (m.command) {
                AdbMessage.OKAY -> if (m.arg1 == localId) remoteId = m.arg0
                AdbMessage.WRTE -> if (m.arg1 == localId) {
                    remoteId = m.arg0
                    if (out.size() < maxOutput) out.write(m.payload, 0, minOf(m.payload.size, maxOutput - out.size()))
                    send(AdbMessage(AdbMessage.OKAY, localId, remoteId))
                }
                AdbMessage.CLSE -> if (m.arg1 == localId || m.arg1 == 0) {
                    if (remoteId != 0) runCatching { send(AdbMessage(AdbMessage.CLSE, localId, remoteId)) }
                    return ShellResult(out.toString(Charsets.UTF_8.name()), true)
                }
                else -> Unit
            }
        }
    }

    private fun send(m: AdbMessage) {
        output.write(m.encode())
        output.flush()
    }

    private fun read(): AdbMessage = try {
        AdbMessage.read(input, maxPayload)
    } catch (e: SocketTimeoutException) {
        throw AdbException(AdbException.Reason.TIMEOUT, "adb read timed out")
    }

    override fun close() {
        runCatching { socket.close() }
    }

    companion object {
        private const val BANNER = "host::\u0000"

        fun connect(host: String, port: Int, key: AdbKey, tls: SSLContext, timeoutMs: Int = 10_000): AdbConnection {
            val plain = Socket()
            try {
                plain.soTimeout = timeoutMs
                plain.tcpNoDelay = true
                try {
                    plain.connect(InetSocketAddress(host, port), timeoutMs)
                } catch (e: ConnectException) {
                    throw AdbException(AdbException.Reason.NOT_LISTENING, "nothing listens on port $port")
                } catch (e: SocketTimeoutException) {
                    throw AdbException(AdbException.Reason.TIMEOUT, "connect timed out")
                }
                val plainIn = DataInputStream(plain.getInputStream())
                val plainOut = plain.getOutputStream()
                plainOut.write(AdbMessage(AdbMessage.CNXN, AdbMessage.VERSION, AdbMessage.MAX_PAYLOAD, BANNER.toByteArray()).encode())
                plainOut.flush()
                val first = readOrFail(plainIn, "no answer to CNXN")
                if (first.command != AdbMessage.STLS) {
                    throw AdbException(AdbException.Reason.PROTOCOL, "adbd answered ${AdbMessage.name(first.command)}, not STLS")
                }
                plainOut.write(AdbMessage(AdbMessage.STLS, AdbMessage.STLS_VERSION, 0).encode())
                plainOut.flush()

                val secure = try {
                    AdbTls.client(tls, plain, host, port)
                } catch (e: SSLException) {
                    throw tlsFailure("TLS handshake failed", e)
                }
                val input = DataInputStream(secure.inputStream)
                // TLS 1.3: a rejected client certificate shows up on the first read, not in the handshake.
                val cnxn = try {
                    AdbMessage.read(input)
                } catch (e: SSLException) {
                    throw tlsFailure("no CNXN after TLS", e)
                } catch (e: EOFException) {
                    throw AdbException(AdbException.Reason.CLOSED_AFTER_TLS, "adbd closed the link after TLS")
                } catch (e: SocketTimeoutException) {
                    throw AdbException(AdbException.Reason.TIMEOUT, "no CNXN after TLS")
                }
                if (cnxn.command != AdbMessage.CNXN) {
                    throw AdbException(AdbException.Reason.PROTOCOL, "expected CNXN, got ${AdbMessage.name(cnxn.command)}")
                }
                val max = if (cnxn.arg1 in 4096..AdbMessage.MAX_PAYLOAD) cnxn.arg1 else AdbMessage.MAX_PAYLOAD
                return AdbConnection(secure, input, secure.outputStream, String(cnxn.payload).trimEnd('\u0000'), max)
            } catch (e: AdbException) {
                runCatching { plain.close() }
                throw e
            } catch (e: IOException) {
                runCatching { plain.close() }
                throw AdbException(AdbException.Reason.IO, e.javaClass.simpleName)
            }
        }

        /** Only a TLS alert says adbd rejected us; anything else is just a lost link. */
        private fun tlsFailure(what: String, e: SSLException): AdbException {
            val alert = generateSequence<Throwable>(e) { it.cause }.any { it.message?.contains("alert", ignoreCase = true) == true }
            val reason = if (alert) AdbException.Reason.NOT_AUTHORIZED else AdbException.Reason.CLOSED_AFTER_TLS
            return AdbException(reason, "$what: ${e.javaClass.simpleName}")
        }

        private fun readOrFail(input: InputStream, what: String): AdbMessage = try {
            AdbMessage.read(DataInputStream(input))
        } catch (e: SocketTimeoutException) {
            throw AdbException(AdbException.Reason.TIMEOUT, what)
        } catch (e: EOFException) {
            throw AdbException(AdbException.Reason.PROTOCOL, "$what (closed)")
        }
    }
}
