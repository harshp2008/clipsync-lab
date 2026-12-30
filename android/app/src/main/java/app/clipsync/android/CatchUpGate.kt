package app.clipsync.android

import android.content.Intent

/**
 * When to do the one clipboard read after the helper (re)attaches. Android gives nobody the
 * clipboard while the phone is locked, not even the shell-uid helper (seen on the A55,
 * 2026-12-07), so an attach while locked has to read at the next unlock instead.
 */
class CatchUpGate {
    private var waiting = false

    /** A helper attached. True: read now. */
    fun attached(deviceLocked: Boolean): Boolean {
        waiting = deviceLocked
        return !deviceLocked
    }

    /**
     * A broadcast reached the unlock receiver. True: read now (once per attach). The receiver is
     * exported, so only the system's unlock action counts; anything else is ignored and leaves
     * the pending read in place.
     */
    fun onBroadcast(action: String?): Boolean {
        if (action != Intent.ACTION_USER_PRESENT) return false
        return waiting.also { waiting = false }
    }

    /** The helper went away: drop the pending read. */
    fun detached() {
        waiting = false
    }
}
