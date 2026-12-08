package app.clipsync.android.embedded

import app.clipsync.android.CatchUpGate
import app.clipsync.android.DeviceName
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HelperStatusTest {
    private var now = 1_000L
    private val gate = PauseGate { now }

    @Test
    fun aThreeSecondRestartNeverShowsPaused() {
        assertNull(gate.update(true))
        assertEquals(15_000L, gate.update(false))
        now += 3_000
        assertEquals(12_000L, gate.update(false))
        assertNull(gate.update(true))
    }

    @Test
    fun pausedAfterFifteenSecondsAndClearedWhenTheHelperIsBack() {
        gate.update(false)
        now += 14_999
        assertEquals(1L, gate.update(false))
        now += 1
        assertEquals(0L, gate.update(false))
        assertNull(gate.update(true))
        // A new outage gets the full delay again.
        assertEquals(15_000L, gate.update(false))
    }

    @Test
    fun notificationLines() {
        val paused = StatusLines.of(DownReason.WAITING_WIFI.text, "connected")
        assertEquals("Paused: waiting for Wi-Fi", paused.title)
        assertEquals("Tap Send now to send the current clipboard.", paused.text)
        assertEquals(StatusLines("clipsync running", "Hub: connected"), StatusLines.of(null, "connected"))
    }

    @Test
    fun everyStateHasAReason() {
        assertEquals(DownReason.RESTARTING_ADB, DownReason.of(HelperState.Starting, HelperFailure.HELPER_DIED))
        assertEquals(DownReason.RESTARTING_ADB, DownReason.of(HelperState.Died, null))
        assertEquals(DownReason.RESTARTING, DownReason.of(HelperState.Starting, null))
        assertEquals(DownReason.WAITING_WIFI, DownReason.of(HelperState.NeedsWifi, HelperFailure.NO_WIFI))
        listOf(
            HelperState.NotSetUp, HelperState.NeedsDeveloperOptions, HelperState.NeedsWirelessDebugging,
            HelperState.NeedsPairing, HelperState.Pairing, HelperState.Unsupported,
        ).forEach { assertEquals(DownReason.SETUP_NEEDED, DownReason.of(it, null)) }
    }

    @Test
    fun diedWithoutWifiWaitsThenRelaunchesAndCatchesUp() {
        val machine = HelperMachine()
        val facts = HelperFacts(
            sdk = 36, setupDone = true, developerOptions = true, usbDebugging = true, wifi = false,
            wirelessDebugging = false, canWriteSecureSettings = true, paired = true, helperAlive = false,
        )
        machine.helperDied()
        val offline = machine.evaluate(facts)
        assertEquals(HelperState.NeedsWifi, offline.state)
        assertEquals(HelperAction.None, offline.action)

        // Wi-Fi back: Android has Wireless debugging off, so switch it on and launch.
        assertEquals(HelperAction.EnableWirelessDebugging, machine.evaluate(facts.copy(wifi = true)).action)
        assertEquals(HelperAction.Launch, machine.evaluate(facts.copy(wifi = true, wirelessDebugging = true)).action)
        assertEquals(HelperState.Running, machine.evaluate(facts.copy(wifi = true, helperAlive = true)).state)
        assertTrue(CatchUpGate().attached(deviceLocked = false))
    }

    @Test
    fun deviceNameFollowsScreenWidth() {
        assertEquals("Phone", DeviceName.forWidth(384))
        assertEquals("Phone", DeviceName.forWidth(599))
        assertEquals("Tablet", DeviceName.forWidth(600))
        assertEquals("Tablet", DeviceName.forWidth(800))
        assertEquals("phone", DeviceName.kindForWidth(599))
        assertEquals("tablet", DeviceName.kindForWidth(600))
    }
}
