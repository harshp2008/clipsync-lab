package app.clipsync.android.embedded.ui

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.widget.Toast
import app.clipsync.android.embedded.FixAction
import app.clipsync.android.embedded.HelperManager
import app.clipsync.android.embedded.PairingService

/** Runs the one action of a failure card. */
object Fixes {
    /** Run the action of a failure card: open a settings screen, pair again, retry or copy diagnostics. */
    fun perform(activity: Activity, action: FixAction) {
        when (action) {
            FixAction.OPEN_ABOUT_PHONE -> open(activity, Intent(Settings.ACTION_DEVICE_INFO_SETTINGS))
            FixAction.OPEN_DEVELOPER_OPTIONS -> open(activity, Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS))
            FixAction.OPEN_WIRELESS_DEBUGGING -> openWirelessDebugging(activity)
            FixAction.OPEN_WIFI_SETTINGS -> open(activity, Intent(Settings.ACTION_WIFI_SETTINGS))
            FixAction.PAIR_AGAIN -> startPairing(activity)
            FixAction.RETRY -> HelperManager.get(activity).retryNow()
            FixAction.OPEN_BATTERY_SETTINGS -> open(activity, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + activity.packageName)))
            FixAction.OPEN_NOTIFICATION_SETTINGS -> open(
                activity,
                Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, activity.packageName),
            )
            FixAction.COPY_DIAGNOSTICS -> copyDiagnostics(activity)
        }
    }

    /** Start the pairing service and open the Wireless debugging settings. */
    fun startPairing(activity: Activity) {
        PairingService.start(activity)
        openWirelessDebugging(activity)
    }

    /** Developer options with the Wireless debugging row highlighted (AOSP extra; harmless if ignored). */
    fun openWirelessDebugging(activity: Activity) = open(
        activity,
        Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)
            .putExtra(":settings:fragment_args_key", "toggle_adb_wireless")
            .putExtra(":settings:show_fragment_args", android.os.Bundle().apply { putString(":settings:fragment_args_key", "toggle_adb_wireless") }),
    )

    /**
     * Copies the redacted report. Note: like any copy, clipsync will also sync it to your other
     * devices; it holds no secrets.
     */
    fun copyDiagnostics(activity: Activity) {
        val report = HelperManager.get(activity).diagnostics()
        activity.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("clipsync diagnostics", report))
        Toast.makeText(activity, "Diagnostics copied", Toast.LENGTH_SHORT).show()
    }

    private fun open(activity: Activity, intent: Intent) {
        try {
            activity.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (e: Exception) {
            activity.startActivity(Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }
}
