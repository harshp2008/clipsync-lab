package app.clipsync.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CatchUpGateTest {
    private val UNLOCK = "android.intent.action.USER_PRESENT"

    @Test
    fun aSpoofedBroadcastWithAnotherActionDoesNothing() {
        val gate = CatchUpGate()
        gate.attached(deviceLocked = true)
        for (action in listOf(null, "", "android.intent.action.SCREEN_ON", "app.clipsync.SPOOF", "$UNLOCK.x")) {
            assertFalse(gate.onBroadcast(action))
        }
        // The pending read was not used up: the real unlock still gets it.
        assertTrue(gate.onBroadcast(UNLOCK))
    }

    @Test
    fun anAttachWhileUnlockedReadsAtOnceAndNotAgainAtTheNextUnlock() {
        val gate = CatchUpGate()
        assertTrue(gate.attached(deviceLocked = false))
        assertFalse(gate.onBroadcast(UNLOCK))
    }

    @Test
    fun anAttachWhileLockedReadsOnceAtTheUnlock() {
        val gate = CatchUpGate()
        assertFalse(gate.attached(deviceLocked = true))
        assertTrue(gate.onBroadcast(UNLOCK))
        assertFalse(gate.onBroadcast(UNLOCK))
    }

    @Test
    fun aHelperThatDiedBeforeTheUnlockLeavesTheReadToTheNextAttach() {
        val gate = CatchUpGate()
        gate.attached(deviceLocked = true)
        gate.detached()
        assertFalse(gate.onBroadcast(UNLOCK))
    }
}
