package app.clipsync.android

import org.junit.Assert.assertTrue
import org.junit.Test

class SetupStatusTest {
    @Test
    fun aNewInstallSaysItIsNotSetUp() {
        assertTrue(setupStatus(saved = false, syncOn = false).startsWith("Not set up"))
        // The flag alone does not make it configured.
        assertTrue(setupStatus(saved = false, syncOn = true).startsWith("Not set up"))
    }

    @Test
    fun aConfiguredAppSaysSoAndWhetherSyncIsOn() {
        val on = setupStatus(saved = true, syncOn = true)
        val off = setupStatus(saved = true, syncOn = false)
        assertTrue(on.startsWith("Settings are saved") && on.endsWith("Background sync is on."))
        assertTrue(off.startsWith("Settings are saved") && off.endsWith("Background sync is off."))
    }
}
