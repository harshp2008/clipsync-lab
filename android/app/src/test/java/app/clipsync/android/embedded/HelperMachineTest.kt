package app.clipsync.android.embedded

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class HelperMachineTest {
    /** A phone that is ready: set up, paired, Wi-Fi, Wireless debugging on, permission granted. */
    private val ready = HelperFacts(
        sdk = 36, setupDone = true, developerOptions = true, usbDebugging = true, wifi = true,
        wirelessDebugging = true, canWriteSecureSettings = true, paired = true, helperAlive = false,
    )

    private fun eval(f: HelperFacts) = HelperMachine().evaluate(f)

    @Test
    fun readyPhoneLaunches() {
        assertEquals(HelperDecision(HelperState.Starting, HelperAction.Launch), eval(ready))
    }

    @Test
    fun aliveHelperIsRunningWhateverElseIsTrue() {
        val d = eval(ready.copy(helperAlive = true, wifi = false, wirelessDebugging = false))
        assertEquals(HelperState.Running, d.state)
        assertEquals(HelperAction.None, d.action)
        assertNull(d.failure)
    }

    @Test
    fun android10IsUnsupported() {
        val d = eval(ready.copy(sdk = 29, helperAlive = true))
        assertEquals(HelperState.Unsupported, d.state)
        assertEquals(HelperFailure.UNSUPPORTED, d.failure)
    }

    @Test
    fun freshInstallIsNotSetUp() {
        val d = eval(ready.copy(setupDone = false, paired = false, wirelessDebugging = false, canWriteSecureSettings = false))
        assertEquals(HelperState.NotSetUp, d.state)
    }

    @Test
    fun developerOptionsOrUsbDebuggingOff() {
        assertEquals(HelperState.NeedsDeveloperOptions, eval(ready.copy(developerOptions = false)).state)
        val d = eval(ready.copy(usbDebugging = false))
        assertEquals(HelperState.NeedsDeveloperOptions, d.state)
        assertEquals(HelperFailure.DEVELOPER_OPTIONS_OFF, d.failure)
    }

    @Test
    fun noWifiAfterSetupSaysItWillStartByItself() {
        val d = eval(ready.copy(wifi = false))
        assertEquals(HelperState.NeedsWifi, d.state)
        assertEquals(HelperFailure.NO_WIFI, d.failure)
        assertEquals(HelperFailure.WIFI_OFF, eval(ready.copy(wifi = false, setupDone = false, paired = true)).failure)
    }

    @Test
    fun wirelessDebuggingOffIsSwitchedOnWhenWeHoldThePermission() {
        assertEquals(HelperDecision(HelperState.Starting, HelperAction.EnableWirelessDebugging), eval(ready.copy(wirelessDebugging = false)))
    }

    @Test
    fun wirelessDebuggingOffWithoutThePermissionNeedsTheUser() {
        val d = eval(ready.copy(wirelessDebugging = false, canWriteSecureSettings = false))
        assertEquals(HelperState.NeedsWirelessDebugging, d.state)
        assertEquals(HelperFailure.SECURE_SETTINGS_MISSING, d.failure)
    }

    @Test
    fun unknownWirelessDebuggingStateStillTriesToLaunch() {
        assertEquals(HelperAction.Launch, eval(ready.copy(wirelessDebugging = null)).action)
    }

    @Test
    fun notPairedAsksForPairingOrForWirelessDebuggingFirst() {
        assertEquals(HelperState.NeedsPairing, eval(ready.copy(paired = false)).state)
        val d = eval(ready.copy(paired = false, wirelessDebugging = false))
        assertEquals(HelperState.NeedsWirelessDebugging, d.state)
        assertEquals(HelperFailure.WIRELESS_DEBUGGING_OFF, d.failure)
    }

    @Test
    fun inProgressFlagsWin() {
        assertEquals(HelperState.Pairing, eval(ready.copy(paired = false, pairingInProgress = true)).state)
        assertEquals(HelperDecision(HelperState.Starting, HelperAction.None), eval(ready.copy(launchInProgress = true)))
    }

    @Test
    fun helperDeathRestartsWithGrowingDelaysThatResetWhenRunning() {
        val m = HelperMachine()
        val delays = (1..8).map { (m.helperDied().action as HelperAction.RetryIn).ms }
        assertEquals(listOf(2000L, 4000L, 8000L, 15000L, 30000L, 60000L, 60000L, 60000L), delays)
        assertEquals(HelperState.Starting, m.helperDied().state)
        m.evaluate(ready.copy(helperAlive = true))
        assertEquals(HelperAction.RetryIn(2000), m.helperDied().action)
    }

    @Test
    fun launchErrorsMapToStatesAndFailures() {
        val m = HelperMachine()
        assertEquals(HelperDecision(HelperState.NeedsPairing, HelperAction.None, HelperFailure.AUTH_REVOKED), m.launchFailed(LaunchError.NOT_AUTHORIZED))
        assertEquals(HelperFailure.NETWORK_NOT_TRUSTED, m.launchFailed(LaunchError.WIRELESS_DEBUGGING_SWITCHED_OFF).failure)
        assertEquals(HelperState.NeedsWirelessDebugging, m.launchFailed(LaunchError.WIRELESS_DEBUGGING_SWITCHED_OFF).state)
        val refused = m.launchFailed(LaunchError.REFUSED)
        assertEquals(HelperState.Starting, refused.state)
        assertEquals(HelperFailure.ADBD_REFUSED, refused.failure)
        assertEquals(HelperFailure.WIRELESS_DEBUGGING_UNREACHABLE, m.launchFailed(LaunchError.PORT_NOT_FOUND).failure)
        assertEquals(HelperFailure.HELPER_DIED, m.launchFailed(LaunchError.HELPER_DID_NOT_ATTACH).failure)
        m.resetBackoff()
        assertEquals(HelperAction.RetryIn(2000), m.launchFailed(LaunchError.NOT_LISTENING).action)
    }

    @Test
    fun aPairedPhonesDeadHelperRetriesAndNeverReturnsToPairing() {
        val m = HelperMachine()
        val died = m.helperDied()
        assertEquals(HelperState.Starting, died.state)
        assertEquals(HelperFailure.HELPER_DIED, died.failure)
        assertEquals(HelperAction.RetryIn(2000), died.action)
        // Every retry-type failure stays in Starting; none is NeedsPairing or Pairing.
        for (e in LaunchError.values()) {
            val d = m.launchFailed(e)
            if (e == LaunchError.NOT_AUTHORIZED) assertEquals(HelperState.NeedsPairing, d.state)
            else assertEquals(e.name, false, d.state == HelperState.NeedsPairing || d.state == HelperState.Pairing)
        }
        assertEquals(HelperState.Starting, m.launchFailed(LaunchError.LAUNCH_NOT_CONFIRMED).state)
        // Evaluating a paired phone with no helper launches again; it does not ask for pairing.
        assertEquals(HelperAction.Launch, m.evaluate(ready).action)
    }

    @Test
    fun everyFailureHasASentenceAWhyAndOneAction() {
        for (f in HelperFailure.values()) {
            assert(f.sentence.endsWith(".")) { "$f sentence" }
            assert(f.why.length > 20) { "$f why" }
            assert(f.action.label.isNotBlank()) { "$f action" }
        }
    }

    @Test
    fun everyFailureTheMachineCanReturnIsInTheTable() {
        val m = HelperMachine()
        val seen = mutableSetOf<HelperFailure?>()
        LaunchError.values().forEach { seen += m.launchFailed(it).failure }
        seen += m.helperDied().failure
        assert(seen.all { it != null })
    }

    @Test
    fun oneBareCloseThenSuccessKeepsThePairing() {
        var now = 0L
        val m = HelperMachine(clock = { now })
        val d = m.launchFailed(LaunchError.CLOSED_AFTER_TLS)
        assertEquals(HelperState.Starting, d.state)
        assertEquals(HelperAction.RetryIn(15_000), d.action)
        m.connected()
        // The count starts again: two later closes, even far apart, do not ask to pair.
        now = 600_000
        assertEquals(HelperState.Starting, m.launchFailed(LaunchError.CLOSED_AFTER_TLS).state)
        now += 120_000
        assertEquals(HelperState.Starting, m.launchFailed(LaunchError.CLOSED_AFTER_TLS).state)
    }

    @Test
    fun threeBareClosesOverAMinuteAskToPairAgain() {
        var now = 0L
        val m = HelperMachine(clock = { now })
        assertEquals(HelperAction.RetryIn(15_000), m.launchFailed(LaunchError.CLOSED_AFTER_TLS).action)
        now = 15_000
        assertEquals(HelperAction.RetryIn(45_000), m.launchFailed(LaunchError.CLOSED_AFTER_TLS).action)
        now = 60_000
        assertEquals(
            HelperDecision(HelperState.NeedsPairing, HelperAction.None, HelperFailure.AUTH_REVOKED),
            m.launchFailed(LaunchError.CLOSED_AFTER_TLS),
        )
    }

    @Test
    fun quickRepeatedClosesWaitForTheMinute() {
        var now = 0L
        val m = HelperMachine(clock = { now })
        repeat(5) {
            assertEquals(HelperState.Starting, m.launchFailed(LaunchError.CLOSED_AFTER_TLS).state)
            now += 1_000
        }
    }

    @Test
    fun anAuthFailureStillAsksToPairAtOnce() {
        val m = HelperMachine()
        m.launchFailed(LaunchError.CLOSED_AFTER_TLS)
        assertEquals(HelperState.NeedsPairing, m.launchFailed(LaunchError.NOT_AUTHORIZED).state)
    }
}
