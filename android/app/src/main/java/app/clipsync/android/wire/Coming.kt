package app.clipsync.android.wire

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser

/**
 * The early signal, version 1 (clipsync-lab docs/design/incoming-status-feed.md section 3; Python
 * meshcore/coming.py). After `coming_ready` from the hub, this device sends `state_coming` with
 * phase `sending` just before each state frame, on the same socket, so receivers (a laptop's
 * Win11Clip) can show a loading tile while a big image uploads. It carries only what the frame's
 * clear header already has (key, version, size on the wire, mime), never content.
 *
 * The app does not read the hub's own `state_coming` / `state_dropped` frames yet (they are
 * ignored like any unknown text frame).
 */
object Coming {
    const val VERSION = 1
    const val SUB = """{"type":"coming_sub","v":1}"""

    /** True for the hub's `coming_ready` (any version from 1 up: the hub answers its own). */
    fun isReady(text: String): Boolean = runCatching {
        val root = JsonParser.parseString(text).asJsonObject
        root.get("type").asString == "coming_ready" && root.get("v").asInt >= 1
    }.getOrDefault(false)

    /** The `state_coming` for [frame] (an encoded state frame), or null if it is not one. */
    fun announce(frame: ByteArray): String? {
        val parsed = runCatching { StateFrame.decode(frame) }.getOrNull() ?: return null
        val root = JsonObject()
        root.addProperty("key", parsed.key)
        if (parsed.mime != null) root.addProperty("mime", parsed.mime) else root.add("mime", null)
        root.addProperty("phase", "sending")
        root.addProperty("type", "state_coming")
        root.addProperty("v", VERSION)
        root.add("ver", JsonArray().apply {
            add(parsed.version.wallMs)
            add(parsed.version.counter)
            add(parsed.version.author)
        })
        root.addProperty("wire_bytes", frame.size)
        return root.toString()
    }
}
