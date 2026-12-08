package app.clipsync.android

import android.app.Activity
import android.os.Bundle
import android.util.Log
import app.clipsync.android.tailnet.AndroidTailnetPrefs
import app.clipsync.android.tailnet.Tailnet

/**
 * Debug builds only, guarded by DUMP (adb shell has it, apps do not). For tests against a local
 * test control server, never needed with Tailscale itself:
 *   am start -n app.clipsync.android/.DebugTailnetActivity --es do status
 *   ... --es do control --es url http://192.168.1.32:PORT/   (empty url: Tailscale again)
 *   ... --es do on | off | signout
 * Logs the state with the tag clipsync-debug; never the sign-in page or a key.
 */
class DebugTailnetActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = AndroidTailnetPrefs(this)
        when (intent.getStringExtra("do")) {
            "control" -> prefs.setDebugControlUrl(intent.getStringExtra("url").orEmpty())
            "on" -> {
                prefs.enabled = true
                SyncService.start(this)
            }
            "off" -> {
                prefs.enabled = false
                SyncService.start(this)
            }
            "signout" -> Tailnet.get(this).signOut()
        }
        val node = Tailnet.get(this)
        val s = node.status
        Log.i(
            "clipsync-debug",
            "tailnet enabled=${prefs.enabled} joined=${prefs.joined} phase=${node.phase} state=${s?.state} ip=${s?.ip} " +
                "name=${s?.machine} keyExpiry=${s?.keyExpiry} keyStored=${prefs.authKey != null} " +
                "testControl=${prefs.controlUrl.isNotEmpty()} dialError=${s?.dialError}",
        )
        finish()
    }
}
