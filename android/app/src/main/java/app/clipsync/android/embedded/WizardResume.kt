package app.clipsync.android.embedded

/** The wizard's steps, in order. Shared by the wizard screen and the resume logic. */
enum class WizardStep(val title: String) {
    WELCOME("Phone to laptop, by itself"),
    NOTIFY_WHY("Why clipsync asks: notifications"),
    BATTERY_WHY("Why clipsync asks: battery"),
    DEVELOPER("Developer options"),
    WIFI("Wi-Fi"),
    PAIR_WHY("Why clipsync asks: Wireless debugging"),
    PAIRING("Pair with this phone"),
    STARTING("Start the helper"),
    DONE("All set"),
}

/** What is true right now, read live (never a saved flag). */
data class WizardFacts(
    val notificationsOk: Boolean,
    val developerOptions: Boolean,
    val usbDebugging: Boolean,
    val wifi: Boolean,
    val paired: Boolean,
    val helperRunning: Boolean,
)

/**
 * Where the wizard opens. The saved step only says how far the user got through the steps that
 * have no requirement of their own (welcome, the two "why we ask" pages, battery which can be
 * skipped). Every step that has a requirement is judged from the live facts, so a step whose
 * requirement is already met is skipped and one that is no longer met is shown again.
 */
object WizardResume {
    /** The first setup step that is not done, so the wizard resumes there. */
    fun firstUndone(savedStep: Int, f: WizardFacts): WizardStep {
        fun passed(s: WizardStep) = savedStep > s.ordinal
        for (s in WizardStep.values()) {
            val done = when (s) {
                WizardStep.WELCOME -> passed(s) || f.paired || f.helperRunning
                WizardStep.NOTIFY_WHY -> f.notificationsOk
                WizardStep.BATTERY_WHY -> passed(s) || f.paired || f.helperRunning // asked, or skipped by choice
                WizardStep.DEVELOPER -> f.developerOptions && f.usbDebugging
                WizardStep.WIFI -> f.wifi || f.helperRunning
                WizardStep.PAIR_WHY -> f.paired || passed(s)
                WizardStep.PAIRING -> f.paired
                WizardStep.STARTING -> f.helperRunning
                WizardStep.DONE -> false
            }
            if (!done) return s
        }
        return WizardStep.DONE
    }
}

/** What the main screen shows for the helper (text only; no styling here). */
data class HelperMainUi(val status: String, val showSetupButton: Boolean)

/** Decides the helper line on the main screen from the helper's state. */
object HelperMainScreen {
    /**
     * [setupDone] only decides whether a first-time "Set up" button exists; "Re-run setup" always
     * lives under settings. Nothing about starting or setting up is shown while the helper runs.
     */
    fun ui(useShizuku: Boolean, state: HelperState, failure: HelperFailure?, setupDone: Boolean): HelperMainUi = when {
        useShizuku -> HelperMainUi("Using the old Shizuku app (start it after each reboot).", false)
        state == HelperState.Running -> HelperMainUi("Helper running", false)
        else -> HelperMainUi(
            "Built-in helper: ${DownReason.of(state, failure).text}" + (failure?.sentence?.let { " - $it" } ?: ""),
            !setupDone,
        )
    }
}
