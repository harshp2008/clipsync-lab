package app.clipsync.android

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import app.clipsync.android.clip.PasteTypes
import app.clipsync.android.embedded.HelperLink
import app.clipsync.android.embedded.HelperMainScreen
import app.clipsync.android.embedded.HelperMainUi
import app.clipsync.android.embedded.HelperManager
import app.clipsync.android.embedded.HelperStore
import app.clipsync.android.embedded.ui.ClipsyncTheme
import app.clipsync.android.embedded.ui.DiagnosticsActivity
import app.clipsync.android.embedded.ui.HelperSetting
import app.clipsync.android.embedded.ui.HelperSetupActivity
import app.clipsync.android.tailnet.AndroidTailnetPrefs
import app.clipsync.android.tailnet.ExpiryCue
import app.clipsync.android.tailnet.Tailnet
import app.clipsync.android.tailnet.TailnetController
import app.clipsync.android.tailnet.TailnetPhase
import app.clipsync.android.tailnet.TailnetSetupActivity
import app.clipsync.android.tailnet.expiryCue
import app.clipsync.android.tailnet.expiryDate
import app.clipsync.android.tailnet.tailnetLine
import android.widget.Toast
import rikka.shizuku.Shizuku

/** Bare setup screen for the spike: connection settings, start/stop, Shizuku permission. */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE) // secrets are typed here
        val store = ConfigStore(this)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (16 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad * 3, pad, pad)
        }
        fun input(hint: String, value: String, secret: Boolean = false) = EditText(this).apply {
            this.hint = hint
            setText(value)
            if (secret) inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            column.addView(this)
        }
        fun button(label: String, action: () -> Unit) = column.addView(
            Button(this).apply {
                text = label
                setOnClickListener(View.OnClickListener { action() })
            },
        )

        val status = TextView(this).also { column.addView(it) }
        // --- Tailscale inside the app (docs/design/embedded-tailscale.md) ---
        column.addView(TextView(this).apply { text = "\nTailscale in this app"; textSize = 18f })
        tailnetStatus = TextView(this).also { column.addView(it) }
        tailnetButton = Button(this).apply {
            setOnClickListener(View.OnClickListener { startActivity(Intent(this@MainActivity, TailnetSetupActivity::class.java)) })
        }.also { column.addView(it) }
        column.addView(TextView(this).apply { text = "\nHub"; textSize = 18f })
        fun showStatus() {
            status.text = setupStatus(store.load() != null, store.serviceEnabled)
        }

        val urls = input("Hub addresses, preferred first (ws://host:48765/)", store.field("urls"))
        val token = input("Group token (blank = keep)", "", secret = true)
        val key = input("E2E key (blank = keep)", "", secret = true)
        val device = input("Device id", store.field("device_id").ifEmpty { "phone" })
        val group = input("Group id", store.field("group_id").ifEmpty { "default" })

        fun save(): Boolean {
            store.save(urls.text.toString(), token.text.toString(), key.text.toString(), device.text.toString(), group.text.toString())
            val ok = runCatching {
                val config = store.load()!!
                app.clipsync.android.wire.Fernet(config.e2eKey)
                config.urls.forEach { okhttp3.Request.Builder().url(it) }
            }.isSuccess
            if (!ok) toast("Check the address, token and key")
            return ok
        }

        button("Save only (tiles / mom mode)") {
            if (save()) toast("Saved")
            showStatus()
        }
        button("Save and start background sync") {
            if (save()) {
                store.serviceEnabled = true
                stopService(Intent(this, SyncService::class.java))
                SyncService.start(this)
            }
            showStatus()
        }
        button("Stop background sync") {
            store.serviceEnabled = false
            stopService(Intent(this, SyncService::class.java))
            showStatus()
        }
        // --- Phone-to-laptop helper (built-in helper, or the old Shizuku app as a fallback) ---
        val helperStore = HelperStore(this)
        column.addView(
            ComposeView(this).apply {
                setContent {
                    ClipsyncTheme {
                        helperSetting?.let { (useShizuku, ui) ->
                            HelperSetting(
                                useShizuku = useShizuku,
                                ui = ui,
                                onPick = ::pickHelper,
                                onSetUp = { startActivity(Intent(this@MainActivity, HelperSetupActivity::class.java)) },
                                onAllowShizuku = ::requestShizuku,
                            )
                        }
                    }
                }
            },
        )
        column.addView(TextView(this).apply { text = "\nSettings"; textSize = 16f })
        button("Re-run setup") {
            startActivity(Intent(this, HelperSetupActivity::class.java).putExtra(HelperSetupActivity.EXTRA_RESTART, true))
        }
        button("Restart helper") {
            if (helperStore.useShizuku) toast("Using the Shizuku app: restart it there") else HelperManager.get(this).restartHelper()
        }
        button("Diagnostics") { startActivity(Intent(this, DiagnosticsActivity::class.java)) }
        // Images from other devices: keep their own format (with a PNG copy for apps that
        // need one), or always turn them into PNG or JPEG. Minimal control until the new UI.
        fun pasteLabel(mode: String) = "Paste images as: " + when (mode) {
            PasteTypes.PNG -> "Always PNG"
            PasteTypes.JPEG -> "Always JPEG"
            else -> "Original format"
        }
        column.addView(
            Button(this).apply {
                text = pasteLabel(Clipboard.pasteMode(this@MainActivity))
                setOnClickListener(View.OnClickListener {
                    val next = when (Clipboard.pasteMode(this@MainActivity)) {
                        PasteTypes.NATIVE -> PasteTypes.PNG
                        PasteTypes.PNG -> PasteTypes.JPEG
                        else -> PasteTypes.NATIVE
                    }
                    Clipboard.setPasteMode(this@MainActivity, next)
                    text = pasteLabel(next)
                })
            },
        )
        column.addView(
            TextView(this).apply {
                text = "Add the \"Send clip\" and \"Get clip\" tiles from the Quick Settings edit screen."
            },
        )
        showStatus()
        setContentView(ScrollView(this).apply { addView(column) })

        // Sync that was on comes back: after a force stop nothing else starts it again.
        if (Resume.onOpen(store.serviceEnabled, store.load() != null)) SyncService.start(this)

        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }

    /** (use Shizuku, its status): what the helper setting shows. */
    private var helperSetting by mutableStateOf<Pair<Boolean, HelperMainUi>?>(null)
    private var tailnetStatus: TextView? = null
    private var tailnetButton: Button? = null
    private var tailnet: TailnetController? = null
    private val tailnetChanged: () -> Unit = { runOnUiThread { showTailnet() } }

    private fun showTailnet() {
        val prefs = AndroidTailnetPrefs(this)
        val node = tailnet
        val phase = when {
            !prefs.enabled -> TailnetPhase.OFF
            prefs.signInNotified -> TailnetPhase.SIGN_IN_AGAIN
            else -> node?.phase ?: TailnetPhase.CONNECTING
        }
        val state = node?.status
        val cue = expiryCue(
            phase == TailnetPhase.CONNECTED, state?.keyExpiry ?: 0, prefs.expiryCueDone, prefs.expiryRemindAtMs,
            System.currentTimeMillis(),
        )
        tailnetStatus?.text = tailnetLine(phase, state) +
            if (cue == ExpiryCue.SHOW) "\nReminder: turn off key expiry, or it must sign in again on ${expiryDate(state!!.keyExpiry)}." else ""
        tailnetButton?.text = when {
            phase == TailnetPhase.SIGN_IN_AGAIN -> "Sign in again"
            phase == TailnetPhase.OFF || phase == TailnetPhase.NEEDS_SIGN_IN -> "Set up (no Tailscale app needed)"
            cue == ExpiryCue.SHOW -> "Show how"
            else -> "Tailscale settings"
        }
    }
    private val helperChanged: () -> Unit = { showHelperStatus() }

    override fun onResume() {
        super.onResume()
        HelperManager.get(this).addListener(helperChanged)
        showHelperStatus()
        tailnet = if (AndroidTailnetPrefs(this).enabled) Tailnet.get(this) else null
        tailnet?.addListener(tailnetChanged)
        showTailnet()
    }

    override fun onPause() {
        HelperManager.get(this).removeListener(helperChanged)
        tailnet?.removeListener(tailnetChanged)
        super.onPause()
    }

    private fun showHelperStatus() {
        val m = HelperManager.get(this)
        val store = HelperStore(this)
        helperSetting = store.useShizuku to HelperMainScreen.ui(store.useShizuku, m.state, m.failure, store.setupDone)
    }

    /** The user picked a helper in the setting. Tapping the one already in use changes nothing. */
    private fun pickHelper(useShizuku: Boolean) {
        val helperStore = HelperStore(this)
        if (helperStore.useShizuku == useShizuku) return
        helperStore.useShizuku = useShizuku
        // Never both: stop the built-in helper when going back to Shizuku.
        if (useShizuku) {
            HelperLink.stop()
            HelperManager.get(this).apply { stop(); start() } // B44: reset the stale state
        }
        val store = ConfigStore(this)
        if (store.serviceEnabled && store.load() != null) {
            stopService(Intent(this, SyncService::class.java))
            SyncService.start(this)
        }
        showHelperStatus()
    }

    private fun requestShizuku() {
        if (!runCatching { Shizuku.pingBinder() }.getOrDefault(false)) {
            toast("Shizuku is not running")
        } else if (Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
            if (ConfigStore(this).serviceEnabled) SyncService.start(this)
            toast("Already allowed")
        } else {
            Shizuku.requestPermission(2)
        }
    }

    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
}
