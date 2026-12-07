package app.clipsync.android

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

    /** The phone was unlocked. True: read now (once per attach). */
    fun unlocked(): Boolean = waiting.also { waiting = false }

    fun detached() {
        waiting = false
    }
}
