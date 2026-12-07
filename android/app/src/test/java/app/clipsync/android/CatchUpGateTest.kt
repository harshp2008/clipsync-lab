package app.clipsync.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CatchUpGateTest {
    @Test
    fun anAttachWhileUnlockedReadsAtOnceAndNotAgainAtTheNextUnlock() {
        val gate = CatchUpGate()
        assertTrue(gate.attached(deviceLocked = false))
        assertFalse(gate.unlocked())
    }

    @Test
    fun anAttachWhileLockedReadsOnceAtTheUnlock() {
        val gate = CatchUpGate()
        assertFalse(gate.attached(deviceLocked = true))
        assertTrue(gate.unlocked())
        assertFalse(gate.unlocked())
    }

    @Test
    fun aHelperThatDiedBeforeTheUnlockLeavesTheReadToTheNextAttach() {
        val gate = CatchUpGate()
        gate.attached(deviceLocked = true)
        gate.detached()
        assertFalse(gate.unlocked())
    }
}
