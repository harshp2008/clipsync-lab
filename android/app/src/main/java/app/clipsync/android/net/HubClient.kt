package app.clipsync.android.net

import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Control
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.Incoming
import app.clipsync.android.wire.Limits
import app.clipsync.android.wire.SyncState
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

data class HubConfig(
    /** Candidate hubs, preferred first, e.g. ws://192.168.1.11:48765/ */
    val urls: List<String>,
    val token: String,
    val e2eKey: String,
    val deviceId: String,
    val name: String,
    val groupId: String,
)

/**
 * STUB hub client: connect, hello, state_sync, send and receive state frames, retry
 * with back-off over the candidate list. Not done here: the election rules (preferred
 * hub probing and failback) and UDP discovery. See docs/design/android-app.md.
 */
class HubClient(
    private val config: HubConfig,
    private val state: SyncState,
    private val onRemoteClip: (Incoming) -> Unit,
    private val onStatus: (String) -> Unit = {},
) {
    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.SECONDS)
        .pingInterval(30, TimeUnit.SECONDS)
        .build()
    private val timer = Executors.newSingleThreadScheduledExecutor()
    private var socket: WebSocket? = null
    private var retry: ScheduledFuture<*>? = null
    private var attempt = 0
    private var closed = false

    @Volatile var connected = false
        private set

    /** Bytes accepted by [publish] that are not yet on the network. */
    @Synchronized
    fun queuedBytes(): Long = socket?.queueSize() ?: 0

    @Synchronized
    fun start() {
        if (closed || socket != null) return
        val url = config.urls[attempt % config.urls.size]
        val request = Request.Builder().url(url).header("Authorization", "Bearer ${config.token}").build()
        socket = http.newWebSocket(request, Listener())
    }

    /** Send our newest copy now if connected; otherwise it goes out on reconnect. */
    @Synchronized
    fun publish(payload: ClipPayload): Boolean = sendFrame(state.onLocalCopy(payload))

    /** The read after the helper (re)attached; see [SyncState.onCatchUp]. */
    @Synchronized
    fun publishCatchUp(payload: ClipPayload, mark: Long): Boolean = sendFrame(state.onCatchUp(payload, mark))

    private fun sendFrame(frame: ByteArray?): Boolean {
        if (frame == null) return false
        if (connected) socket?.send(frame.toByteString())
        return true
    }

    /** See [SyncState.catchUpMark]. */
    fun catchUpMark() = state.catchUpMark()

    /** See [SyncState.isKnownImage]. */
    fun isKnownImage(mime: String, bytes: ByteArray) = state.isKnownImage(mime, bytes)

    /** See [SyncState.setWatched]. */
    fun setWatched(watched: Boolean) = state.setWatched(watched)

    /** See [SyncState.isSameImage]. */
    fun isSameImage(mime: String, bytes: ByteArray) = state.isSameImage(mime, bytes)

    /** See [SyncState.onUnsentChange]. */
    fun onUnsentChange() = state.onUnsentChange()

    /** Network came back: skip the back-off delay. */
    @Synchronized
    fun retryNow() {
        if (socket == null) {
            retry?.cancel(false)
            attempt = 0
            start()
        }
    }

    @Synchronized
    fun close() {
        if (closed) return
        closed = true
        connected = false
        retry?.cancel(false)
        socket?.send(Control.LEAVING)
        socket?.close(1000, null)
        socket = null
        timer.shutdown()
        http.dispatcher.executorService.shutdown()
    }

    @Synchronized
    private fun opened(ws: WebSocket) {
        if (ws !== socket) return
        // The hub only accepts state from a device that said hello, and only
        // forwards state to one that announced state_sync.
        ws.send(Control.hello(config.deviceId, config.name, config.groupId))
        ws.send(Control.STATE_SYNC)
        state.pendingFrame()?.let { ws.send(it.toByteString()) }
        connected = true
        attempt = 0
        onStatus("connected")
    }

    @Synchronized
    private fun dropped(ws: WebSocket, why: String) {
        if (ws !== socket || closed) return
        socket = null
        val worked = connected
        connected = false
        onStatus("disconnected: $why")
        val delay = BACKOFF_SECONDS[minOf(attempt, BACKOFF_SECONDS.size - 1)]
        // After a link that worked, the preferred address first again: a hub drops us
        // when it hands the role back (B30). After a failed attempt, the next address.
        if (!worked) attempt++
        retry = timer.schedule({ start() }, delay, TimeUnit.SECONDS)
    }

    private inner class Listener : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) = opened(webSocket)

        override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
            state.receive(bytes.toByteArray())?.let(onRemoteClip)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            // Roster frames are not needed by a member that never hubs.
            if (text == Control.LEAVING) {
                webSocket.close(1000, null)
                dropped(webSocket, "hub leaving")
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
            dropped(webSocket, "closed $code $reason")
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) =
            dropped(webSocket, "closed $code")

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) =
            dropped(webSocket, response?.let { "HTTP ${it.code}" } ?: t.javaClass.simpleName)
    }

    private companion object {
        val BACKOFF_SECONDS = longArrayOf(1, 2, 5, 10, 30)
    }
}

/** Mom mode and the tiles: connect, do one thing, disconnect. Blocking; not for the UI thread. */
object OneShot {
    private const val SNAPSHOT_WAIT_MS = 1500L

    fun fetch(config: HubConfig, timeoutMs: Long = 5000): ClipPayload? {
        val received = LinkedBlockingQueue<ClipPayload>()
        val client = HubClient(config, state(config), { clip -> clip.payload?.let { received.offer(it) } })
        return try {
            client.start()
            received.poll(timeoutMs, TimeUnit.MILLISECONDS)
        } finally {
            client.close()
        }
    }

    /** True once the clip has left this device (or the hub already holds exactly it). */
    fun send(config: HubConfig, payload: ClipPayload, timeoutMs: Long = 5000): Boolean {
        if (payload.kind == "image" && payload.body.size > Limits.MAX_IMAGE_BYTES) return false
        val open = CountDownLatch(1)
        val snapshot = CountDownLatch(1)
        val client = HubClient(
            config,
            state(config),
            { snapshot.countDown() },
            { if (it == "connected") open.countDown() },
        )
        return try {
            client.start()
            if (!open.await(timeoutMs, TimeUnit.MILLISECONDS)) return false
            // Let the hub's current value arrive first so our version is newer than it.
            snapshot.await(SNAPSHOT_WAIT_MS, TimeUnit.MILLISECONDS)
            client.publish(payload)
            val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
            while (client.queuedBytes() > 0 && System.nanoTime() < deadline) Thread.sleep(10)
            client.connected && client.queuedBytes() == 0L
        } finally {
            client.close()
        }
    }

    private fun state(config: HubConfig) = SyncState(config.deviceId, Fernet(config.e2eKey))
}
