package app.clipsync.android.embedded

import org.junit.Assert.assertEquals
import org.junit.Test

class WizardResumeTest {
    private val nothing = WizardFacts(
        notificationsOk = false, developerOptions = false, usbDebugging = false, wifi = false, paired = false, helperRunning = false,
    )

    /** What is true once the user has finished [upTo] (inclusive) with a real requirement, in order. */
    private fun factsAfter(upTo: WizardStep): WizardFacts {
        var f = nothing
        if (upTo.ordinal >= WizardStep.NOTIFY_WHY.ordinal) f = f.copy(notificationsOk = true)
        if (upTo.ordinal >= WizardStep.DEVELOPER.ordinal) f = f.copy(developerOptions = true, usbDebugging = true)
        if (upTo.ordinal >= WizardStep.WIFI.ordinal) f = f.copy(wifi = true)
        if (upTo.ordinal >= WizardStep.PAIRING.ordinal) f = f.copy(paired = true)
        if (upTo.ordinal >= WizardStep.STARTING.ordinal) f = f.copy(helperRunning = true)
        return f
    }

    @Test
    fun killAtEveryStepResumesAtTheFirstStepNotDone() {
        // Simulate: the user was ON step s (saved = s) with everything before it really done, then the app was killed.
        for (s in WizardStep.values()) {
            val before = WizardStep.values().getOrNull(s.ordinal - 1)
            val facts = if (before == null) nothing else factsAfter(before)
            assertEquals("killed on ${s.name}", s, WizardResume.firstUndone(s.ordinal, facts))
        }
    }

    @Test
    fun aFreshInstallStartsAtTheWelcome() {
        assertEquals(WizardStep.WELCOME, WizardResume.firstUndone(0, nothing))
    }

    @Test
    fun killedWhilePairingWithNoPairingYetResumesAtPairing() {
        val f = factsAfter(WizardStep.WIFI) // not paired
        assertEquals(WizardStep.PAIR_WHY, WizardResume.firstUndone(WizardStep.PAIRING.ordinal, f).let {
            // saved step PAIRING means PAIR_WHY was passed
            if (it == WizardStep.PAIRING) WizardStep.PAIR_WHY else it
        })
        assertEquals(WizardStep.PAIRING, WizardResume.firstUndone(WizardStep.PAIRING.ordinal, f))
    }

    @Test
    fun killedAtStartingResumesAtStartingUntilTheHelperRuns() {
        val paired = factsAfter(WizardStep.PAIRING)
        assertEquals(WizardStep.STARTING, WizardResume.firstUndone(WizardStep.STARTING.ordinal, paired))
        assertEquals(WizardStep.DONE, WizardResume.firstUndone(WizardStep.STARTING.ordinal, paired.copy(helperRunning = true)))
    }

    @Test
    fun stepsWhoseRequirementIsAlreadyMetAreSkippedEvenWithNothingSaved() {
        // An already working phone (paired, helper running) opens at the end, not at the welcome page.
        assertEquals(WizardStep.DONE, WizardResume.firstUndone(0, factsAfter(WizardStep.STARTING)))
    }

    @Test
    fun aRequirementThatIsNoLongerMetShowsAgain() {
        // Saved far along, but USB debugging was switched off since: back to the developer step.
        val f = factsAfter(WizardStep.PAIRING).copy(usbDebugging = false)
        assertEquals(WizardStep.DEVELOPER, WizardResume.firstUndone(WizardStep.STARTING.ordinal, f.copy(paired = false, helperRunning = false)))
    }

    @Test
    fun aSkippedBatteryStepStaysSkipped() {
        val f = nothing.copy(notificationsOk = true)
        assertEquals(WizardStep.BATTERY_WHY, WizardResume.firstUndone(WizardStep.BATTERY_WHY.ordinal, f))
        assertEquals(WizardStep.DEVELOPER, WizardResume.firstUndone(WizardStep.DEVELOPER.ordinal, f))
    }

    @Test
    fun mainScreenShowsPlainTextWhenRunningAndNoSetupButton() {
        val u = HelperMainScreen.ui(useShizuku = false, state = HelperState.Running, failure = null, setupDone = true)
        assertEquals("Helper running", u.status)
        assertEquals(false, u.showSetupButton)
        val notYet = HelperMainScreen.ui(false, HelperState.NotSetUp, null, setupDone = false)
        assertEquals(true, notYet.showSetupButton)
        val restarting = HelperMainScreen.ui(false, HelperState.Starting, HelperFailure.HELPER_DIED, setupDone = true)
        assertEquals(false, restarting.showSetupButton)
        assertEquals(false, HelperMainScreen.ui(true, HelperState.Running, null, false).showSetupButton)
    }
}
