package app.clipsync.android

import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.util.Log
import app.clipsync.android.embedded.DownReason
import app.clipsync.android.embedded.HelperLink
import app.clipsync.android.embedded.HelperManager
import app.clipsync.android.embedded.HelperStore
import app.clipsync.android.embedded.PauseGate
import app.clipsync.android.embedded.StatusLines
import app.clipsync.android.helper.ClipHelperService
import app.clipsync.android.helper.IClipHelper
import app.clipsync.android.helper.IClipSink
import app.clipsync.android.net.HubClient
import app.clipsync.android.net.HubConfig
import app.clipsync.android.tailnet.AndroidTailnetPrefs
import app.clipsync.android.tailnet.Tailnet
import app.clipsync.android.tailnet.TailnetController
import app.clipsync.android.tailnet.TailnetPhase
import app.clipsync.android.tailnet.isLoopbackUrl
import app.clipsync.android.clip.BlobTypes
import app.clipsync.android.clip.ClipBlob
import app.clipsync.android.clip.ImageCodec
import app.clipsync.android.clip.readAtMost
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.Limits
import app.clipsync.android.wire.SyncState
import rikka.shizuku.Shizuku
import java.util.concurrent.Executors

/**
 * Foreground service: holds the hub connection, writes incoming clips, and receives
 * the clips the shell helper reports. Text both ways ran on the phone 2026-12-05.
 *
 * The helper comes from one of two places, never both: the built-in helper (HelperManager,
 * started through our own adb session) or, while "Use the old Shizuku app instead" is on,
 * Shizuku exactly as before.
 *
 * With "Tailscale in this app" on, the service also runs that node; the hub client then tries its
 * loopback port first and the configured addresses (the Tailscale app) after it.
 */
class SyncService : Service() {
    private var embedded = false
    private var client: HubClient? = null
    private var tailnet: TailnetController? = null
    private var hubStarted = false
    private val startHub = Runnable {
        if (!hubStarted && !destroyed) {
            hubStarted = true
            client?.start()
        }
    }
    private var tailnetUp = false
    private var hubUrls: List<String> = emptyList()
    private val tailnetChanged: () -> Unit = { main.post { onTailnet() } }

    private fun onTailnet() {
        if (destroyed) return
        val phase = tailnet?.phase
        val up = phase == TailnetPhase.CONNECTED
        // A node that is waiting for a person will not carry anything soon: use the other path now.
        // (A joined node may say "needs login" for a moment while starting, so only a notified one.)
        val stuck = phase == TailnetPhase.NEEDS_SIGN_IN || phase == TailnetPhase.NEEDS_APPROVAL ||
            phase == TailnetPhase.FAILED ||
            (phase == TailnetPhase.SIGN_IN_AGAIN && AndroidTailnetPrefs(this).signInNotified)
        if (stuck && !hubStarted) startHub.run()
        if (up == tailnetUp) return
        tailnetUp = up
        if (!up) return
        // Only on the change to connected, so a hub it cannot reach does not make us flap.
        when {
            !hubStarted -> startHub.run()
            !isLoopbackUrl(client?.url.orEmpty()) -> client?.reconnect()
            else -> client?.retryNow()
        }
    }

    /** Follow the "Tailscale in this app" setting: at start, and whenever the service is started again. */
    private fun followTailnetSetting() {
        if (client == null) return
        val wanted = AndroidTailnetPrefs(this).enabled
        val current = tailnet
        if (wanted && current == null) {
            tailnet = Tailnet.get(this).also {
                it.addListener(tailnetChanged)
                it.start(hubUrls)
            }
        } else if (!wanted && current != null) {
            current.removeListener(tailnetChanged)
            current.stop()
            tailnet = null
            tailnetUp = false
            if (hubStarted) client?.reconnect()
        }
    }
    private var hubStatus = "connecting"
    private var helperUp = false
    private var destroyed = false
    private var attached: IClipHelper? = null
    private val catchUpGate = CatchUpGate()
    private val main = Handler(Looper.getMainLooper())
    private val helperRetry = Retry()
    private val rebind = Runnable { bindHelper() }
    private val pauseGate = PauseGate { SystemClock.elapsedRealtime() }
    private val pauseDue = Runnable { notifyState() }
    private var shown: StatusLines? = null
    private val reader = Executors.newSingleThreadExecutor()
    private var inbound: InboundClips? = null
    private var notices: ImageNotices? = null
    private var attachNumber = 0
    private val holdExpired = Runnable { onReader { inbound?.expired() } }

    private val sink = clipSink(catchUpMark = null)

    /** Local copies and incoming clips are handled one at a time, in order. */
    private fun onReader(work: () -> Unit) {
        runCatching { reader.execute(work) } // refused only while the service is going away
    }

    /** The live sink, or with [catchUpMark] the one-off sink for the read after attach [attach]. */
    private fun clipSink(catchUpMark: Long?, attach: Int = 0) = object : IClipSink.Stub() {
        override fun onNothing() = onReader { inbound?.readDone(attach) }

        override fun onClip(mime: String, name: String?, data: ParcelFileDescriptor) {
            onReader {
                try {
                    val image = BlobTypes.isImage(mime)
                    val limit = if (image) BlobTypes.MAX_RAW_IMAGE_READ else Limits.MAX_TEXT_BYTES
                    val bytes = ParcelFileDescriptor.AutoCloseInputStream(data).use { it.readAtMost(limit) }
                    if (bytes == null) {
                        client?.onUnsentChange()
                        Log.i(TAG, "not sent: $mime over $limit bytes")
                    } else {
                        publishLocal(ClipBlob(mime, bytes, name), catchUpMark)
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "bad clip from helper: ${e.javaClass.simpleName}")
                } finally {
                    // Only now: the copy of the gap has been sent, so a held clip may be written.
                    if (catchUpMark != null) inbound?.readDone(attach)
                }
            }
        }
    }

    private fun writeClip(clip: ClipPayload): Boolean =
        runCatching { Clipboard.write(this, clip) }
            .onSuccess { stored ->
                // Before InboundClips calls wrote(): the helper's report of this write is our own.
                client?.storedAs(clip, stored)
                Log.i(TAG, "clipboard set: ${clip.mime}" + if (clip.kind == "text") "" else " as content://${packageName}.clips (${stored.mime})")
                if (clip.kind == "image") notices?.arrived(clip.contentHash())
            }
            .onFailure {
                Log.w(TAG, "clipboard write failed: ${it.javaClass.simpleName}")
                if (clip.kind == "image") notices?.failed("Image couldn't be put on the clipboard", "${ImageNotices.size(clip.body.size.toLong())} ${clip.mime.substringAfter('/').uppercase()}")
            }
            .isSuccess

    /** A clip copied on the phone. Logs type and size only, never the content. */
    private fun publishLocal(raw: ClipBlob, catchUpMark: Long?) {
        var blob = raw
        if (raw.name == BlobTypes.OWN_CLIP_NAME) {
            // Read from our own provider: clipsync put it there, so it came from the group (echo test).
            Log.i(TAG, "not sent (own clip): ${raw.mime}, ${raw.bytes.size} bytes")
            if (catchUpMark != null) client?.isKnownImage(raw.mime, raw.bytes)
            return
        }
        if (raw.name == BlobTypes.KEYBOARD_CLIP_NAME && client?.isKeyboardRepost(raw.mime, raw.bytes) == true) {
            // The keyboard put back the clip we just wrote, maybe as another Samsung device's copy.
            Log.i(TAG, "not sent (keyboard re-post after a synced clip): ${raw.mime}, ${raw.bytes.size} bytes")
            return
        }
        if (BlobTypes.isImage(blob.mime)) {
            val unchanged = if (catchUpMark == null) client?.isSameImage(blob.mime, blob.bytes) else client?.isKnownImage(blob.mime, blob.bytes)
            if (unchanged == true) {
                Log.i(TAG, "not sent (echo): ${blob.mime}, ${blob.bytes.size} bytes")
                return
            }
            val prepared = ImageCodec.prepare(blob)
            Log.i(TAG, prepared.note)
            val fitted = prepared.blob
            if (fitted == null) {
                client?.onUnsentChange()
                notices?.failed("Image not sent", "${ImageNotices.size(raw.bytes.size.toLong())} ${raw.mime.substringAfter('/').uppercase()}: clipsync couldn't read it or make it small enough")
                return
            }
            if (raw.name == BlobTypes.KEYBOARD_CLIP_NAME && fitted !== blob && client?.wasAnnouncedImage(fitted.mime, fitted.bytes) == true) {
                // Samsung's sync brought another device's original; shrunk, it is the image that
                // device already announced and is sending (B60).
                Log.i(TAG, "not sent (keyboard copy of an announced image, after shrinking): ${fitted.mime}, ${fitted.bytes.size} bytes")
                return
            }
            blob = fitted
        }
        val payload = BlobTypes.toPayload(blob)
        if (payload == null) {
            client?.onUnsentChange()
            Log.i(TAG, "not sent: ${blob.mime}, ${blob.bytes.size} bytes is not a sendable kind or size")
            return
        }
        if (BuildConfig.DEBUG && getSharedPreferences("debug", MODE_PRIVATE).getBoolean("dry_run", false)) {
            // Debug builds only: lets an adb test prove the helper path without sending to the group.
            Log.i(TAG, "dry run, not sent: ${payload.mime}, ${payload.body.size} bytes")
            return
        }
        // The client's SyncState drops the echo of a clip we just wrote.
        val taken = if (catchUpMark == null) client?.publish(payload) else client?.publishCatchUp(payload, catchUpMark)
        val how = if (catchUpMark == null) "phone clip" else "catch-up: phone clip"
        Log.i(
            TAG,
            if (taken == true) "$how taken: ${payload.mime}, ${payload.body.size} bytes"
            else if (catchUpMark == null) "not sent (echo, repeat or too large)" else "catch-up: nothing new",
        )
    }

    /**
     * Attach our sink to a new or returning helper, then read the clipboard once, so a copy made
     * while there was no helper is still synced. If the phone is locked, at the unlock.
     */
    private fun attachSink(helper: IClipHelper) {
        // Before setSink: nothing is reported until the helper has the sink.
        client?.setWatched(true)
        attachNumber = inbound?.helperAttached() ?: 0
        helper.setSink(sink)
        attached = helper
        if (catchUpGate.attached(deviceLocked())) catchUp(helper)
    }

    private fun deviceLocked() = getSystemService(KeyguardManager::class.java).isDeviceLocked

    private fun catchUp(helper: IClipHelper) {
        val mark = client?.catchUpMark() ?: return
        helper.readCurrent(clipSink(mark, attachNumber))
    }

    private fun detachSink() {
        attached = null
        inbound?.helperGone()
        catchUpGate.detached()
        client?.setWatched(false)
    }

    private val unlocked = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (!catchUpGate.onBroadcast(intent.action)) return
            val helper = attached ?: return
            runCatching { catchUp(helper) }.onFailure { Log.w(TAG, "catch-up failed: ${it.javaClass.simpleName}") }
        }
    }

    private val helperArgs by lazy {
        Shizuku.UserServiceArgs(ComponentName(packageName, ClipHelperService::class.java.name))
            .daemon(false)
            .processNameSuffix("helper")
            .debuggable(BuildConfig.DEBUG)
            // Bump whenever the helper's code or interface changes: Shizuku keeps a running
            // helper of the same version alive across app updates.
            .version(ClipHelperService.VERSION)
    }

    private val helperConnection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            try {
                attachSink(IClipHelper.Stub.asInterface(binder))
                helperUp = true
                helperRetry.reset()
                main.removeCallbacks(rebind)
            } catch (e: Exception) {
                helperUp = false
                detachSink()
            }
            notifyState()
        }

        override fun onServiceDisconnected(name: ComponentName) {
            helperUp = false
            detachSink()
            notifyState()
            helperRetry.reset()
            bindHelperLater()
        }
    }

    /** The built-in helper: attach the sink whenever its binder arrives. */
    private val embeddedListener = object : HelperLink.Listener {
        override fun onHelperAttached(helper: IClipHelper) {
            try {
                attachSink(helper)
                helperUp = true
            } catch (e: Exception) {
                helperUp = false
                detachSink()
            }
            notifyState()
        }

        override fun onHelperDetached() {
            helperUp = false
            detachSink()
            notifyState()
        }
    }
    private val managerChanged: () -> Unit = { notifyState() }

    private val shizukuStarted = Shizuku.OnBinderReceivedListener { bindHelper() }
    private val shizukuDied = Shizuku.OnBinderDeadListener {
        helperUp = false
        detachSink()
        notifyState()
    }

    private val network = object : ConnectivityManager.NetworkCallback() {
        private val history = NetworkHistory()

        override fun onAvailable(network: Network) {
            val changed = history.available(network)
            if (!hubStarted) return
            if (changed) client?.networkChanged() else client?.retryNow()
        }

        override fun onLost(network: Network) = history.lost()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Sync status", NotificationManager.IMPORTANCE_LOW),
        )
        startForeground(NOTIFICATION, notification(statusLines()))
        val config = ConfigStore(this).load()
        if (config == null) {
            stopSelf()
            return
        }
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(IMAGE_CHANNEL, "Image sync", NotificationManager.IMPORTANCE_LOW).apply {
                description = "A short note while a big image is on its way, or when one could not be synced"
                setShowBadge(false)
            },
        )
        notices = ImageNotices(
            config.deviceId,
            schedule = { ms, work ->
                val r = Runnable(work)
                main.postDelayed(r, ms)
                val cancel: () -> Unit = { main.removeCallbacks(r) }
                cancel
            },
            show = ::showImageNotice,
            hide = { getSystemService(NotificationManager::class.java).cancel(IMAGE_NOTIFICATION) },
        )
        connect(config)
        followTailnetSetting()
        // With the built-in node, wait a little for it, so the Tailscale app is only the fallback.
        if (tailnet == null) startHub.run() else main.postDelayed(startHub, TAILNET_WAIT_MS)
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(network)
        // Exported on purpose: SystemUI sends this one under its own uid, and a "not exported"
        // receiver never got it on the A55. Only the system may send it (protected broadcast).
        val unlockFilter = IntentFilter(Intent.ACTION_USER_PRESENT)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(unlocked, unlockFilter, Context.RECEIVER_EXPORTED)
        else registerReceiver(unlocked, unlockFilter)
        embedded = !HelperStore(this).useShizuku
        if (embedded) {
            HelperLink.addListener(embeddedListener)
            HelperManager.get(this).addListener(managerChanged)
            HelperManager.get(this).start()
        } else {
            Shizuku.addBinderReceivedListenerSticky(shizukuStarted)
            Shizuku.addBinderDeadListener(shizukuDied)
        }
    }

    /**
     * The group has a new key (a device was removed): go on with it. In place, because Android does
     * not let a service in the background start itself again.
     */
    private fun onNewGroupKey() {
        if (destroyed) return
        val config = ConfigStore(this).load() ?: return
        Log.i(TAG, "the group has a new key: connecting with it")
        client?.close()
        connect(config)
        attached?.let { helper ->
            runCatching { attachSink(helper) }.onFailure { Log.w(TAG, "attach failed: ${it.javaClass.simpleName}") }
        }
        if (hubStarted) client?.start()
    }

    /** Another device took this one out of the group. */
    private fun onRemovedFromGroup() {
        if (destroyed) return
        Log.i(TAG, "this device was removed from the group: sync stopped")
        ConfigStore(this).serviceEnabled = false
        val open = PendingIntent.getActivity(this, 3, Intent(this, JoinActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        getSystemService(NotificationManager::class.java).notify(
            REMOVED_NOTIFICATION,
            Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_clip)
                .setContentTitle("Removed from the group")
                .setContentText("Clipboard sync is off. Tap to join again.")
                .setContentIntent(open)
                .setAutoCancel(true)
                .build(),
        )
        stopSelf()
    }

    /** The connection to the hub and what depends on the group's key. */
    private fun connect(config: HubConfig) {
        val state = SyncState(config.deviceId, Fernet(config.e2eKey))
        inbound = InboundClips(
            state,
            write = ::writeClip,
            locked = ::deviceLocked,
            startTimer = {
                main.removeCallbacks(holdExpired)
                main.postDelayed(holdExpired, it)
            },
            applied = { client?.ack(it) },
            // Long enough for the keyboard's clipboard history to take the clip we replace.
            pause = { Thread.sleep(300) },
            log = { Log.i(TAG, it) },
        )
        hubUrls = config.urls
        client = HubClient(
            config,
            state,
            onRemoteClip = { clip ->
                clip.payload?.let { Log.i(TAG, "hub clip received: ${it.mime}, ${it.body.size} bytes") }
                // Already on the clipboard: it has arrived, as far as the notice is concerned.
                if (clip.payload == null) clip.hash?.let { notices?.arrived(it) }
                onReader { inbound?.received(clip) }
            },
            onStatus = {
                hubStatus = it
                if (it == "connected") {
                    val how = if (isLoopbackUrl(client?.url.orEmpty())) "built-in Tailscale" else "direct"
                    Log.i(TAG, "hub connected ($how)")
                } else if (it.startsWith("disconnected")) {
                    // The reason only (no content): a dropped upload must not be silent (2026-12-18).
                    Log.i(TAG, "hub $it")
                }
                notifyState()
            },
            acks = true,
            urls = { tailnet?.route(config.urls) ?: config.urls },
            onAnnounce = { info, sender ->
                // Another device sending what this phone already holds (Samsung's clipboard sync
                // gave it our copy first) is no news here.
                if (client?.isCurrentImage(info.id) != true) notices?.incoming(info, sender)
            },
            member = GroupStore(this).member(
                config,
                rekeyed = { main.post { onNewGroupKey() } },
                removed = { main.post { onRemovedFromGroup() } },
            ),
            onNote = { Log.w(TAG, it) },
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        followTailnetSetting()
        if (embedded) {
            HelperManager.get(this).start()
        } else {
            bindHelper() // again, in case the permission was granted after we started
        }
        return START_STICKY
    }

    override fun onDestroy() {
        destroyed = true
        main.removeCallbacks(rebind)
        main.removeCallbacks(pauseDue)
        main.removeCallbacks(holdExpired)
        main.removeCallbacks(startHub)
        tailnet?.let {
            it.removeListener(tailnetChanged)
            it.stop()
        }
        runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(network) }
        runCatching { unregisterReceiver(unlocked) }
        if (embedded) {
            HelperLink.removeListener(embeddedListener)
            HelperManager.get(this).removeListener(managerChanged)
            HelperManager.get(this).stop()
            // The helper process keeps running (cheap, idle) so sync resumes at once next time.
        } else {
            Shizuku.removeBinderReceivedListener(shizukuStarted)
            Shizuku.removeBinderDeadListener(shizukuDied)
            runCatching { Shizuku.unbindUserService(helperArgs, helperConnection, true) }
        }
        client?.close()
        reader.shutdown()
        super.onDestroy()
    }

    private fun bindHelper() {
        if (embedded || helperUp || destroyed || client == null) return
        try {
            if (Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
                Shizuku.bindUserService(helperArgs, helperConnection)
            }
        } catch (e: Exception) {
            Log.w(TAG, "Shizuku unavailable: ${e.javaClass.simpleName}")
        }
        // A bind that is lost reports nothing: look again until the helper is there (B29).
        bindHelperLater()
        notifyState()
    }

    private fun bindHelperLater() {
        if (destroyed) return
        main.removeCallbacks(rebind)
        main.postDelayed(rebind, helperRetry.nextDelayMs())
    }

    /** What the notification should say now; asks to be called again when "paused" becomes due. */
    private fun statusLines(): StatusLines {
        main.removeCallbacks(pauseDue)
        val wait = pauseGate.update(helperUp)
        if (wait != null && wait > 0 && !destroyed) main.postDelayed(pauseDue, wait)
        val reason = when {
            wait != 0L -> null
            !embedded -> "start Shizuku"
            else -> HelperManager.get(this).let { DownReason.of(it.state, it.failure).text }
        }
        return StatusLines.of(reason, hubStatus)
    }

    private fun notification(lines: StatusLines): Notification {
        shown = lines
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        // An activity, not a service: only a focused window may read the clipboard without the helper.
        val send = PendingIntent.getActivity(
            this, 1,
            Intent(this, TrampolineActivity::class.java).setAction(TrampolineActivity.SEND)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_clip)
            .setContentTitle(lines.title)
            .setContentText(lines.text)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Send clipboard now", send).build())
            .setOnlyAlertOnce(true)
            .setOngoing(true)
            .build()
    }

    /** The image notice: low importance, no sound, silent on the lock screen's icon row. */
    private fun showImageNotice(title: String, text: String, autoCancelMs: Long?) {
        if (destroyed) return
        val open = PendingIntent.getActivity(this, 2, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val builder = Notification.Builder(this, IMAGE_CHANNEL)
            .setSmallIcon(R.drawable.ic_clip)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(open)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_PROGRESS)
            .setAutoCancel(true)
        if (autoCancelMs != null) builder.setTimeoutAfter(autoCancelMs) else builder.setProgress(0, 0, true)
        runCatching { getSystemService(NotificationManager::class.java).notify(IMAGE_NOTIFICATION, builder.build()) }
            .onFailure { Log.w(TAG, "image notice failed: ${it.javaClass.simpleName}") }
        Log.i(TAG, "image notice: $title")
    }

    private fun notifyState() {
        // Hub status and helper events arrive on other threads; the gate lives on the main one.
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post { notifyState() }
            return
        }
        if (destroyed) return
        val lines = statusLines()
        if (lines == shown) return
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification(lines))
        Log.i(TAG, "notification: ${lines.title}")
    }

    companion object {
        private const val TAG = "clipsync"
        private const val CHANNEL = "status"
        private const val NOTIFICATION = 1
        private const val IMAGE_CHANNEL = "images"
        private const val IMAGE_NOTIFICATION = 2
        private const val REMOVED_NOTIFICATION = 9 // 7 and 8 are taken (Tailscale, helper pairing)
        private const val TAILNET_WAIT_MS = 10_000L

        fun start(context: Context) = context.startForegroundService(Intent(context, SyncService::class.java))
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (Resume.afterBroadcast(intent.action, ConfigStore(context).serviceEnabled)) {
            SyncService.start(context)
        }
    }
}
