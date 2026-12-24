package app.clipsync.android.mesh

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/** The two hub paths that need no token: `/pair` (join) and `/group` (catch up). Blocking calls. */
object GroupClient {
    private const val CONNECT_S = 5L

    /** What a socket told us, in order. [text] null: it ended, with [http] if the hub refused it. */
    private class Event(val socket: WebSocket, val text: String?, val http: Int? = null)

    private class Listener(private val out: LinkedBlockingQueue<Event>, private val hello: String?) : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            hello?.let(webSocket::send)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            out.add(Event(webSocket, text))
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
            out.add(Event(webSocket, null))
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            out.add(Event(webSocket, null, response?.code))
        }
    }

    private fun http() = OkHttpClient.Builder()
        .connectTimeout(CONNECT_S, TimeUnit.SECONDS)
        .readTimeout(CONNECT_S, TimeUnit.SECONDS)
        .build()

    private fun path(url: String, path: String) = url.trimEnd('/') + path

    private fun json(text: String): JsonObject? =
        runCatching { JsonParser.parseString(text).asJsonObject }.getOrNull()

    /**
     * Wait on every one of [urls] until a device of the group approves the code; the first grant
     * wins. Returns it with the address that answered. Interrupt the thread to give up.
     */
    fun join(urls: List<String>, joiner: Joiner, say: (String) -> Unit): Pair<Grant, String> {
        val http = http()
        val events = LinkedBlockingQueue<Event>()
        val open = urls.distinct().associateBy { url ->
            http.newWebSocket(Request.Builder().url(path(url, "/pair")).build(), Listener(events, joiner.openMessage()))
        }.toMutableMap()
        val all = open.keys.toList()
        var oldBuild = false
        try {
            while (open.isNotEmpty()) {
                val event = events.poll(maxOf(1, joiner.remainingMs), TimeUnit.MILLISECONDS)
                    ?: throw MeshException("Nobody approved the code in time. Start again.")
                val url = open[event.socket] ?: continue
                if (event.text == null) {
                    open.remove(event.socket)
                    if (event.http == 403) oldBuild = true
                    continue
                }
                val message = json(event.text) ?: continue
                when (message.get("step")?.asString) {
                    "accept" -> try {
                        say("Checking the code…")
                        event.socket.send(joiner.onAccept(message))
                        say("The code is right. Receiving the group…")
                    } catch (e: WrongCode) {
                        event.socket.send(joiner.rejectMessage())
                        if (e.left <= 0) throw MeshException("Too many wrong codes. Start again.")
                        say("A device tried a wrong code (${e.left} tries left).")
                    }
                    "grant" -> {
                        val grant = joiner.onGrant(message)
                        event.socket.send(joiner.doneMessage())
                        event.socket.close(1000, null) // after what is queued
                        return grant to url
                    }
                }
            }
        } finally {
            all.forEach { if (it in open) it.close(1000, null) }
            http.dispatcher.executorService.shutdown()
        }
        throw MeshException(
            if (oldBuild) "The hub there is an older version that cannot add devices. Update it, or use the address of a laptop of the group."
            else "No clipsync answered at that address. Is the laptop on, and on the same network or tailnet?",
        )
    }

    /**
     * Our token is refused, maybe because the group's key was replaced while we were away: prove
     * who we are with our own key and get the list. Null when the hub does not know this device.
     */
    fun catchUp(url: String, groupId: String, identity: MeshIdentity): List<JsonObject>? {
        val http = http()
        val events = LinkedBlockingQueue<Event>()
        val socket = http.newWebSocket(Request.Builder().url(path(url, "/group")).build(), Listener(events, null))
        fun next(): JsonObject? = events.poll(2 * CONNECT_S, TimeUnit.SECONDS)?.text?.let(::json)
        try {
            val nonce = next()?.text("nonce") ?: return null
            socket.send(
                JsonObject().apply {
                    addProperty("type", "group_auth")
                    addProperty("v", 1)
                    addProperty("group", groupId)
                    addProperty("key", identity.sign.public)
                    addProperty("sig", identity.sign.sign(MemberLog.challenge(groupId, nonce)))
                }.toString(),
            )
            val answer = next() ?: return null
            return GroupMessages.entries(answer)
        } finally {
            socket.close(1000, null)
            http.dispatcher.executorService.shutdown()
        }
    }
}

/** The device-list messages on the normal connection (meshcore/messages.py, "group_*"). */
object GroupMessages {
    fun sub(log: MemberLog): String =
        """{"type":"group_sub","v":1,"n":${log.size},"head":"${log.head}"}"""

    fun hello(info: String, head: String, e2eKey: String, groupId: String): String = JsonObject().apply {
        addProperty("type", "group_hello")
        addProperty("v", 1)
        addProperty("info", info)
        addProperty("p", MemberLog.keyProof(e2eKey, groupId, MemberLog.helloText(info, head)))
    }.toString()

    /** The entries of a "group_log" message, or null if [message] is another one. */
    fun entries(message: JsonObject): List<JsonObject>? {
        if (message.get("type")?.asString != "group_log") return null
        return (message.get("entries") as? JsonArray)?.map { it as? JsonObject ?: return null }
    }
}

/**
 * This device in the group's device list, as [app.clipsync.android.net.HubClient] sees it: what
 * to send, and what follows from what the hub sends. Kept apart from Android for the tests.
 */
class GroupMember(
    private val groupId: String,
    private val deviceId: String,
    private val name: String,
    private val kind: String,
    private val identity: MeshIdentity,
    private var token: String,
    private var e2eKey: String,
    private var log: MemberLog,
    /** Keep the newer list together with the token and key that belong to it (in one step). */
    private val save: (log: MemberLog, token: String, e2eKey: String) -> Unit,
    /** The group has a new token and key, saved already: connect with them. */
    private val rekeyed: () -> Unit,
    /** This device was taken out of the group. */
    private val removed: () -> Unit,
) {
    val isRemoved: Boolean @Synchronized get() = log.isRemoved(identity)
    fun devices(): List<MemberLog.Device> = synchronized(this) { log.devices() }

    @Synchronized
    fun onConnected(): String = GroupMessages.sub(log)

    /** Our answer to a device-list message from the hub, if there is one. */
    @Synchronized
    fun onMessage(message: JsonObject): String? {
        val type = message.get("type")?.takeIf { it.isJsonPrimitive }?.asString
        if (type != "group_log" && type != "group_head") return null
        GroupMessages.entries(message)?.let(::follow)
        if (log.size == 0 || log.isRemoved(identity) || log.tokenHash != MemberLog.tokenHash(token)) return null
        if (log.devices().any { it.id == Joiner.cleanId(deviceId) }) return null
        // A device with a manual config: a laptop of the group adds it, on proof of the group key.
        if (Joiner.cleanId(deviceId) != deviceId) return null
        return GroupMessages.hello(Joiner.info(deviceId, name, kind, identity), log.head, e2eKey, groupId)
    }

    /** The hub at [url] refused our token. Blocking. True if the list told us something new. */
    fun onRefused(url: String): Boolean {
        if (synchronized(this) { !log.isListed(identity, deviceId) }) return false
        val entries = GroupClient.catchUp(url, groupId, identity) ?: return false
        return synchronized(this) { follow(entries) }
    }

    private fun follow(entries: List<JsonObject>): Boolean {
        val next = log.follow(entries, token, e2eKey)
        if (next === log) return false
        val fresh = next.tokenHash != MemberLog.tokenHash(token)
        // Open the new key before anything is saved: a list we cannot use must not replace ours.
        val secrets = if (fresh && next.isListed(identity, deviceId)) next.secretsFor(deviceId, identity) else null
        log = next
        if (secrets != null) {
            token = secrets.first
            e2eKey = secrets.second
        }
        save(next, token, e2eKey)
        if (next.isRemoved(identity)) removed() else if (secrets != null) rekeyed()
        return true
    }
}
