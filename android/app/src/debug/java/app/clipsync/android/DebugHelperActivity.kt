package app.clipsync.android

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.util.Log
import app.clipsync.android.embedded.HelperLink
import app.clipsync.android.embedded.HelperManager
import app.clipsync.android.embedded.HelperStore

/**
 * Debug builds only, guarded by DUMP (adb shell has it, apps do not). Lets a test run over adb
 * read the built-in helper's facts and switch the helper mode, with no taps:
 *   am start -n app.clipsync.android/.DebugHelperActivity --es do facts
 *   am start -n app.clipsync.android/.DebugHelperActivity --es do mode --es value embedded|shizuku
 *   am start -n app.clipsync.android/.DebugHelperActivity --es do diag
 *   am start -n app.clipsync.android/.DebugHelperActivity --es do dryrun --ez value true|false
 *     (phone clips are logged and dropped instead of sent to the group)
 * Output goes to logcat with the tag clipsync-debug; nothing secret is in it.
 */
class DebugHelperActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val manager = HelperManager.get(this)
        val store = HelperStore(this)
        when (intent.getStringExtra("do")) {
            "facts" -> {
                Log.i(TAG, "facts ${manager.facts()}")
                Log.i(TAG, "state ${manager.state} failure ${manager.failure} linkAlive ${HelperLink.alive} useShizuku ${store.useShizuku}")
                Log.i(TAG, "warnings ${manager.warnings()}")
            }
            "mode" -> {
                store.useShizuku = intent.getStringExtra("value") == "shizuku"
                if (store.useShizuku) HelperLink.stop()
                if (ConfigStore(this).serviceEnabled && ConfigStore(this).load() != null) {
                    stopService(Intent(this, SyncService::class.java))
                    SyncService.start(this)
                }
                Log.i(TAG, "mode useShizuku=${store.useShizuku}")
            }
            "dryrun" -> {
                val on = intent.getBooleanExtra("value", false)
                getSharedPreferences("debug", MODE_PRIVATE).edit().putBoolean("dry_run", on).commit()
                Log.i(TAG, "dry run $on")
            }
            "diag" -> manager.diagnostics().lineSequence().forEach { Log.i(TAG, "diag $it") }
            else -> Log.i(TAG, "unknown request")
        }
        finish()
    }

    private companion object {
        const val TAG = "clipsync-debug"
    }
}
