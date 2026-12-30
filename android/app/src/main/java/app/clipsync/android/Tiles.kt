package app.clipsync.android

import android.annotation.SuppressLint
import android.app.Activity
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.service.quicksettings.TileService
import android.widget.Toast
import app.clipsync.android.net.OneShot
import app.clipsync.android.tailnet.AndroidTailnetPrefs
import app.clipsync.android.tailnet.Tailnet
import kotlin.concurrent.thread

/** Mom mode: one tap sends the phone clipboard, one tap fetches the latest. No Shizuku. */
abstract class ClipTileService(private val action: String) : TileService() {
    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        super.onClick()
        val intent = Intent(this, TrampolineActivity::class.java)
            .setAction(action)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, action.hashCode(), intent, PendingIntent.FLAG_IMMUTABLE))
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(intent)
        }
    }
}

/** Quick Settings tile: send the phone's clipboard. */
class SendTileService : ClipTileService(TrampolineActivity.SEND)

/** Quick Settings tile: fetch the group's latest clip. */
class PasteTileService : ClipTileService(TrampolineActivity.PASTE)

/**
 * Invisible activity behind the tiles. A tile cannot read the clipboard; an app may only
 * once its window has focus, so the work starts in onWindowFocusChanged.
 */
class TrampolineActivity : Activity() {
    private var started = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent.action != SEND && intent.action != PASTE) finish()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus || started || isFinishing) return
        started = true
        val stored = ConfigStore(this).load() ?: return done("Set up clipsync first")
        // The built-in Tailscale's loopback address first, while the service has it running.
        val config = if (AndroidTailnetPrefs(this).enabled) stored.copy(urls = Tailnet.get(this).route(stored.urls)) else stored
        if (intent.action == SEND) {
            val payload = Clipboard.read(this) ?: return done("Nothing to send")
            thread {
                val ok = runCatching { OneShot.send(config, payload) }.getOrDefault(false)
                runOnUiThread { done(if (ok) "Sent" else "Hub unreachable") }
            }
        } else {
            thread {
                val payload = runCatching { OneShot.fetch(config) }.getOrNull()
                runOnUiThread {
                    if (payload != null) Clipboard.write(this, payload)
                    done(if (payload != null) "Ready to paste" else "Nothing received")
                }
            }
        }
    }

    private fun done(message: String) {
        Log.i("clipsync", "${if (intent.action == SEND) "send now" else "get"}: $message")
        Toast.makeText(applicationContext, message, Toast.LENGTH_SHORT).show()
        finish()
    }

    companion object {
        const val SEND = "app.clipsync.android.SEND"
        const val PASTE = "app.clipsync.android.PASTE"
    }
}
