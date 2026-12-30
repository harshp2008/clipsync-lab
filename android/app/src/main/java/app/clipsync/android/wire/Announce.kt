package app.clipsync.android.wire

import com.google.gson.JsonArray
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonParser

/**
 * "An image is on its way" (2026-12-18), the same JSON as clipsync/notices.py, sent Fernet
 * encrypted on the mesh data channel just before a big image's state frame. The receiver shows
 * "Syncing image…" only when the image is still not there after [NOTICE_DELAY_MS].
 */
data class Announce(val id: String, val mime: String, val size: Long, val name: String, val to: List<String>?) {
    /** True if this announce is for [deviceId] (no `to` list means everyone). */
    fun addressedTo(deviceId: String) = to == null || deviceId in to

    /** The announce as JSON bytes. */
    fun encode(): ByteArray {
        val o = JsonObject()
        o.addProperty("t", TYPE)
        o.addProperty("v", 1)
        o.addProperty("id", id)
        o.addProperty("mime", mime)
        o.addProperty("size", size)
        o.addProperty("name", name)
        if (to == null) o.add("to", JsonNull.INSTANCE) else o.add("to", JsonArray().apply { to.forEach { add(it) } })
        return o.toString().toByteArray(Charsets.UTF_8)
    }

    companion object {
        const val TYPE = "incoming"
        /** Smaller images arrive about as fast as the notice would: no announce. */
        const val MIN_BYTES = 256 * 1024
        const val NOTICE_DELAY_MS = 1_000L
        private const val MAX_BYTES = 2048

        fun parse(raw: ByteArray): Announce? {
            if (raw.isEmpty() || raw.size > MAX_BYTES || raw[0] != '{'.code.toByte()) return null
            return try {
                val o = JsonParser.parseString(String(raw, Charsets.UTF_8)).asJsonObject
                if (o.get("t")?.takeIf { it.isJsonPrimitive }?.asString != TYPE) return null
                if (o.get("v")?.takeIf { it.isJsonPrimitive }?.asInt != 1) return null
                val id = o.get("id")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString ?: return null
                if (id.length !in 8..128) return null
                val mime = o.get("mime")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString ?: return null
                if (!mime.startsWith("image/") || mime.length > 64) return null
                val sizeEl = o.get("size")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber } ?: return null
                val size = sizeEl.asLong.takeIf { it >= 0 } ?: return null
                val name = o.get("name")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString
                    ?.trim()?.takeIf { it.isNotEmpty() }?.take(40) ?: "another device"
                val toEl = o.get("to")
                val to = if (toEl == null || toEl.isJsonNull) null else {
                    if (!toEl.isJsonArray) return null
                    toEl.asJsonArray.map { if (it.isJsonPrimitive && it.asJsonPrimitive.isString) it.asString else return null }
                }
                Announce(id, mime, size, name, to)
            } catch (e: Exception) {
                null
            }
        }
    }
}

/** meshcore/messages.py wrap_data_envelope: magic, 4-byte header length, {"from": id}, payload. */
object DataEnvelope {
    private val MAGIC = byteArrayOf(0, 'm'.code.toByte(), 'c'.code.toByte(), '2'.code.toByte(), 'd'.code.toByte(), 0)

    /** True if [raw] starts with the data envelope magic. */
    fun isEnvelope(raw: ByteArray): Boolean =
        raw.size >= MAGIC.size + 4 && MAGIC.indices.all { raw[it] == MAGIC[it] }

    /** (sender, payload), or null if [raw] is not a data envelope. */
    fun unwrap(raw: ByteArray): Pair<String?, ByteArray>? {
        if (!isEnvelope(raw)) return null
        val n = MAGIC.size
        val length = ((raw[n].toInt() and 0xFF) shl 24) or ((raw[n + 1].toInt() and 0xFF) shl 16) or
            ((raw[n + 2].toInt() and 0xFF) shl 8) or (raw[n + 3].toInt() and 0xFF)
        val start = n + 4 + length
        if (length < 0 || length > 4096 || raw.size < start) return null
        return try {
            val header = JsonParser.parseString(String(raw, n + 4, length, Charsets.UTF_8)).asJsonObject
            val from = header.get("from")?.takeIf { !it.isJsonNull }?.asString
            from to raw.copyOfRange(start, raw.size)
        } catch (e: Exception) {
            null
        }
    }
}
