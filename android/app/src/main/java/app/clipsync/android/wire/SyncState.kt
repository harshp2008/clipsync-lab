package app.clipsync.android.wire

import java.util.UUID

/** Hybrid logical clock; port of meshcore.coordination.HLC. */
class Hlc(private val deviceId: String, private val nowMs: () -> Long) {
    private var floorWall = 0L
    private var floorCounter = 0L
    private var lastWall = 0L
    private var lastCounter = 0L
    private var ownWall: Long? = null

    fun publish(): StateVersion {
        val now = nowMs()
        val own = ownWall
        if (own != null && own > now + Limits.MAX_CLOCK_AHEAD_MS) {
            lastWall = floorWall
            lastCounter = floorCounter
        }
        val wall = maxOf(now, lastWall)
        lastCounter = if (wall == lastWall) lastCounter + 1 else 0
        lastWall = wall
        ownWall = wall
        return StateVersion(wall, lastCounter, deviceId)
    }

    fun accept(version: StateVersion) {
        if (newer(version.wallMs, version.counter, floorWall, floorCounter)) {
            floorWall = version.wallMs
            floorCounter = version.counter
        }
        if (newer(floorWall, floorCounter, lastWall, lastCounter)) {
            lastWall = floorWall
            lastCounter = floorCounter
        }
    }

    private fun newer(wall: Long, counter: Long, thanWall: Long, thanCounter: Long) =
        wall > thanWall || (wall == thanWall && counter > thanCounter)
}

/**
 * The phone's half of the clipboard register: loop prevention, last-writer-wins and a
 * one-slot offline queue. No Android types, so it is unit tested on the JVM.
 */
class SyncState(
    private val deviceId: String,
    private val cipher: Fernet,
    private val nowMs: () -> Long = System::currentTimeMillis,
) {
    private val hlc = Hlc(deviceId, nowMs)
    private var version: StateVersion? = null
    private var ownFrame: ByteArray? = null
    private var lastLocalHash: String? = null
    private var sentSeq = 0L
    private val lastSeq = HashMap<String, Long>()
    private val seenIds = LinkedHashSet<String>()
    private var watched = false

    /**
     * Whether something reports the phone clipboard's changes to [onLocalCopy] (the Shizuku
     * helper). Only then does the phone know that it still holds the last value it saw, and
     * may skip writing an equal one (B25). When watching starts again, what changed in the
     * meantime is unknown.
     */
    @Synchronized
    fun setWatched(now: Boolean) {
        if (now && !watched) lastLocalHash = null
        watched = now
    }

    /** The clipboard changed to something that is not sent, so it no longer holds that value. */
    @Synchronized
    fun onUnsentChange() {
        lastLocalHash = null
    }

    /**
     * Whether image bytes read from the clipboard are the last value, unchanged. Asked before
     * any conversion: a GIF or WebP we wrote would otherwise go back as a PNG (B20).
     */
    @Synchronized
    fun isSameImage(mime: String, bytes: ByteArray): Boolean =
        runCatching { ClipPayload.image(bytes, mime).contentHash() }.getOrNull() == lastLocalHash &&
            lastLocalHash != null

    /** A clip copied on the phone. Returns the frame to send, or null if nothing is new. */
    @Synchronized
    fun onLocalCopy(payload: ClipPayload): ByteArray? {
        val hash = payload.contentHash()
        if (hash == lastLocalHash) return null // unchanged, or the echo of what we just set
        if (payload.kind == "image" && payload.body.size > Limits.MAX_IMAGE_BYTES) return null
        // Receivers drop a seq that is not higher than the last one from this device,
        // and the tiles and the service count separately: follow the clock.
        sentSeq = maxOf(nowMs(), sentSeq + 1)
        val message = ClipMessage(
            origin = deviceId,
            seq = sentSeq,
            msgId = UUID.randomUUID().toString().replace("-", ""),
            createdAt = nowMs() / 1000.0,
            payload = payload,
        )
        val plain = message.encode()
        if (plain.size > Limits.MAX_STATE_PAYLOAD_BYTES) return null
        val next = hlc.publish()
        val frame = StateFrame(KEY, next, cipher.encrypt(plain)).encode()
        version = next
        ownFrame = frame
        lastLocalHash = hash
        remember(message.msgId)
        return frame
    }

    /** A frame from the hub. Returns the payload to put on the phone clipboard, or null. */
    @Synchronized
    fun onFrame(raw: ByteArray): ClipPayload? {
        val frame: StateFrame
        val message: ClipMessage
        try {
            frame = StateFrame.decode(raw)
            if (frame.key != KEY || frame.version.wallMs > nowMs() + Limits.MAX_CLOCK_AHEAD_MS) return null
            message = ClipMessage.decode(cipher.decrypt(frame.body))
        } catch (e: WireException) {
            return null
        } catch (e: FernetException) {
            return null
        }
        hlc.accept(frame.version)
        val current = version
        if (current != null && frame.version <= current) return null
        version = frame.version
        ownFrame = null // somebody newer than our queued copy: drop it
        if (message.origin == deviceId) return null
        val previous = lastSeq[message.origin]
        if (previous != null && message.seq <= previous) return null
        lastSeq[message.origin] = message.seq
        if (!remember(message.msgId)) return null
        val hash = readBackHash(message.payload)
        if (watched && hash == lastLocalHash) return null
        lastLocalHash = hash
        return message.payload
    }

    /** Our latest copy, to send again after a reconnect (the hub rejects other authors). */
    @Synchronized
    fun pendingFrame(): ByteArray? = ownFrame

    /** The phone writes every text type as plain text, so that is what will be read back. */
    private fun readBackHash(payload: ClipPayload): String =
        if (payload.kind == "text") ClipPayload.of("text", "text/plain", payload.body).contentHash()
        else payload.contentHash()

    private fun remember(id: String): Boolean {
        val added = seenIds.add(id)
        if (seenIds.size > 512) seenIds.remove(seenIds.first())
        return added
    }

    companion object {
        const val KEY = "clipboard"
    }
}
