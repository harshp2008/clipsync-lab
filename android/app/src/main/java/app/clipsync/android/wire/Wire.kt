package app.clipsync.android.wire

import com.google.gson.GsonBuilder
import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.google.gson.JsonPrimitive
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.Base64

/** Wire format shared with clipsync/protocol.py and meshcore/messages.py. */
object Limits {
    const val MAX_TEXT_BYTES = 1_000_000

    /**
     * Largest image the phone sends. 2026-12-18: 9 MB, not the laptop's 16 MB. The frame is
     * about 1.78 times the image (base64 inside the JSON, then Fernet), and OkHttp closes the
     * socket when one message would take its send queue past 16 MiB (MAX_QUEUE_SIZE). A 9 MB
     * image is a 16.1 MB frame. Undo: 6_000_000. Bigger needs the inner base64 dropped.
     */
    const val MAX_IMAGE_BYTES = 9_000_000

    /** Largest image the phone accepts (the laptop's clipsync.imagefit.MESH_IMAGE_BYTES). */
    const val MAX_RECEIVE_IMAGE_BYTES = 16_000_000

    /** Largest image in a [ClipPayload] (clipsync.protocol.MAX_IMAGE_BYTES). */
    const val MAX_PAYLOAD_IMAGE_BYTES = 16 * 1024 * 1024

    /** A mesh state value with a [MAX_RECEIVE_IMAGE_BYTES] image (imagefit.mesh_state_payload_bytes). */
    const val MAX_STATE_PAYLOAD_BYTES = 4 * ((MAX_RECEIVE_IMAGE_BYTES + 2) / 3) + 64 * 1024
    const val MAX_STATE_HEADER_BYTES = 4096
    const val MAX_CLOCK_AHEAD_MS = 300_000L
    val TEXT_MIMES = setOf("text/plain", "text/html", "text/uri-list")
    /** 2026-12-18: avif, heic and heif go as they are too (clipsync.protocol.SUPPORTED_IMAGE_MIMES). */
    val IMAGE_MIMES = setOf("image/png", "image/jpeg", "image/webp", "image/gif", "image/avif", "image/heic", "image/heif")
}

class WireException(message: String, cause: Throwable? = null) : Exception(message, cause)

private val gson = GsonBuilder().disableHtmlEscaping().create()

private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

private fun strictUtf8(bytes: ByteArray): String =
    Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
        .decode(ByteBuffer.wrap(bytes))
        .toString()

/** One clipboard value. [body] is the UTF-8 text or the raw image bytes. */
class ClipPayload private constructor(val kind: String, val mime: String, val body: ByteArray) {
    val text: String get() = String(body, Charsets.UTF_8)

    fun contentHash(): String {
        val digest = MessageDigest.getInstance("SHA-256")
        digest.update("clipsync/1\u0000$kind\u0000$mime\u0000".toByteArray(Charsets.US_ASCII))
        digest.update(body)
        return hex(digest.digest())
    }

    companion object {
        fun text(value: String, mime: String = "text/plain") =
            of("text", mime, value.toByteArray(Charsets.UTF_8))

        fun image(data: ByteArray, mime: String) = of("image", mime, data)

        fun of(kind: String, mime: String, body: ByteArray): ClipPayload {
            val (mimes, limit) = when (kind) {
                "text" -> Limits.TEXT_MIMES to Limits.MAX_TEXT_BYTES
                "image" -> Limits.IMAGE_MIMES to Limits.MAX_PAYLOAD_IMAGE_BYTES
                else -> throw WireException("unknown kind")
            }
            if (mime !in mimes) throw WireException("unsupported MIME $mime")
            if (body.isEmpty() || body.size > limit) throw WireException("payload size ${body.size}")
            return ClipPayload(kind, mime, body)
        }
    }
}

/** The plaintext frame (what Fernet encrypts). Python does not need canonical JSON to decode. */
data class ClipMessage(
    val origin: String,
    val seq: Long,
    val msgId: String,
    val createdAt: Double,
    val payload: ClipPayload,
) {
    fun encode(): ByteArray {
        val body = JsonObject()
        if (payload.kind == "image") {
            body.addProperty("data_b64", Base64.getEncoder().encodeToString(payload.body))
        }
        body.addProperty("kind", payload.kind)
        body.addProperty("mime", payload.mime)
        if (payload.kind == "text") body.addProperty("text", payload.text)
        val root = JsonObject()
        root.addProperty("content_hash", payload.contentHash())
        root.addProperty("created_at", createdAt)
        root.addProperty("id", msgId)
        root.addProperty("origin", origin)
        root.add("payload", body)
        root.addProperty("seq", seq)
        root.addProperty("v", 1)
        return gson.toJson(root).toByteArray(Charsets.UTF_8)
    }

    companion object {
        fun decode(frame: ByteArray): ClipMessage = try {
            val root = JsonParser.parseString(strictUtf8(frame)).asJsonObject
            if (root.get("v").asInt != 1) throw WireException("unsupported wire version")
            val body = root.getAsJsonObject("payload")
            val kind = body.get("kind").asString
            val bytes = if (kind == "image") {
                Base64.getDecoder().decode(body.get("data_b64").asString)
            } else {
                body.get("text").asString.toByteArray(Charsets.UTF_8)
            }
            val payload = ClipPayload.of(kind, body.get("mime").asString, bytes)
            if (root.get("content_hash").asString != payload.contentHash()) {
                throw WireException("content_hash mismatch")
            }
            val msgId = root.get("id").asString
            if (!msgId.matches(Regex("[0-9a-f]{32}"))) throw WireException("bad id")
            val origin = root.get("origin").asString
            if (origin.isEmpty() || origin.length > 128) throw WireException("bad origin")
            val seq = root.get("seq").asLong
            if (seq < 0) throw WireException("bad seq")
            ClipMessage(origin, seq, msgId, root.get("created_at").asDouble, payload)
        } catch (e: WireException) {
            throw e
        } catch (e: Exception) {
            throw WireException("invalid clip frame", e)
        }
    }
}

/** (wall_ms, counter, author), ordered like the Python tuple (author by code point). */
data class StateVersion(val wallMs: Long, val counter: Long, val author: String) :
    Comparable<StateVersion> {
    override fun compareTo(other: StateVersion): Int {
        if (wallMs != other.wallMs) return wallMs.compareTo(other.wallMs)
        if (counter != other.counter) return counter.compareTo(other.counter)
        val a = author.codePoints().toArray()
        val b = other.author.codePoints().toArray()
        for (i in 0 until minOf(a.size, b.size)) if (a[i] != b[i]) return a[i].compareTo(b[i])
        return a.size.compareTo(b.size)
    }
}

/**
 * magic | u32 BE header length | header JSON | body (the Fernet token). [mime] (optional) is the
 * content type in the clear header, as laptops send it: the hub shows it in flow events and the
 * early signal ([Coming]) tells receivers that an image is on its way. Never content.
 */
class StateFrame(
    val key: String,
    val version: StateVersion,
    val body: ByteArray,
    val mime: String? = null,
) {
    fun encode(): ByteArray {
        val header = JsonObject()
        header.addProperty("author", version.author)
        header.add("hlc", JsonArray().apply {
            add(JsonPrimitive(version.wallMs))
            add(JsonPrimitive(version.counter))
        })
        header.addProperty("key", key)
        if (mime != null) header.addProperty("mime", mime)
        header.addProperty("v", 1)
        val bytes = gson.toJson(header).toByteArray(Charsets.UTF_8)
        if (bytes.size > Limits.MAX_STATE_HEADER_BYTES) throw WireException("header too large")
        return ByteBuffer.allocate(MAGIC.size + 4 + bytes.size + body.size)
            .put(MAGIC).putInt(bytes.size).put(bytes).put(body).array()
    }

    companion object {
        private val MAGIC = byteArrayOf(0, 'm'.code.toByte(), 'c'.code.toByte(), '2'.code.toByte(), 's'.code.toByte(), 0)

        fun isStateFrame(raw: ByteArray) =
            raw.size >= MAGIC.size + 4 && MAGIC.indices.all { raw[it] == MAGIC[it] }

        fun decode(raw: ByteArray): StateFrame = try {
            if (!isStateFrame(raw)) throw WireException("not a state frame")
            val length = ByteBuffer.wrap(raw, MAGIC.size, 4).int
            val start = MAGIC.size + 4
            if (length < 0 || length > Limits.MAX_STATE_HEADER_BYTES || raw.size < start + length) {
                throw WireException("bad header length")
            }
            val header = JsonParser.parseString(strictUtf8(raw.copyOfRange(start, start + length))).asJsonObject
            if (header.get("v").asInt != 1) throw WireException("unsupported state version")
            val key = header.get("key").asString
            if (!key.matches(Regex("[a-z0-9][a-z0-9._-]{0,63}"))) throw WireException("bad key")
            val author = header.get("author").asString
            val hlc = header.getAsJsonArray("hlc")
            val wall = hlc[0].asLong
            val counter = hlc[1].asLong
            if (author.isEmpty() || hlc.size() != 2 || wall < 0 || counter < 0) throw WireException("bad version")
            val mime = header.get("mime")?.takeIf { it.isJsonPrimitive }?.asString
            StateFrame(key, StateVersion(wall, counter, author), raw.copyOfRange(start + length, raw.size), mime)
        } catch (e: WireException) {
            throw e
        } catch (e: Exception) {
            throw WireException("invalid state frame", e)
        }
    }
}

/** Text control frames sent by a member that never volunteers as hub. */
object Control {
    /** A tablet is sent as a phone with a subkind, so a hub that predates tablets shows a phone. */
    fun hello(deviceId: String, name: String, groupId: String, kind: String? = null): String {
        val root = JsonObject()
        root.addProperty("device_id", deviceId)
        if (groupId != "default") root.addProperty("group_id", groupId)
        if (kind != null) root.addProperty("kind", if (kind == "tablet") "phone" else kind)
        root.addProperty("name", name)
        if (kind == "tablet") root.addProperty("subkind", "tablet")
        root.addProperty("type", "hello")
        root.addProperty("will_hub", false)
        return gson.toJson(root)
    }

    const val STATE_SYNC = """{"type":"state_sync"}"""
    const val LEAVING = """{"type":"leaving"}"""
}
