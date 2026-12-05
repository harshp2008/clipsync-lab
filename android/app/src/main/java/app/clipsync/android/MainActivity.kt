package app.clipsync.android

import android.Manifest
import android.app.Activity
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
import android.widget.Toast
import rikka.shizuku.Shizuku

/** Bare setup screen for the spike: connection settings, start/stop, Shizuku permission. */
class MainActivity : Activity() {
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
        button("Allow Shizuku") { requestShizuku() }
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
