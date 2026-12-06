package app.clipsync.android.embedded

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.os.Build
import android.os.IBinder
import android.util.Log
import app.clipsync.android.R
import app.clipsync.android.adb.AdbTls
import app.clipsync.android.adb.PairingClient
import app.clipsync.android.adb.PairingResult
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Pairing with the phone's own adbd. The user opens Settings > Developer options > Wireless
 * debugging > "Pair device with pairing code", pulls down the notification shade (the window
 * must stay open) and types the 6 digits into this service's notification. The code is used
 * once and never stored or logged.
 */
class PairingService : Service() {
    private val worker = Executors.newSingleThreadExecutor()
    private val searching = AtomicBoolean(false)
    @Volatile private var port: Int? = null
    @Volatile private var deadline = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_CODE -> {
                val code = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(KEY_CODE)?.toString().orEmpty()
                worker.execute { pair(code) }
            }
            ACTION_CANCEL -> {
                HelperManager.get(this).pairingFinished(false, null)
                finish("Pairing cancelled.")
            }
            else -> begin()
        }
        return START_NOT_STICKY
    }

    private fun begin() {
        createChannel()
        val n = notification("Waiting for the pairing window", "Open \"Pair device with pairing code\" in Wireless debugging and keep it open.", withReply = false)
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        } else {
            startForeground(NOTIFICATION, n)
        }
        deadline = System.currentTimeMillis() + TIMEOUT_MS
        HelperManager.get(this).pairingStarted()
        if (searching.compareAndSet(false, true)) worker.execute { search() }
    }

    /** Look for the pairing service until it shows up, then ask for the code. */
    private fun search() {
        try {
            val mdns = AdbMdns(this)
            while (System.currentTimeMillis() < deadline) {
                val p = mdns.findPort(AdbMdns.PAIRING, 5_000)
                if (p != null) {
                    port = p
                    show("Type the pairing code", "Type the 6-digit code shown in the pairing window.", withReply = true)
                    return
                }
            }
            timedOut()
        } finally {
            searching.set(false)
        }
    }

    private fun pair(code: String) {
        if (System.currentTimeMillis() > deadline) {
            timedOut()
            return
        }
        show("Pairing…", "Checking the code with Android.", withReply = false)
        // The window may have been closed and opened again with a new port.
        val fresh = AdbMdns(this).findPort(AdbMdns.PAIRING, 3_000) ?: port
        if (fresh == null) {
            retryable(HelperFailure.PAIRING_NOT_FOUND)
            return
        }
        val key = HelperStore(this).adbKey()
        val result = PairingClient(key, AdbTls.context(key), HelperManager.keyingMaterial).pair("127.0.0.1", fresh, code)
        Log.i(TAG, "pairing result: ${result.javaClass.simpleName}")
        when (result) {
            PairingResult.Success -> {
                HelperManager.get(this).pairingFinished(true, null)
                finish("Paired. clipsync is starting its helper.")
            }
            PairingResult.WrongCode -> retryable(HelperFailure.WRONG_CODE)
            PairingResult.NotListening -> retryable(HelperFailure.PAIRING_NOT_FOUND)
            PairingResult.Timeout -> retryable(HelperFailure.PAIRING_TIMEOUT)
            is PairingResult.Failed -> {
                HelperStore(this).addError("pairing failed: ${result.reason}")
                retryable(HelperFailure.WRONG_CODE)
            }
        }
    }

    /** Keep the notification up with the reply field so the user can type a new code. */
    private fun retryable(f: HelperFailure) {
        HelperManager.get(this).pairingAttemptFailed(f)
        show(f.sentence, f.why, withReply = true)
    }

    private fun timedOut() {
        HelperManager.get(this).pairingFinished(false, HelperFailure.PAIRING_TIMEOUT)
        finish(HelperFailure.PAIRING_TIMEOUT.sentence)
    }

    private fun finish(text: String) {
        val nm = getSystemService(NotificationManager::class.java)
        stopForeground(STOP_FOREGROUND_REMOVE)
        nm.notify(RESULT_NOTIFICATION, Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_clip)
            .setContentTitle("clipsync pairing").setContentText(text).setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true).build())
        stopSelf()
    }

    private fun show(title: String, text: String, withReply: Boolean) {
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification(title, text, withReply))
    }

    private fun notification(title: String, text: String, withReply: Boolean): Notification {
        val b = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_clip)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setOngoing(true)
            .setOnlyAlertOnce(false)
            .addAction(
                Notification.Action.Builder(
                    Icon.createWithResource(this, R.drawable.ic_clip), "Cancel",
                    PendingIntent.getService(this, 2, Intent(this, PairingService::class.java).setAction(ACTION_CANCEL), PendingIntent.FLAG_IMMUTABLE),
                ).build(),
            )
        if (withReply) {
            val input = RemoteInput.Builder(KEY_CODE).setLabel("6-digit pairing code").build()
            // Mutable: Android writes the typed text into this intent.
            val reply = PendingIntent.getService(
                this, 1, Intent(this, PairingService::class.java).setAction(ACTION_CODE),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
            )
            b.addAction(Notification.Action.Builder(Icon.createWithResource(this, R.drawable.ic_clip), "Enter code", reply).addRemoteInput(input).build())
        }
        return b.build()
    }

    private fun createChannel() {
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Helper pairing", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Asks for the Wireless debugging pairing code"
            },
        )
    }

    override fun onDestroy() {
        worker.shutdownNow()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "clipsync"
        private const val CHANNEL = "pairing"
        private const val NOTIFICATION = 7
        private const val RESULT_NOTIFICATION = 8
        private const val KEY_CODE = "code"
        private const val ACTION_CODE = "app.clipsync.android.PAIRING_CODE"
        private const val ACTION_CANCEL = "app.clipsync.android.PAIRING_CANCEL"
        private const val TIMEOUT_MS = 5L * 60 * 1000

        fun start(context: Context) = context.startForegroundService(Intent(context, PairingService::class.java))
    }
}
