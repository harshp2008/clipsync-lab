package app.clipsync.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.os.IBinder
import android.os.ParcelFileDescriptor
import android.util.Log
import app.clipsync.android.helper.ClipHelperService
import app.clipsync.android.helper.IClipHelper
import app.clipsync.android.helper.IClipSink
import app.clipsync.android.net.HubClient
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.Limits
import app.clipsync.android.wire.SyncState
import rikka.shizuku.Shizuku
import java.util.concurrent.Executors

/**
 * Foreground service: holds the hub connection, writes incoming clips, and receives
 * the clips the shell helper reports. NOT RUN ON A DEVICE YET.
 */
class SyncService : Service() {
    private var client: HubClient? = null
    private var hubStatus = "connecting"
    private var helperUp = false
    private val reader = Executors.newSingleThreadExecutor()

    private val sink = object : IClipSink.Stub() {
        override fun onClip(mime: String, data: ParcelFileDescriptor) {
            reader.execute {
                try {
                    val image = mime in Limits.IMAGE_MIMES
                    val limit = if (image) Limits.MAX_IMAGE_BYTES else Limits.MAX_TEXT_BYTES
                    val bytes = ParcelFileDescriptor.AutoCloseInputStream(data).use { it.readNBytesCompat(limit) }
                        ?: return@execute
                    // The client's SyncState drops the echo of a clip we just wrote.
                    val taken = client?.publish(ClipPayload.of(if (image) "image" else "text", mime, bytes))
                    // Never the content: only type and size.
                    Log.i(TAG, if (taken == true) "phone clip taken: $mime, ${bytes.size} bytes" else "not sent (echo, repeat or too large)")
                } catch (e: Exception) {
                    Log.w(TAG, "bad clip from helper: ${e.javaClass.simpleName}")
                }
            }
        }
    }

    private val helperArgs by lazy {
        Shizuku.UserServiceArgs(ComponentName(packageName, ClipHelperService::class.java.name))
            .daemon(false)
            .processNameSuffix("helper")
            .debuggable(BuildConfig.DEBUG)
            .version(1)
    }

    private val helperConnection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            try {
                IClipHelper.Stub.asInterface(binder).setSink(sink)
                helperUp = true
            } catch (e: Exception) {
                helperUp = false
            }
            notifyState()
        }

        override fun onServiceDisconnected(name: ComponentName) {
            helperUp = false
            notifyState()
        }
    }

    private val shizukuStarted = Shizuku.OnBinderReceivedListener { bindHelper() }
    private val shizukuDied = Shizuku.OnBinderDeadListener {
        helperUp = false
        notifyState()
    }

    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            client?.retryNow()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Sync status", NotificationManager.IMPORTANCE_LOW),
        )
        startForeground(NOTIFICATION, notification())
        val config = ConfigStore(this).load()
        if (config == null) {
            stopSelf()
            return
        }
        client = HubClient(
            config,
            SyncState(config.deviceId, Fernet(config.e2eKey)),
            onRemoteClip = { clip ->
                Log.i(TAG, "hub clip received: ${clip.mime}, ${clip.body.size} bytes")
                runCatching { Clipboard.write(this, clip) }
                    .onFailure { Log.w(TAG, "clipboard write failed: ${it.javaClass.simpleName}") }
            },
            onStatus = {
                hubStatus = it
                notifyState()
            },
        ).also { it.start() }
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(network)
        Shizuku.addBinderReceivedListenerSticky(shizukuStarted)
        Shizuku.addBinderDeadListener(shizukuDied)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        bindHelper() // again, in case the permission was granted after we started
        return START_STICKY
    }

    override fun onDestroy() {
        Shizuku.removeBinderReceivedListener(shizukuStarted)
        Shizuku.removeBinderDeadListener(shizukuDied)
        runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(network) }
        runCatching { Shizuku.unbindUserService(helperArgs, helperConnection, true) }
        client?.close()
        reader.shutdown()
        super.onDestroy()
    }

    private fun bindHelper() {
        if (helperUp || client == null) return
        try {
            if (Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
                Shizuku.bindUserService(helperArgs, helperConnection)
            }
        } catch (e: Exception) {
            Log.w(TAG, "Shizuku unavailable: ${e.javaClass.simpleName}")
        }
        notifyState()
    }

    private fun notification(): Notification {
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val title = if (helperUp) "clipsync running" else "Phone→laptop paused: start Shizuku"
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_clip)
            .setContentTitle(title)
            .setContentText("Hub: $hubStatus")
            .setContentIntent(open)
            .setOngoing(true)
            .build()
    }

    private fun notifyState() {
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification())
    }

    companion object {
        private const val TAG = "clipsync"
        private const val CHANNEL = "status"
        private const val NOTIFICATION = 1

        fun start(context: Context) = context.startForegroundService(Intent(context, SyncService::class.java))
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED && ConfigStore(context).serviceEnabled) {
            SyncService.start(context)
        }
    }
}
