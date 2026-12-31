package app.clipsync.android.mesh

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.security.SecureRandom

/** The code was wrong; [left] more tries. */
class WrongCode(val left: Int) : Exception("wrong code ($left tries left)")

/**
 * The new device's side of joining a group, message by message: a port of the Joiner in
 * meshcore/pairing.py ("meshcore pair 1", docs/design/easy-setup.md section 3). One object is one
 * code: ten minutes, one join, five wrong tries. No Android and no network code here.
 */
class Joiner(
    val info: String,
    private val signKey: MeshKey,
    private val clockMs: () -> Long = { System.nanoTime() / 1_000_000 },
    val code: String = newCode(),
    val room: String = MeshCrypto.randomHex(16),
    private val key: MeshKey = MeshKey.generate(),
    private val rounds: Int = PBKDF2_ROUNDS,
) {
    private val deadline = clockMs() + LIFETIME_MS
    private var session: Session? = null
    var triesLeft = MAX_WRONG_CODES
        private set
    private var spent = false

    val public: String get() = key.public
    val remainingMs: Long get() = maxOf(0, deadline - clockMs())

    override fun toString() = "Joiner(...)" // never the code

    private class Session(val transcript: ByteArray, secret: ByteArray) {
        private fun derive(secret: ByteArray, label: String) =
            MeshCrypto.hkdf(secret, transcript, "meshcore-pair-1 $label".toByteArray())

        val macA = MeshCrypto.b64(MeshCrypto.hmac(derive(secret, "mac-a"), transcript))
        val macJ = MeshCrypto.b64(MeshCrypto.hmac(derive(secret, "mac-j"), transcript))
        val macDone = MeshCrypto.b64(MeshCrypto.hmac(derive(secret, "mac-done"), transcript))
        val seal = derive(secret, "seal-j")
    }

    fun openMessage(): String = JsonObject().apply {
        addProperty("type", "pair_open")
        addProperty("v", 1)
        addProperty("alg", ALG)
        addProperty("room", room)
        addProperty("pk", public)
        addProperty("info", info)
    }.toString()

    private fun checkUsable() {
        if (spent || triesLeft <= 0) throw MeshException("This code is used up. Start again.")
        if (remainingMs <= 0) throw MeshException("This code has expired. Start again.")
    }

    /**
     * The approving device says it knows the code: check it and return our answer. Slow on purpose
     * (PBKDF2): not for the UI thread. Throws [WrongCode]; send [rejectMessage] then.
     */
    fun onAccept(message: JsonObject): String {
        checkUsable()
        triesLeft-- // before the check: giving up half way has used a try
        val peer = message.text("pk")
        MeshCrypto.publicKey(peer)
        val transcript = MeshCrypto.sha256(
            lengthPrefixed("meshcore-pair-1", ALG, room, public, peer, info),
        )
        val secret = key.exchange(peer) + MeshCrypto.pbkdf2(code, transcript, rounds)
        val found = Session(transcript, secret)
        if (!MeshCrypto.same(message.text("mac"), found.macA)) throw WrongCode(triesLeft)
        session = found
        return JsonObject().apply {
            addProperty("step", "confirm")
            addProperty("mac", found.macJ)
            addProperty("sig", signKey.sign(transcript))
        }.toString()
    }

    fun rejectMessage(): String = """{"step":"reject","left":$triesLeft}"""

    /** Opens the group's data. The code is spent, whatever comes of it. */
    fun onGrant(message: JsonObject): Grant {
        checkUsable()
        val s = session ?: throw MeshException("Unexpected answer from the other device.")
        spent = true
        val plain = MeshCrypto.open(s.seal, message.text("box"), s.transcript)
        return Grant.parse(String(plain, Charsets.UTF_8))
    }

    fun doneMessage(): String = """{"step":"done","mac":"${session!!.macDone}"}"""

    companion object {
        const val ALG = "p256-pbkdf2-1"
        const val PBKDF2_ROUNDS = 600_000
        const val LIFETIME_MS = 600_000L
        const val MAX_WRONG_CODES = 5
        private const val ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

        fun newCode(): String = SecureRandom().let { r -> String(CharArray(8) { ALPHABET[r.nextInt(ALPHABET.length)] }) }

        /** "ABCD-EFGH", as the approving person types it. */
        fun shown(code: String) = code.take(4) + "-" + code.drop(4)

        private fun lengthPrefixed(vararg parts: String): ByteArray = parts.fold(ByteArray(0)) { all, part ->
            val raw = part.toByteArray(Charsets.UTF_8)
            all + byteArrayOf((raw.size shr 24).toByte(), (raw.size shr 16).toByte(), (raw.size shr 8).toByte(), raw.size.toByte()) + raw
        }

        /** What this device says about itself (meshcore's device record). */
        fun info(deviceId: String, name: String, kind: String, identity: MeshIdentity): String = JsonObject().apply {
            add("addrs", com.google.gson.JsonArray())
            addProperty("box", identity.box.public)
            addProperty("id", cleanId(deviceId))
            addProperty("kind", kind)
            addProperty("name", cleanName(name))
            addProperty("role", "device")
            addProperty("sign", identity.sign.public)
            addProperty("will_hub", false)
        }.toString()

        fun cleanId(text: String): String =
            text.trim().lowercase().replace(Regex("[^a-z0-9._-]+"), "-").trim('-', '.', '_').take(40)
                .trimEnd('-', '.', '_').ifEmpty { "device" }

        fun cleanName(text: String): String =
            text.filter { !it.isISOControl() }.trim().take(40).ifEmpty { "Android device" }
    }
}

/** A text field that must be there. */
internal fun JsonObject.text(name: String): String {
    val value = get(name)
    if (value == null || !value.isJsonPrimitive || !value.asJsonPrimitive.isString) {
        throw MeshException("Unexpected answer from the other device.")
    }
    return value.asString
}

/** The group, as the approving device sealed it for us. Holds the group's secrets. */
class Grant(
    val group: String,
    val token: String,
    val e2eKey: String,
    val deviceId: String,
    val approvedBy: String,
    /** The approver's own server answered (not a hub in between): it can be used as a hub. */
    val viaApprover: Boolean,
    /** Hub addresses, "ws://host:port/", the relay first. */
    val urls: List<String>,
    /** The signed device list as it was sent, for [MemberLog]. */
    val log: List<JsonObject>,
) {
    override fun toString() = "Grant(group=$group, deviceId=$deviceId)" // never the secrets

    companion object {
        fun parse(json: String): Grant = try {
            val o = JsonParser.parseString(json).asJsonObject
            if (o.get("v")?.asInt != 1) throw MeshException("The other device runs a newer version. Update this app.")
            Grant(
                group = o.text("group"),
                token = o.text("token"),
                e2eKey = o.text("e2e_key"),
                deviceId = o.text("device_id"),
                approvedBy = o.get("by")?.asString ?: "",
                viaApprover = o.get("via")?.asString == "self",
                urls = urls(o),
                log = o.get("log")?.takeIf { it.isJsonArray }?.asJsonArray?.map { it.asJsonObject } ?: emptyList(),
            )
        } catch (e: MeshException) {
            throw e
        } catch (e: RuntimeException) { // gson: not an object, a wrong type
            throw MeshException("Unexpected answer from the other device.", e)
        }

        private fun urls(o: JsonObject): List<String> {
            val found = mutableListOf<String>()
            o.get("relay")?.takeIf { it.isJsonObject }?.asJsonObject?.get("address")?.let { found += it.asString }
            o.get("peers")?.takeIf { it.isJsonArray }?.asJsonArray?.forEach { item ->
                val peer = item.asJsonObject
                if (peer.get("will_hub")?.asBoolean == false) return@forEach
                peer.get("address")?.takeIf { it.isJsonPrimitive }?.let { found += it.asString }
                peer.get("addresses")?.takeIf { it.isJsonArray }?.asJsonArray?.forEach { a ->
                    val address = a.asJsonObject
                    val host = address.get("host").asString
                    val port = address.get("port")?.asInt ?: HubAddress.DEFAULT_PORT
                    found += if (":" in host) "[$host]:$port" else "$host:$port"
                }
            }
            return found.mapNotNull { HubAddress.url(it) }.distinct()
        }
    }
}

/** Hub addresses as people type them. */
object HubAddress {
    const val DEFAULT_PORT = 48765

    /** "ws://host:port/" for "host", "host:port" or a ws:// address; null if it is none. */
    fun url(typed: String): String? {
        val rest = typed.trim().removePrefix("ws://").trimEnd('/')
        if (rest.isEmpty() || rest.any { it.isWhitespace() || it in "/?#@" }) return null
        val port = if (rest.startsWith("[")) "]:" in rest else rest.count { it == ':' } == 1
        if (!port && !rest.startsWith("[") && ':' in rest) return null // a bare IPv6 address
        return "ws://" + (if (port) rest else "$rest:$DEFAULT_PORT") + "/"
    }
}
