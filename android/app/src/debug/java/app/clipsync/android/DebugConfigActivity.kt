package app.clipsync.android

import android.app.Activity
import android.os.Bundle
import android.util.Log
import app.clipsync.android.wire.Fernet

/**
 * DEBUG BUILDS ONLY. Saves the connection settings and starts background sync, so a test
 * run needs no typing on the phone. Guarded by DUMP (the adb shell has it, apps do not).
 * Use `scripts/phone_configure.py`; it never prints the token or the key. No value is
 * logged here either. Shizuku permission still has to be allowed once on the phone.
 *
 * Extras: urls, token, e2e_key, device_id, group_id.
 */
class DebugConfigActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        fun extra(name: String) = intent.getStringExtra(name).orEmpty()
        try {
            val urls = extra("urls")
            val token = extra("token")
            val key = extra("e2e_key")
            require(urls.startsWith("ws://") || urls.startsWith("wss://")) { "urls" }
            require(token.isNotBlank()) { "token" }
            Fernet(key.trim()) // refuses a malformed key before anything is stored
            val store = ConfigStore(this)
            store.save(urls, token, key, extra("device_id"), extra("group_id"))
            store.saveName(null) // a name from an earlier "Join a group" goes with that group
            store.serviceEnabled = true
            stopService(android.content.Intent(this, SyncService::class.java))
            SyncService.start(this)
            Log.i(TAG, "debug config saved, sync started")
        } catch (e: Exception) {
            Log.w(TAG, "debug config refused: ${e.javaClass.simpleName}")
        }
        finish()
    }

    private companion object {
        const val TAG = "clipsync"
    }
}
