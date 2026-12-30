package app.clipsync.android.wire

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser

/** What the hub says about delivery; see docs/design/delivery-acks.md. */
sealed class AckEvent {
    object Ready : AckEvent()
    data class Held(val id: StateVersion, val waiting: Set<String>) : AckEvent()
    data class Ack(val id: StateVersion, val from: String) : AckEvent()
}

/** Delivery acks, version 1. A message carries a clip's ID (its state version), never content. */
object Acks {
    const val VERSION = 1
    const val SUB = """{"type":"ack_sub","v":1}"""

    /** The `clip_ack` control message for [version]. */
    fun ack(version: StateVersion): String {
        val root = JsonObject()
        val id = JsonArray()
        id.add(version.wallMs)
        id.add(version.counter)
        id.add(version.author)
        root.add("id", id)
        root.addProperty("type", "clip_ack")
        root.addProperty("v", VERSION)
        return root.toString()
    }

    /** A text frame from the hub, or null if it is not a delivery message we understand. */
    fun parse(text: String): AckEvent? = runCatching { event(JsonParser.parseString(text).asJsonObject) }.getOrNull()

    private fun event(root: JsonObject): AckEvent? {
        val type = root.get("type").asString
        if (type != "ack_ready" && type != "clip_held" && type != "clip_ack") return null
        if (root.get("v").asInt !in 1..VERSION) return null
        if (type == "ack_ready") return AckEvent.Ready
        val raw = root.getAsJsonArray("id")
        if (raw.size() != 3) return null
        val id = StateVersion(raw[0].asLong, raw[1].asLong, raw[2].asString)
        return if (type == "clip_held") {
            AckEvent.Held(id, root.getAsJsonArray("waiting").map { it.asString }.toSet())
        } else {
            AckEvent.Ack(id, root.get("from").asString)
        }
    }
}

/**
 * When to send the latest own clip again, and when to give the link up; port of
 * meshcore.delivery.DeliveryTracker. Not thread safe: the hub client guards it.
 */
class DeliveryTracker(
    private val nowMs: () -> Long,
    private val retryAfterMs: Long = RETRY_AFTER_MS,
    private val ttlMs: Long = TTL_MS,
) {
    enum class Action { RETRANSMIT, RECONNECT }

    /** The clip not yet confirmed by everybody who should, or null. */
    var pending: StateVersion? = null
        private set
    private var created = 0L
    private var wait = retryAfterMs
    private var heldWait = retryAfterMs
    private var heldUntil = 0L
    private var deadline: Long? = null
    private var retried = false
    private var reconnected = false
    private var heard = false
    private var uploading = false
    private var lastQueued = 0L
    private var lastProgress = 0L
    private val acked = HashSet<String>()
    private var waiting: MutableSet<String>? = null

    /** Start tracking a clip this device just sent ([bytes] sets the waits). */
    fun published(version: StateVersion, bytes: Int) {
        cancel()
        pending = version
        created = nowMs()
        // A large image must not be sent again while it is still uploading.
        wait = retryAfterMs + bytes / SLOW_BYTES_PER_MS
        heldWait = retryAfterMs + bytes / HELD_BYTES_PER_MS
    }

    /** The clip is being put on a live connection (call before sending: replies are quick). */
    fun sent(version: StateVersion) {
        if (version != pending) return
        deadline = nowMs() + wait
        heard = false
        uploading = false
        heldUntil = 0L
    }

    /** A new connection: nothing runs until the clip is sent on it. */
    fun connected() {
        deadline = null
        heard = false
        uploading = false
    }

    /** The hub holds the clip and names who still has to confirm it. */
    fun held(version: StateVersion, devices: Set<String>) {
        if (version != pending) return
        heard = true
        val left = (devices - acked).toMutableSet()
        waiting = left
        if (left.isEmpty()) {
            cancel()
            return
        }
        // The hub has it: give the receivers time to download before a resend, because a resend
        // makes the hub forward the whole frame again to everyone still waiting (2026-12-18).
        heldUntil = nowMs() + heldWait
        uploading = false // the hub has all of it
        deadline = deadline?.let { maxOf(it, heldUntil) }
    }

    /** One device confirmed the clip. */
    fun acked(version: StateVersion, device: String) {
        if (version != pending) return
        heard = true
        acked.add(device)
        val left = waiting ?: return
        left.remove(device)
        if (left.isEmpty()) cancel()
    }

    /** A newer clip from somewhere else is the group's value now. */
    fun superseded(version: StateVersion) {
        val current = pending ?: return
        if (version > current) cancel()
    }

    /** Stop tracking the current clip. */
    fun cancel() {
        pending = null
        deadline = null
        retried = false
        reconnected = false
        heard = false
        uploading = false
        acked.clear()
        waiting = null
        heldUntil = 0L
    }

    /** Milliseconds until [tick] has something to say, or null while no timer runs. */
    fun dueInMs(): Long? = deadline?.let { maxOf(0, it - nowMs()) }

    /**
     * [queuedBytes]: what the socket has not sent yet (OkHttp's queueSize). While the clip is still
     * leaving, the hub cannot have answered, so nothing is resent and the link is not given up
     * unless the upload stops moving for [STALL_MS]; the wait starts again once it has left
     * (2026-12-18: a 2 MB image over a slow uplink was resent after 4.7 s and the link dropped
     * after 9.4 s, every time).
     */
    fun tick(queuedBytes: Long = 0): Action? {
        if (pending == null) return null
        val now = nowMs()
        if (now - created >= ttlMs) {
            cancel()
            return null
        }
        val due = deadline ?: return null
        if (now < due) return null
        if (queuedBytes > 0) {
            if (!uploading || queuedBytes < lastQueued) lastProgress = now
            uploading = true
            lastQueued = queuedBytes
            if (now - lastProgress >= STALL_MS) {
                deadline = null
                uploading = false
                return Action.RECONNECT
            }
            deadline = now + UPLOAD_POLL_MS
            return null
        }
        if (uploading) {
            // It has just left: give the hub its usual time to answer from now.
            uploading = false
            deadline = maxOf(now + retryAfterMs, heldUntil)
            return null
        }
        deadline = null
        if (!retried) {
            retried = true
            return Action.RETRANSMIT
        }
        if (!heard && !reconnected) {
            reconnected = true
            return Action.RECONNECT
        }
        return null
    }

    companion object {
        const val RETRY_AFTER_MS = 2_000L
        const val TTL_MS = 600_000L
        private const val SLOW_BYTES_PER_MS = 1_000L
        /** Receivers download through the hub at about 1 MB/s shared; allow a quarter of that. */
        private const val HELD_BYTES_PER_MS = 250L
        /** How often a clip that is still uploading is looked at again. */
        const val UPLOAD_POLL_MS = 1_000L
        /** An upload that has not moved for this long is on a dead link. */
        const val STALL_MS = 20_000L
    }
}
