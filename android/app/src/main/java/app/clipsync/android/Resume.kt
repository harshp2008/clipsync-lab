package app.clipsync.android

import android.content.Intent

/** When background sync is started again without the user pressing a button (B26). */
object Resume {
    /**
     * A reboot, or an update of this app (`adb install -r`, any installer): both stop the
     * service, and nothing else starts it again.
     */
    fun afterBroadcast(action: String?, serviceEnabled: Boolean): Boolean =
        serviceEnabled &&
            (action == Intent.ACTION_BOOT_COMPLETED || action == Intent.ACTION_MY_PACKAGE_REPLACED)

    /** Opening the app, for example after a force stop. "Stop background sync" clears the flag. */
    fun onOpen(serviceEnabled: Boolean, configured: Boolean): Boolean = serviceEnabled && configured
}
