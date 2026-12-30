package app.clipsync.android.tailnet

import com.google.gson.Gson
import java.net.URI
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

// The built-in Tailscale node, the parts with no Android and no native code in them.
// docs/design/embedded-tailscale.md

/** What the Go bridge reports (android/tsbridge, type Status). */
data class NodeStatus(
    val state: String = "",
    val authUrl: String = "",
    /** Unix seconds; 0 when the node key does not expire. */
    val keyExpiry: Long = 0,
    val ip: String = "",
    val name: String = "",
    val error: String = "",
    val dialError: String = "",
) {
    /** The machine name alone, as the admin page lists it. */
    val machine: String get() = name.substringBefore('.')

    override fun toString() = "NodeStatus($state)" // never the sign-in URL

    companion object {
        // Gson leaves a missing string null despite the Kotlin type, so read through a nullable twin.
        private class Wire(
            val state: String?, val authUrl: String?, val keyExpiry: Long?, val ip: String?,
            val name: String?, val error: String?, val dialError: String?,
        )

        fun parse(json: String): NodeStatus = runCatching {
            val w = Gson().fromJson(json, Wire::class.java)
            NodeStatus(
                w.state.orEmpty(), w.authUrl.orEmpty(), w.keyExpiry ?: 0, w.ip.orEmpty(),
                w.name.orEmpty(), w.error.orEmpty(), w.dialError.orEmpty(),
            )
        }.getOrDefault(NodeStatus())
    }
}

/** Problems the Tailscale setup can show: one sentence, and why with what to do. */
enum class TailnetProblem(val sentence: String, val why: String) {
    NO_BROWSER(
        "No web browser found.",
        "Signing in needs a browser. Install or enable one (Chrome, Samsung Internet), or use an auth key instead.",
    ),
    SIGN_IN_CANCELLED(
        "Sign-in was not finished.",
        "The sign-in page was closed before Tailscale confirmed this device. Nothing changed; try again.",
    ),
    NO_NETWORK(
        "Cannot reach Tailscale.",
        "Check that this device is online (Wi-Fi or mobile data), then try again.",
    ),
    KEY_FORMAT(
        "That is not an auth key.",
        "An auth key starts with \"tskey-auth-\". Copy the whole key, with no spaces.",
    ),
    BAD_KEY(
        "Tailscale refused the key.",
        "It may be mistyped, expired, revoked, or already used (a key with Reusable off works once). Generate a new one.",
    ),
    START_FAILED(
        "The built-in Tailscale could not start.",
        "Restart clipsync. Until then it uses the Tailscale app, if that is connected.",
    ),
}

/** Where the built-in Tailscale node is, for the UI. */
enum class TailnetPhase {
    /** The built-in node is not in use; the app dials the hub as before. */
    OFF,
    CONNECTING,
    /** Never signed in: onboarding. */
    NEEDS_SIGN_IN,
    /** Was signed in; the key expired or the device was removed. */
    SIGN_IN_AGAIN,
    /** An admin has to approve the device. */
    NEEDS_APPROVAL,
    CONNECTED,
    FAILED,
}

/** The phase from the setting, the node's status and what the app saw. */
fun phaseOf(enabled: Boolean, status: NodeStatus?, joined: Boolean, startFailed: Boolean): TailnetPhase = when {
    !enabled -> TailnetPhase.OFF
    startFailed -> TailnetPhase.FAILED
    status == null -> TailnetPhase.CONNECTING
    status.state == "Running" -> TailnetPhase.CONNECTED
    status.state == "NeedsMachineAuth" -> TailnetPhase.NEEDS_APPROVAL
    status.state == "NeedsLogin" -> if (joined) TailnetPhase.SIGN_IN_AGAIN else TailnetPhase.NEEDS_SIGN_IN
    else -> TailnetPhase.CONNECTING
}

/** One line for the main screen. */
fun tailnetLine(phase: TailnetPhase, status: NodeStatus?): String = when (phase) {
    TailnetPhase.OFF -> "Off: clipsync uses the Tailscale app."
    TailnetPhase.CONNECTING -> "Connecting…"
    TailnetPhase.NEEDS_SIGN_IN -> "Not signed in yet. Until then clipsync uses the Tailscale app."
    TailnetPhase.SIGN_IN_AGAIN -> "Sign in again: Tailscale no longer accepts this device (key expired or device removed)."
    TailnetPhase.NEEDS_APPROVAL -> "Waiting for approval: approve this device in the Tailscale admin page (Machines)."
    TailnetPhase.CONNECTED -> "Connected" + status?.machine?.takeIf { it.isNotEmpty() }?.let { " as $it" }.orEmpty() + "."
    TailnetPhase.FAILED -> TailnetProblem.START_FAILED.sentence
}

private val AUTH_KEY = Regex("tskey-auth-[A-Za-z0-9_-]{6,}")

/** The pasted key, trimmed, or null when it cannot be an auth key. */
fun cleanAuthKey(pasted: String): String? = pasted.trim().takeIf { AUTH_KEY.matches(it) }

/** A server message that is safe to show: no key and no link in it. */
fun redact(message: String): String =
    message.replace(Regex("tskey-[A-Za-z0-9_-]+"), "tskey-…").replace(Regex("https?://\\S+"), "…").take(200)

/** True for an address that only a tailnet can reach: 100.64.0.0/10, Tailscale's IPv6 range, or *.ts.net. */
fun isTailnetHost(host: String): Boolean {
    val h = host.removePrefix("[").removeSuffix("]").lowercase()
    if (h.endsWith(".ts.net")) return true
    if (h.startsWith("fd7a:115c:a1e0:")) return true
    val parts = h.split('.')
    if (parts.size != 4) return false
    val octets = parts.map { it.toIntOrNull() ?: return false }
    return octets.all { it in 0..255 } && octets[0] == 100 && octets[1] in 64..127
}

/** "host:port" behind a hub address, if it is a plain ws:// address on the tailnet. */
fun forwardTarget(url: String): String? {
    val uri = runCatching { URI(url) }.getOrNull() ?: return null
    // wss:// is left alone: its certificate would not match 127.0.0.1.
    if (uri.scheme != "ws") return null
    val host = uri.host ?: return null
    if (!isTailnetHost(host)) return null
    val port = if (uri.port > 0) uri.port else 80
    return "$host:$port"
}

/**
 * The addresses to try, in order: first the built-in node's loopback port for every tailnet hub
 * it forwards, then the configured addresses as before (the Tailscale app, if it is connected).
 */
fun routedUrls(urls: List<String>, ports: Map<String, Int>): List<String> {
    val local = urls.mapNotNull { url ->
        val port = forwardTarget(url)?.let(ports::get) ?: return@mapNotNull null
        val uri = URI(url)
        "ws://127.0.0.1:$port${uri.rawPath.orEmpty()}" + uri.rawQuery?.let { "?$it" }.orEmpty()
    }
    return local + urls
}

/** True for a hub URL that goes through the built-in node's local forwarder. */
fun isLoopbackUrl(url: String): Boolean = url.startsWith("ws://127.0.0.1:")

/** The name this device asks for in the tailnet. Distinct from the Tailscale app's own name. */
fun nodeHostname(model: String): String {
    val tail = model.lowercase().replace(Regex("[^a-z0-9]+"), "-").trim('-')
    return if (tail.isEmpty()) "clipsync" else "clipsync-$tail".take(63).trimEnd('-')
}

/** Whether to remind the user that the node's key will expire. */
enum class ExpiryCue {
    NONE,
    /** Show the instructions: just signed in, or "remind me later" is due. */
    SHOW,
}

/** One day in milliseconds: the reminder's snooze, and the unit of [daysUntil]. */
const val REMIND_AFTER_MS = 24 * 60 * 60 * 1000L

/** Show the expiry reminder only when connected, the key expires, and it is not done or snoozed. */
fun expiryCue(connected: Boolean, keyExpiry: Long, done: Boolean, remindAtMs: Long, nowMs: Long): ExpiryCue =
    if (!connected || keyExpiry <= 0 || done || nowMs < remindAtMs) ExpiryCue.NONE else ExpiryCue.SHOW

/** The key's expiry (seconds since 1970) as a date like "3 January 2027". */
fun expiryDate(keyExpiry: Long): String =
    SimpleDateFormat("d MMMM yyyy", Locale.UK).format(Date(keyExpiry * 1000))

/** Whole days from [nowMs] until the key expires. */
fun daysUntil(keyExpiry: Long, nowMs: Long): Long = (keyExpiry * 1000 - nowMs) / REMIND_AFTER_MS

/** Where to add it, never what to replace. [hubs] are the "host:port" targets the app forwards. */
fun accessRuleSnippet(hubs: List<String>): String {
    val targets = hubs.ifEmpty { listOf("100.x.y.z:48765") }
    val grants = targets.joinToString(",\n") { target ->
        val host = target.substringBeforeLast(':')
        val port = target.substringAfterLast(':')
        "    {\"src\": [\"tag:clipsync\"], \"dst\": [\"$host\"], \"ip\": [\"tcp:$port\"]}"
    }
    return "\"tagOwners\": {\n    \"tag:clipsync\": [\"autogroup:admin\"]\n},\n\"grants\": [\n$grants\n]"
}
