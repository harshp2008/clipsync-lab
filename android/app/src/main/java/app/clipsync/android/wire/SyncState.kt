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

/** A clip from the hub that won. [payload] is null when there is nothing to write. */
class Incoming(val version: StateVersion, val payload: ClipPayload?, val hash: String? = null)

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
    private var ownPayload: ClipPayload? = null
    private var briefHash: String? = null
    private var briefUntil = 0L
    private var lastLocalHash: String? = null
    /** Content hash of a received image to the hash of what the clipboard holds for it ([storedAs]). */
    private val readBack = LinkedHashMap<String, String>()
    /** Keyboard re-posts of a written image ([isKeyboardRepost]) to the hash it stood for. */
    private val reposts = LinkedHashMap<String, String>()
    private var repostUntil = 0L
    /** Pixel size of the image clipsync last wrote, when its header could be read ([ImageSize]). */
    private var writtenSize: ImageSize? = null
    /** Content hashes other devices announced, to when ([announced]). */
    private val announces = LinkedHashMap<String, Long>()
    /**
     * The last value seen on, or written to, the phone clipboard. Unlike [lastLocalHash] it is
     * kept when watching stops, so the read after a gap can tell whether something was copied.
     */
    private var lastKnownHash: String? = null
    private var knownChanges = 0L
    private var sentSeq = 0L
    private val lastSeq = HashMap<String, Long>()
    private val seenIds = LinkedHashSet<String>()
    private val confirmedVersions = LinkedHashSet<StateVersion>()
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
        know(UNSENT)
    }

    /** Take this before asking the helper for the current clip, and hand it to [onCatchUp]. */
    @Synchronized
    fun catchUpMark(): Long = knownChanges

    /**
     * The clipboard as read once, right after the helper (re)attached. Returns the frame to send
     * if it was copied while nobody was watching, or null. Nothing is sent when:
     *  * a newer value was seen or written since [mark], so this read is stale;
     *  * nothing is known from before (app start): a clip of unknown age must not replace the
     *    other devices' clipboards, so it only becomes the known value;
     *  * it is the value we already knew.
     */
    @Synchronized
    fun onCatchUp(payload: ClipPayload, mark: Long): ByteArray? {
        if (mark != knownChanges) return null
        val hash = payload.contentHash()
        if (lastKnownHash == null || hash == lastKnownHash) {
            lastLocalHash = hash
            know(hash)
            return null
        }
        return onLocalCopy(payload)
    }

    /**
     * [isSameImage] for the catch-up read, against the value known before the gap. A match means
     * the clipboard still holds it.
     */
    @Synchronized
    fun isKnownImage(mime: String, bytes: ByteArray): Boolean {
        val hash = runCatching { ClipPayload.image(bytes, mime).contentHash() }.getOrNull() ?: return false
        if (hash != lastKnownHash) return false
        lastLocalHash = hash
        return true
    }

    /**
     * Whether image bytes read from the clipboard are the last value, unchanged. Asked before
     * any conversion: a GIF or WebP we wrote would otherwise go back as a PNG (B20).
     */
    @Synchronized
    fun isSameImage(mime: String, bytes: ByteArray): Boolean {
        val hash = runCatching { ClipPayload.image(bytes, mime).contentHash() }.getOrNull() ?: return false
        return isCurrent(hash) || wasBrief(hash)
    }

    /**
     * The clipboard's value as last seen or written. With Always PNG / Always JPEG the clipboard
     * holds a converted copy ([storedAs]); the original bytes count too, because another app can
     * put them back (2026-12-18: Samsung's clipboard sync brings the tablet's copy, which is the
     * original, onto the phone). Also a keyboard re-post already judged as one ([isKeyboardRepost]).
     */
    private fun isCurrent(hash: String): Boolean {
        val current = lastLocalHash ?: return false
        return hash == current || readBack[hash] == current || reposts[hash] == current
    }

    /**
     * An image that the keyboard's clipboard provider put on the clipboard (Samsung Keyboard
     * re-posts every clip, and Samsung's clipboard sync brings other Samsung devices' copies the
     * same way) shortly after clipsync wrote a clip from the group. It is that clip coming back,
     * maybe as another device's converted copy, so it is not sent: otherwise the group gets the
     * same picture again in another format (2026-12-18 echo test, Always PNG). Remembered, so a
     * later repeat of it is not sent either.
     */
    @Synchronized
    fun isKeyboardRepost(mime: String, bytes: ByteArray): Boolean {
        val hash = runCatching { ClipPayload.image(bytes, mime).contentHash() }.getOrNull() ?: return false
        // Announced by another device: Samsung's sync brought its copy here before the hub did.
        if (wasAnnounced(hash)) return true
        if (nowMs() >= repostUntil) return false
        val current = lastLocalHash ?: return false
        // A different picture (say, an older one picked from the keyboard's history) is the
        // user's copy, not ours coming back. Only judged when both sizes can be read (review S4).
        val written = writtenSize
        val seen = ImageSize.of(bytes)
        if (written != null && seen != null && !written.sameAs(seen)) return false
        reposts[hash] = current
        if (reposts.size > 8) reposts.remove(reposts.keys.first())
        return true
    }

    /** Another device said it is sending the image with content hash [hash] (an announce). */
    @Synchronized
    fun announced(hash: String) {
        announces[hash] = nowMs()
        if (announces.size > 16) announces.remove(announces.keys.first())
    }

    private fun wasAnnounced(hash: String) = announces[hash]?.let { nowMs() - it < ANNOUNCED_MS } == true

    /**
     * Whether another device just announced these image bytes. Asked again after an image from
     * the keyboard was shrunk to fit: Samsung's sync brings the sender's original (say 16 MB), and
     * shrinking it here gives the same bytes the sender announced (B60, fix run 2026-12-18).
     */
    @Synchronized
    fun wasAnnouncedImage(mime: String, bytes: ByteArray): Boolean {
        val hash = runCatching { ClipPayload.image(bytes, mime).contentHash() }.getOrNull() ?: return false
        return wasAnnounced(hash)
    }

    /** Whether the image with content hash [hash] is what this device's clipboard holds now. */
    @Synchronized
    fun isCurrentImage(hash: String): Boolean = isCurrent(hash)

    /** A clip copied on the phone. Returns the frame to send, or null if nothing is new. */
    @Synchronized
    fun onLocalCopy(payload: ClipPayload): ByteArray? {
        val hash = payload.contentHash()
        if (isCurrent(hash)) return null // unchanged, or the echo of what we just set
        if (wasBrief(hash)) return null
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
        val frame = StateFrame(KEY, next, cipher.encrypt(plain), payload.mime).encode()
        version = next
        ownFrame = frame
        ownPayload = payload
        lastLocalHash = hash
        know(hash)
        remember(message.msgId)
        return frame
    }

    /** [receive] for a caller that writes the clip at once. */
    @Synchronized
    fun onFrame(raw: ByteArray): ClipPayload? = receive(raw)?.payload?.also { wrote(it) }

    /** [payload] from the hub (or our own copy put back) is on the phone clipboard now. */
    @Synchronized
    fun wrote(payload: ClipPayload) {
        val hash = readBackHash(payload)
        lastLocalHash = hash
        know(hash)
        if (payload.kind == "image") {
            repostUntil = nowMs() + REPOST_MS
            writtenSize = ImageSize.of(payload.body)
        }
    }

    /** Our own copy, if it is newer than [version]: then it, not that clip, is the clipboard's value. */
    @Synchronized
    fun localCopyAfter(version: StateVersion): ClipPayload? {
        val current = this.version ?: return null
        return if (current.author == deviceId && current > version) ownPayload else null
    }

    /**
     * [payload] is about to be on the clipboard only for a moment (our newer copy goes back over
     * it). The helper may still report it; that report must not be sent as a new copy.
     */
    @Synchronized
    fun writingBriefly(payload: ClipPayload) {
        briefHash = readBackHash(payload)
        briefUntil = nowMs() + BRIEF_MS
    }

    private fun wasBrief(hash: String) =
        nowMs() < briefUntil && briefHash != null && (hash == briefHash || readBack[hash] == briefHash)

    /**
     * [original] went on the clipboard as [stored] (2026-12-18: converted by Always PNG / Always
     * JPEG, or with the type the bytes say). Call it before [wrote], so the helper's report of
     * [stored] is known as our own write and not sent back.
     */
    @Synchronized
    fun storedAs(original: ClipPayload, stored: ClipPayload) {
        val from = original.contentHash()
        val to = stored.contentHash()
        if (from == to) return
        readBack[from] = to
        if (readBack.size > 16) readBack.remove(readBack.keys.first())
        if (briefHash == from) briefHash = to
    }

    /** We told the author that [version] was applied; if it is sent again, we say so again. */
    @Synchronized
    fun confirmed(version: StateVersion) {
        confirmedVersions.add(version)
        if (confirmedVersions.size > 32) confirmedVersions.remove(confirmedVersions.first())
    }

    /** The newest version seen or published. */
    @Synchronized
    fun currentVersion(): StateVersion? = version

    /**
     * A frame from the hub, judged by last-writer-wins but not yet on the clipboard ([wrote]
     * says when it is). Null: not for the clipboard (older, our own, a duplicate, or invalid).
     * A confirmed clip sent again comes back with no payload, to be confirmed again.
     */
    @Synchronized
    fun receive(raw: ByteArray): Incoming? {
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
        if (current != null && frame.version <= current) {
            return if (frame.version in confirmedVersions) Incoming(frame.version, null) else null
        }
        version = frame.version
        ownFrame = null // somebody newer than our queued copy: drop it
        ownPayload = null
        if (message.origin == deviceId) return null
        val previous = lastSeq[message.origin]
        if (previous != null && message.seq <= previous) return null
        lastSeq[message.origin] = message.seq
        if (!remember(message.msgId)) return null
        val hash = readBackHash(message.payload)
        if (watched && hash == lastLocalHash) return Incoming(frame.version, null, message.payload.contentHash())
        return Incoming(frame.version, message.payload, message.payload.contentHash())
    }

    private fun know(hash: String) {
        lastKnownHash = hash
        knownChanges++
    }

    /** Our latest copy, to send again after a reconnect (the hub rejects other authors). */
    @Synchronized
    fun pendingFrame(): ByteArray? = ownFrame

    /** The phone writes every text type as plain text, so that is what will be read back. */
    private fun readBackHash(payload: ClipPayload): String =
        if (payload.kind == "text") ClipPayload.of("text", "text/plain", payload.body).contentHash()
        else payload.contentHash().let { readBack[it] ?: it }

    private fun remember(id: String): Boolean {
        val added = seenIds.add(id)
        if (seenIds.size > 512) seenIds.remove(seenIds.first())
        return added
    }

    companion object {
        const val KEY = "clipboard"
        private const val BRIEF_MS = 5_000L
        /** Seen 0.4 to 2 s after a write on the A55 and Tab S9 FE (2026-12-18); 5 s leaves room. */
        private const val REPOST_MS = 5_000L
        /** An announced image can take a minute to upload from a phone (2026-12-18 timings). */
        private const val ANNOUNCED_MS = 120_000L
        /** The clipboard holds something we do not sync; never equal to a content hash. */
        private const val UNSENT = "unsent"
    }
}
