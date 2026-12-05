package app.clipsync.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** B26: sync stayed off after an app update until "Save and start" was pressed again. */
class ResumeTest {
    @Test
    fun anUpdateOrARebootStartsSyncThatWasOn() {
        assertTrue(Resume.afterBroadcast("android.intent.action.MY_PACKAGE_REPLACED", serviceEnabled = true))
        assertTrue(Resume.afterBroadcast("android.intent.action.BOOT_COMPLETED", serviceEnabled = true))
    }

    @Test
    fun syncThatWasOffStaysOff() {
        assertFalse(Resume.afterBroadcast("android.intent.action.MY_PACKAGE_REPLACED", serviceEnabled = false))
        assertFalse(Resume.afterBroadcast("android.intent.action.BOOT_COMPLETED", serviceEnabled = false))
        assertFalse(Resume.afterBroadcast("android.intent.action.SCREEN_ON", serviceEnabled = true))
        assertFalse(Resume.afterBroadcast(null, serviceEnabled = true))
    }

    @Test
    fun openingTheAppStartsOnlyAConfiguredSyncThatWasOn() {
        assertTrue(Resume.onOpen(serviceEnabled = true, configured = true))
        assertFalse(Resume.onOpen(serviceEnabled = false, configured = true))
        assertFalse(Resume.onOpen(serviceEnabled = true, configured = false))
    }

    /** The decision is useless if Android never delivers the broadcast. */
    @Test
    fun theManifestRegistersTheReceiverForBothBroadcasts() {
        val manifest = File("src/main/AndroidManifest.xml").readText()
        val receiver = manifest.substringAfter("android:name=\".BootReceiver\"").substringBefore("</receiver>")
        assertTrue("android.intent.action.BOOT_COMPLETED" in receiver)
        assertTrue("android.intent.action.MY_PACKAGE_REPLACED" in receiver)
    }
}
