package app.clipsync.android

import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Incoming
import app.clipsync.android.wire.StateVersion
import app.clipsync.android.wire.SyncState

/**
 * Read before overwrite. While the helper is gone, or back but its one catch-up read has not
 * answered, a clip from another device is held, so a copy made in the gap is read (and sent)
 * before it is overwritten. See docs/design/delivery-acks.md section 3. No Android types.
 *
 * Not held: while the device is locked (a read returns nothing), and before any helper has been
 * there since the service started (there is nothing to compare a read with). A hold ends after
 * [HOLD_MS] at the latest.
 *
 * [write] puts a clip on the clipboard and says whether it did; [applied] reports a clip from the
 * hub that has been on the clipboard (or that was there already).
 */
class InboundClips(
    private val state: SyncState,
    private val write: (ClipPayload) -> Boolean,
    private val locked: () -> Boolean,
    private val startTimer: (Long) -> Unit,
    private val applied: (StateVersion) -> Unit = {},
    private val pause: () -> Unit = {},
    private val log: (String) -> Unit = {},
) {
    private var everAttached = false
    private var current = false
    private var generation = 0
    private var held: Incoming? = null

    /** A helper attached. Hand the result to [readDone] when its catch-up read answers. */
    @Synchronized
    fun helperAttached(): Int {
        everAttached = true
        current = false
        return ++generation
    }

    /** The helper detached: hold new clips again until the next catch-up read. */
    @Synchronized
    fun helperGone() {
        current = false
        generation++
    }

    /** A clip from the hub: apply it now, or hold it until the helper has read the clipboard. */
    @Synchronized
    fun received(clip: Incoming) {
        if (clip.payload == null) {
            // A newer value is there already: an older held clip must not replace it.
            if (held?.let { it.version < clip.version } == true) held = null
            applied(clip.version) // the clipboard already holds it
            return
        }
        if (current || !everAttached || locked()) {
            held = null
            apply(clip)
            return
        }
        if (held == null) startTimer(HOLD_MS)
        held = clip
        log("incoming clip held until the helper has read the clipboard")
    }

    /** The catch-up read of [attach] answered, and what it found has been sent. */
    @Synchronized
    fun readDone(attach: Int) {
        if (attach != generation) return // that helper is gone again
        current = true
        release("after the read")
    }

    /** The timer of [startTimer] ran out. */
    @Synchronized
    fun expired() = release("no read in time")

    private fun release(why: String) {
        val clip = held ?: return
        held = null
        log("held clip applied: $why")
        apply(clip)
    }

    private fun apply(clip: Incoming) {
        val payload = clip.payload ?: return
        // Last writer wins: a copy of ours that is newer than this clip stays on the clipboard. The
        // clip is still written first, so it is not lost (clipboard history).
        val mine = state.localCopyAfter(clip.version)
        if (mine != null) state.writingBriefly(payload)
        if (!write(payload)) return
        state.wrote(payload)
        if (mine != null) {
            pause()
            if (write(mine)) {
                state.wrote(mine)
                log("the newer local copy is back on the clipboard")
            }
        }
        applied(clip.version)
    }

    companion object {
        const val HOLD_MS = 5_000L
    }
}
