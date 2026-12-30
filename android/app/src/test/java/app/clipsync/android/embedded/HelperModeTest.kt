package app.clipsync.android.embedded

import app.clipsync.android.FakePreferences
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** B71: which helper the app uses changes only when the user picks it. */
class HelperModeTest {
    private val helper = FakePreferences()
    private val config = FakePreferences()
    private var shizukuInstalled = false

    /** A new object over the same stored files: what the next process start sees. */
    private fun mode() = HelperMode(helper, config) { shizukuInstalled }

    /** What ConfigStore.save writes, as far as the helper mode reads it. */
    private fun saveSettings() = config.edit().putString("urls", "ws://hub:48765/").putString("group_id", "default").apply()

    // --- fresh install ---

    @Test
    fun aFreshInstallUsesTheBuiltInHelper() {
        assertFalse(mode().useShizuku)
    }

    @Test
    fun aFreshInstallUsesTheBuiltInHelperWithTheShizukuAppInstalled() {
        shizukuInstalled = true
        assertFalse(mode().useShizuku)
    }

    // --- saving without touching the mode ---

    @Test
    fun savingDoesNotChangeTheMode() {
        val mode = mode()
        assertFalse(mode.useShizuku)
        saveSettings()
        assertFalse("the same screen, after Save", mode.useShizuku)
        assertFalse("the next start", mode().useShizuku)
    }

    @Test
    fun savingDoesNotChangeTheModeWithTheShizukuAppInstalled() {
        shizukuInstalled = true
        mode().decide()
        saveSettings()
        assertFalse(mode().useShizuku)
    }

    /** App start decides, so a save that nothing read the mode before (DebugConfigActivity, a join) is safe too. */
    @Test
    fun aSaveBeforeAnyoneReadTheModeDoesNotChangeIt() {
        shizukuInstalled = true
        mode().decide()
        saveSettings()
        saveSettings()
        assertFalse(mode().useShizuku)
    }

    // --- switching on purpose ---

    @Test
    fun pickingShizukuSticksThroughSavesAndRestarts() {
        mode().useShizuku = true
        saveSettings()
        assertTrue(mode().useShizuku)
        shizukuInstalled = false // uninstalling the Shizuku app does not switch back by itself
        mode().decide()
        assertTrue(mode().useShizuku)
    }

    @Test
    fun pickingTheBuiltInHelperSticksThroughSavesAndRestarts() {
        shizukuInstalled = true
        mode().useShizuku = true
        mode().useShizuku = false
        saveSettings()
        mode().decide()
        assertFalse(mode().useShizuku)
    }

    @Test
    fun switchingBackAndForthKeepsTheLastPick() {
        val mode = mode()
        for (pick in listOf(true, false, true)) {
            mode.useShizuku = pick
            saveSettings()
            assertEquals(pick, mode().useShizuku)
        }
    }

    // --- an install that was already set up when this version arrives ---

    /** Set up before the built-in helper existed: keeps using Shizuku, so phone to laptop does not stop. */
    @Test
    fun anOldShizukuSetUpStaysOnShizuku() {
        saveSettings()
        shizukuInstalled = true
        assertTrue(mode().useShizuku)
        shizukuInstalled = false
        assertTrue("decided once", mode().useShizuku)
    }

    /** A new install that B71 had already moved: Shizuku mode cannot work without the Shizuku app. */
    @Test
    fun anInstallMovedByTheBugWithoutTheShizukuAppGoesBackToTheBuiltInHelper() {
        saveSettings()
        assertFalse(mode().useShizuku)
    }

    @Test
    fun anInstallThatPairedTheBuiltInHelperIsNotMovedToShizuku() {
        saveSettings()
        shizukuInstalled = true
        helper.edit().putBoolean("paired", true).apply()
        assertFalse(mode().useShizuku)
    }

    @Test
    fun anInstallThatFinishedTheHelperSetUpIsNotMovedToShizuku() {
        saveSettings()
        shizukuInstalled = true
        helper.edit().putBoolean("setup_done", true).apply()
        assertFalse(mode().useShizuku)
    }

    /** The answer is stored the first time, not worked out again on each read. */
    @Test
    fun theFirstAnswerIsStored() {
        mode().decide()
        assertTrue(helper.contains("use_shizuku"))
    }
}
