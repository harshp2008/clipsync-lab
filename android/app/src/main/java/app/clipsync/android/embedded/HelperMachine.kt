package app.clipsync.android.embedded

/** Life-cycle states of the embedded helper (docs/design/embedded-helper.md section 6). */
enum class HelperState {
    NotSetUp,
    NeedsDeveloperOptions,
    NeedsWirelessDebugging,
    NeedsWifi,
    NeedsPairing,
    Pairing,
    Starting,
    Running,
    Died,
    Unsupported,
}

/** What the manager must do next. */
sealed class HelperAction {
    object None : HelperAction() { override fun toString() = "None" }
    /** Write adb_wifi_enabled=1 (we hold WRITE_SECURE_SETTINGS), then launch. */
    object EnableWirelessDebugging : HelperAction() { override fun toString() = "EnableWirelessDebugging" }
    /** Find the connect port, connect, run the launch command, wait for the binder. */
    object Launch : HelperAction() { override fun toString() = "Launch" }
    data class RetryIn(val ms: Long) : HelperAction()
}

/** One snapshot of everything the decision depends on. All Booleans are "seen now". */
data class HelperFacts(
    val sdk: Int,
    val setupDone: Boolean,
    val developerOptions: Boolean,
    /** USB debugging (adb_enabled): adbd only runs while it is on. */
    val usbDebugging: Boolean,
    val wifi: Boolean,
    /** null when the setting cannot be read. */
    val wirelessDebugging: Boolean?,
    val canWriteSecureSettings: Boolean,
    val paired: Boolean,
    val helperAlive: Boolean,
    val pairingInProgress: Boolean = false,
    val launchInProgress: Boolean = false,
)

/** The helper's next state, what to do now, and why it failed if it did. */
data class HelperDecision(val state: HelperState, val action: HelperAction, val failure: HelperFailure? = null)

/** Why a launch attempt failed (from the adb client and the manager). */
enum class LaunchError { PORT_NOT_FOUND, NOT_LISTENING, NOT_AUTHORIZED, CLOSED_AFTER_TLS, REFUSED, HELPER_DID_NOT_ATTACH, LAUNCH_NOT_CONFIRMED, WIRELESS_DEBUGGING_SWITCHED_OFF }

/**
 * The pure decision logic. The Android side ([HelperManager]) gathers [HelperFacts], asks here
 * what to do, does it, and reports the outcome. Unit-tested without a phone.
 */
class HelperMachine(
    private val backoffSeconds: List<Int> = listOf(2, 4, 8, 15, 30, 60),
    private val clock: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private var failures = 0
    /** Bare closes in a row, and when the first of them happened. */
    private var closes = 0
    private var firstCloseAt = 0L

    val attempts: Int get() = failures

    /** The next state and action for these facts. */
    fun evaluate(f: HelperFacts): HelperDecision {
        if (f.sdk < MIN_SDK) return HelperDecision(HelperState.Unsupported, HelperAction.None, HelperFailure.UNSUPPORTED)
        if (f.helperAlive) {
            failures = 0
            return HelperDecision(HelperState.Running, HelperAction.None)
        }
        if (f.pairingInProgress) return HelperDecision(HelperState.Pairing, HelperAction.None)
        if (f.launchInProgress) return HelperDecision(HelperState.Starting, HelperAction.None)
        if (!f.setupDone && !f.paired) return HelperDecision(HelperState.NotSetUp, HelperAction.None)
        if (!f.developerOptions || !f.usbDebugging) {
            return HelperDecision(HelperState.NeedsDeveloperOptions, HelperAction.None, HelperFailure.DEVELOPER_OPTIONS_OFF)
        }
        if (!f.wifi) {
            val failure = if (f.setupDone) HelperFailure.NO_WIFI else HelperFailure.WIFI_OFF
            return HelperDecision(HelperState.NeedsWifi, HelperAction.None, failure)
        }
        if (!f.paired) {
            return if (f.wirelessDebugging == false) {
                HelperDecision(HelperState.NeedsWirelessDebugging, HelperAction.None, HelperFailure.WIRELESS_DEBUGGING_OFF)
            } else {
                HelperDecision(HelperState.NeedsPairing, HelperAction.None)
            }
        }
        if (f.wirelessDebugging == false) {
            return if (f.canWriteSecureSettings) {
                HelperDecision(HelperState.Starting, HelperAction.EnableWirelessDebugging)
            } else {
                HelperDecision(HelperState.NeedsWirelessDebugging, HelperAction.None, HelperFailure.SECURE_SETTINGS_MISSING)
            }
        }
        return HelperDecision(HelperState.Starting, HelperAction.Launch)
    }

    /**
     * The helper was running and its binder died. A paired phone goes to Starting and retries after
     * a growing delay; it never goes back to pairing (only a real authentication failure does, see
     * [launchFailed]).
     */
    fun helperDied(): HelperDecision = HelperDecision(HelperState.Starting, HelperAction.RetryIn(nextDelayMs()), HelperFailure.HELPER_DIED)

    /** adbd accepted us, or the phone was paired again: earlier bare closes no longer count. */
    fun connected() {
        closes = 0
    }

    /** A bare close is retried; [CLOSES_TO_REPAIR] in a row spanning [CLOSE_WINDOW_MS] mean pair again. */
    private fun closedAfterTls(): HelperDecision {
        val now = clock()
        if (closes++ == 0) firstCloseAt = now
        val left = CLOSE_WINDOW_MS - (now - firstCloseAt)
        if (closes >= CLOSES_TO_REPAIR && left <= 0) {
            closes = 0
            return HelperDecision(HelperState.NeedsPairing, HelperAction.None, HelperFailure.AUTH_REVOKED)
        }
        val delay = if (closes == 1) FIRST_CLOSE_RETRY_MS else maxOf(left, FIRST_CLOSE_RETRY_MS)
        return HelperDecision(HelperState.Starting, HelperAction.RetryIn(delay), HelperFailure.ADBD_REFUSED)
    }

    /** The state and action after a failed launch. */
    fun launchFailed(error: LaunchError): HelperDecision {
        if (error != LaunchError.CLOSED_AFTER_TLS) closes = 0 // no longer "in a row"
        return decide(error)
    }

    private fun decide(error: LaunchError): HelperDecision = when (error) {
        LaunchError.CLOSED_AFTER_TLS -> closedAfterTls()
        LaunchError.NOT_AUTHORIZED ->
            HelperDecision(HelperState.NeedsPairing, HelperAction.None, HelperFailure.AUTH_REVOKED)
        LaunchError.WIRELESS_DEBUGGING_SWITCHED_OFF ->
            // We switched it on and Android switched it off again: a network it does not trust yet.
            HelperDecision(HelperState.NeedsWirelessDebugging, HelperAction.None, HelperFailure.NETWORK_NOT_TRUSTED)
        LaunchError.PORT_NOT_FOUND, LaunchError.NOT_LISTENING ->
            HelperDecision(HelperState.Starting, HelperAction.RetryIn(nextDelayMs()), HelperFailure.WIRELESS_DEBUGGING_UNREACHABLE)
        LaunchError.REFUSED ->
            HelperDecision(HelperState.Starting, HelperAction.RetryIn(nextDelayMs()), HelperFailure.ADBD_REFUSED)
        LaunchError.HELPER_DID_NOT_ATTACH, LaunchError.LAUNCH_NOT_CONFIRMED ->
            HelperDecision(HelperState.Starting, HelperAction.RetryIn(nextDelayMs()), HelperFailure.HELPER_DIED)
    }

    /** Something changed for the better (Wi-Fi came, user pressed retry): start with short delays again. */
    fun resetBackoff() {
        failures = 0
    }

    private fun nextDelayMs(): Long = backoffSeconds[minOf(failures++, backoffSeconds.lastIndex)] * 1000L

    companion object {
        /** Wireless debugging exists from Android 11. */
        const val MIN_SDK = 30
        const val CLOSES_TO_REPAIR = 3
        const val CLOSE_WINDOW_MS = 60_000L
        private const val FIRST_CLOSE_RETRY_MS = 15_000L
    }
}
