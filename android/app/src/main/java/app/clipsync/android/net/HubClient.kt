package app.clipsync.android.net

import app.clipsync.android.mesh.GroupMember
import app.clipsync.android.mesh.MeshException
import app.clipsync.android.wire.AckEvent
import app.clipsync.android.wire.Announce
import app.clipsync.android.wire.DataEnvelope
import app.clipsync.android.wire.FernetException
import app.clipsync.android.wire.Acks
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Coming
import app.clipsync.android.wire.Control
import app.clipsync.android.wire.DeliveryTracker
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.Incoming
import app.clipsync.android.wire.Limits
import app.clipsync.android.wire.StateFrame
import app.clipsync.android.wire.StateVersion
import app.clipsync.android.wire.SyncState
import com.google.gson.JsonParser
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
    /** "phone" or "tablet" for the group's device list; null says nothing. */
    val kind: String? = null,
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
    /**
     * Opt in to delivery acks: the caller confirms with [ack] every clip it applies, and our
     * own clips are sent again until confirmed. Off for the one-shot tile connections.
     */
    private val acks: Boolean = false,
    /** The addresses to try, asked at every attempt (the built-in Tailscale adds loopback ones). */
    private val urls: () -> List<String> = { config.urls },
    /** An image announced on the data channel (2026-12-18 notice), with its sender. */
    private val onAnnounce: (Announce, String?) -> Unit = { _, _ -> },
    /** This device in the group's device list; null for the one-shot tile connections. */
    private val member: GroupMember? = null,
    /** Something for the log only: never a secret. */
    private val onNote: (String) -> Unit = {},
) {
    private val dataCipher by lazy { Fernet(config.e2eKey) }
    /** The address of the current or last attempt. */
    @Volatile var url = ""
        private set
    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        // Only the opening handshake: OkHttp switches it off on an open WebSocket. With 0 a hub
        // that never answered the upgrade left us "connecting" for good (B67).
        .readTimeout(HANDSHAKE_TIMEOUT_S, TimeUnit.SECONDS)
        .pingInterval(30, TimeUnit.SECONDS)
        .build()
    private val timer = Executors.newSingleThreadScheduledExecutor()
    private var socket: WebSocket? = null
    private var retry: ScheduledFuture<*>? = null
    private var attempt = 0
    private var closed = false
    private val delivery = DeliveryTracker({ System.nanoTime() / 1_000_000 })
    private var deliveryTimer: ScheduledFuture<*>? = null
    private var hubAcks = false
    /** The hub of this connection answered `coming_sub`: announce each upload (see [Coming]). */
    private var hubComing = false

    /** Our own clip still waiting for a confirmation, or null. */
    val unconfirmed: StateVersion?
        @Synchronized get() = delivery.pending

    @Volatile var connected = false
        private set

    /** Bytes accepted by [publish] that are not yet on the network. */
    @Synchronized
    fun queuedBytes(): Long = socket?.queueSize() ?: 0

    @Synchronized
    fun start() {
        if (closed || socket != null) return
        val candidates = urls()
        url = candidates[attempt % candidates.size]
        val request = Request.Builder().url(url).header("Authorization", "Bearer ${config.token}").build()
        socket = http.newWebSocket(request, Listener())
    }

    /** Send our newest copy now if connected; otherwise it goes out on reconnect. */
    @Synchronized
    fun publish(payload: ClipPayload): Boolean = sendFrame(state.onLocalCopy(payload), payload)

    /** The read after the helper (re)attached; see [SyncState.onCatchUp]. */
    @Synchronized
    fun publishCatchUp(payload: ClipPayload, mark: Long): Boolean = sendFrame(state.onCatchUp(payload, mark), payload)

    private fun sendFrame(frame: ByteArray?, payload: ClipPayload? = null): Boolean {
        if (frame == null) return false
        val version = StateFrame.decode(frame).version
        if (acks) delivery.published(version, frame.size)
        if (connected) {
            // Only for a frame that really goes out, so no device waits for an image that never comes.
            if (acks && payload != null) announce(payload)
            delivery.sent(version)
            // The early signal: same socket, just before the frame, so the hub has it first.
            if (hubComing) Coming.announce(frame)?.let { socket?.send(it) }
            socket?.send(frame.toByteString())
            if (hubAcks) watchDelivery()
        }
        return true
    }

    /**
     * Tell the group a big image is coming, just before its frame (same socket, so it arrives
     * first). Best effort: false if not sent. Images under [Announce.MIN_BYTES] get none.
     */
    @Synchronized
    fun announce(payload: ClipPayload): Boolean {
        if (payload.kind != "image" || payload.body.size < Announce.MIN_BYTES || !connected) return false
        val info = Announce(payload.contentHash(), payload.mime, payload.body.size.toLong(), config.name, null)
        return socket?.send(dataCipher.encrypt(info.encode()).toByteString()) == true
    }

    private fun data(raw: ByteArray) {
        val (sender, token) = DataEnvelope.unwrap(raw) ?: return
        val plain = try {
            dataCipher.decrypt(token)
        } catch (e: FernetException) {
            return
        } catch (e: IllegalArgumentException) {
            return
        }
        Announce.parse(plain)?.let {
            state.announced(it.id)
            onAnnounce(it, sender)
        }
    }

    /** The clip of [version] is on the clipboard: tell its author. */
    @Synchronized
    fun ack(version: StateVersion) {
        if (!acks || version.author == config.deviceId) return
        state.confirmed(version)
        if (connected && hubAcks) socket?.send(Acks.ack(version))
    }

    @Synchronized
    private fun watchDelivery() {
        deliveryTimer?.cancel(false)
        val wait = delivery.dueInMs() ?: return
        if (!closed) deliveryTimer = timer.schedule({ deliveryDue() }, wait, TimeUnit.MILLISECONDS)
    }

    @Synchronized
    private fun deliveryDue() {
        val ws = socket ?: return
        if (closed || !connected || !hubAcks) return
        when (delivery.tick(ws.queueSize())) {
            DeliveryTracker.Action.RETRANSMIT -> state.pendingFrame()?.let {
                delivery.sent(StateFrame.decode(it).version)
                ws.send(it.toByteString())
            }
            // The hub said nothing at all: the connection is probably dead without knowing it.
            DeliveryTracker.Action.RECONNECT -> {
                ws.cancel()
                dropped(ws, "no answer from the hub")
                return
            }
            null -> {}
        }
        watchDelivery()
    }

    @Synchronized
    private fun hubSaid(ws: WebSocket, event: AckEvent) {
        if (ws !== socket || !acks) return
        when (event) {
            AckEvent.Ready -> {
                hubAcks = true
                watchDelivery()
            }
            is AckEvent.Held -> delivery.held(event.id, event.waiting)
            is AckEvent.Ack -> delivery.acked(event.id, event.from)
        }
    }

    private fun groupSaid(ws: WebSocket, text: String) {
        if (member == null || "\"group_" !in text) return
        val message = runCatching { JsonParser.parseString(text).asJsonObject }.getOrNull() ?: return
        inGroup { m -> m.onMessage(message)?.let(ws::send) }
    }

    /** A device list that does not check out changes nothing; the reason goes to the log. */
    private fun inGroup(work: (GroupMember) -> Unit) {
        val m = member ?: return
        try {
            work(m)
        } catch (e: MeshException) {
            onNote("device list not used: ${e.message}")
        } catch (e: RuntimeException) { // gson: a field of a wrong type
            onNote("device list not used: ${e.javaClass.simpleName}")
        }
    }

    @Synchronized
    private fun comingReady(ws: WebSocket) {
        if (ws === socket) hubComing = true
    }

    @Synchronized
    private fun superseded() {
        state.currentVersion()?.let(delivery::superseded)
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

    /** See [SyncState.storedAs]. */
    fun storedAs(original: ClipPayload, stored: ClipPayload) = state.storedAs(original, stored)

    /** See [SyncState.isCurrentImage]. */
    fun isCurrentImage(hash: String) = state.isCurrentImage(hash)

    /** See [SyncState.isKeyboardRepost]. */
    fun isKeyboardRepost(mime: String, bytes: ByteArray) = state.isKeyboardRepost(mime, bytes)

    /** See [SyncState.wasAnnouncedImage]. */
    fun wasAnnouncedImage(mime: String, bytes: ByteArray) = state.wasAnnouncedImage(mime, bytes)

    /** Network came back: skip the back-off delay. */
    @Synchronized
    fun retryNow() {
        if (socket == null) {
            retry?.cancel(false)
            attempt = 0
            start()
        }
    }

    /**
     * The device is on another network, or back after having none. The old connection may still look
     * alive, but after an outage TCP waits about as long again as it lasted before it sends anything
     * (B53). What was under way is sent again on the new connection.
     */
    @Synchronized
    fun networkChanged() {
        if (closed) return
        retry?.cancel(false)
        socket?.cancel()
        socket = null
        connected = false
        attempt = 0
        start()
    }

    /** Leave the current address and start again from the preferred one. */
    @Synchronized
    fun reconnect() {
        if (closed) return
        retry?.cancel(false)
        socket?.send(Control.LEAVING)
        socket?.close(1000, null)
        socket = null
        connected = false
        attempt = 0
        start()
    }

    @Synchronized
    fun close() {
        if (closed) return
        closed = true
        connected = false
        retry?.cancel(false)
        deliveryTimer?.cancel(false)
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
        ws.send(Control.hello(config.deviceId, config.name, config.groupId, config.kind))
        hubAcks = false
        hubComing = false
        delivery.connected()
        // Before state_sync, so the answer comes before the hub's stored clip does.
        if (acks) ws.send(Acks.SUB)
        // An old hub ignores it and never says coming_ready: then nothing is announced.
        ws.send(Coming.SUB)
        ws.send(Control.STATE_SYNC)
        member?.let { ws.send(it.onConnected()) }
        state.pendingFrame()?.let {
            delivery.sent(StateFrame.decode(it).version)
            ws.send(it.toByteString())
        }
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
            val raw = bytes.toByteArray()
            if (DataEnvelope.isEnvelope(raw)) return data(raw)
            val clip = state.receive(raw)
            if (acks) superseded()
            clip?.let(onRemoteClip)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            // Roster frames are not needed by a member that never hubs.
            if (text == Control.LEAVING) {
                webSocket.close(1000, null)
                dropped(webSocket, "hub leaving")
            } else if (Coming.isReady(text)) {
                comingReady(webSocket)
            } else {
                val event = Acks.parse(text)
                if (event != null) hubSaid(webSocket, event) else groupSaid(webSocket, text)
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
            dropped(webSocket, "closed $code $reason")
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) =
            dropped(webSocket, "closed $code")

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            // Our token is refused: maybe the group has a new key. On OkHttp's thread, not under our lock.
            if (response?.code == 403) inGroup { it.onRefused(url) }
            dropped(webSocket, response?.let { "HTTP ${it.code}" } ?: t.javaClass.simpleName)
        }
    }

    private companion object {
        val BACKOFF_SECONDS = longArrayOf(1, 2, 5, 10, 30)
        const val HANDSHAKE_TIMEOUT_S = 10L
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
