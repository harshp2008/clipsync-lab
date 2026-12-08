package app.clipsync.android.embedded

/** Why there is no helper, in the words the user sees. Pure; used by the status line and notification. */
enum class DownReason(val text: String) {
    RESTARTING_ADB("restarting (adb restarted)"),
    RESTARTING("restarting the helper"),
    WAITING_WIFI("waiting for Wi-Fi"),
    SETUP_NEEDED("setup needed"),
    ;

    companion object {
        fun of(state: HelperState, failure: HelperFailure?): DownReason = when (state) {
            HelperState.NeedsWifi -> WAITING_WIFI
            HelperState.Starting, HelperState.Died, HelperState.Running ->
                if (state == HelperState.Died || failure == HelperFailure.HELPER_DIED) RESTARTING_ADB else RESTARTING
            HelperState.NotSetUp, HelperState.NeedsDeveloperOptions, HelperState.NeedsWirelessDebugging,
            HelperState.NeedsPairing, HelperState.Pairing, HelperState.Unsupported,
            -> SETUP_NEEDED
        }
    }
}

/** Says "paused" only once the helper has been gone for [delayMs], so a normal restart never shows it. */
class PauseGate(private val delayMs: Long = DELAY_MS, private val clock: () -> Long) {
    private var downSince: Long? = null

    /** null: the helper is up. 0: show paused. Otherwise: look again after this many ms. */
    fun update(helperUp: Boolean): Long? {
        if (helperUp) {
            downSince = null
            return null
        }
        val since = downSince ?: clock().also { downSince = it }
        return maxOf(0L, delayMs - (clock() - since))
    }

    companion object {
        const val DELAY_MS = 15_000L
    }
}

/** The persistent notification's two lines. Never holds clip content. */
data class StatusLines(val title: String, val text: String) {
    companion object {
        /** [pausedReason] is null while the helper is up or has only just gone. */
        fun of(pausedReason: String?, hubStatus: String): StatusLines =
            if (pausedReason == null) {
                StatusLines("clipsync running", "Hub: $hubStatus")
            } else {
                StatusLines("Paused: $pausedReason", "Tap Send now to send the current clipboard.")
            }
    }
}
