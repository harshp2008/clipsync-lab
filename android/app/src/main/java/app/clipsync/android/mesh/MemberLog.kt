package app.clipsync.android.mesh

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser

/**
 * The group's signed device list: the reading half of meshcore/members.py. This app never writes
 * an entry; it follows the list, takes a new group key from it, and notices when it was removed.
 */
class MemberLog(private val groupId: String) {
    data class Device(val id: String, val name: String, val kind: String, val sign: String, val box: String)

    private val entries = mutableListOf<JsonObject>()
    private val hashes = mutableListOf<String>()
    private val devices = linkedMapOf<String, Device>()
    private val removed = mutableMapOf<String, String>() // sign key -> id
    private val tokens = mutableListOf<String>()
    private var sealed: JsonObject? = null
    private var sealedAad = ByteArray(0)
    private var lastRemove = 0

    val size: Int get() = entries.size
    val head: String get() = hashes.lastOrNull() ?: ""
    val tokenHash: String? get() = tokens.lastOrNull()
    fun devices(): List<Device> = devices.values.toList()
    fun isListed(identity: MeshIdentity, id: String) = devices[id]?.sign == identity.sign.public
    fun isRemoved(identity: MeshIdentity) =
        devices.values.none { it.sign == identity.sign.public } && identity.sign.public in removed

    fun toJson(): String = JsonArray().apply { entries.forEach { add(it) } }.toString()

    /** Checks one entry and takes it in; throws [MeshException] and changes nothing if it is not valid. */
    private fun append(entry: JsonObject) {
        if (size >= MAX_ENTRIES) throw MeshException("the device list is full")
        val body = MeshCrypto.unb64(entry.text("b"))
        val data = try {
            JsonParser.parseString(String(body, Charsets.UTF_8)).asJsonObject
        } catch (e: RuntimeException) {
            throw MeshException("invalid entry", e)
        }
        if (data.int("v") != 1) throw MeshException("entry of an unknown version")
        if (data.int("n") != size + 1 || data.text("prev") != head) throw MeshException("entry out of order")
        val op = data.text("op")
        val device = if (op == "create" || op == "add") device(data) else null
        val signer = when {
            op == "create" -> device!!.takeIf { size == 0 } ?: throw MeshException("the list exists already")
            else -> devices[data.text("by")] ?: throw MeshException("entry by a device that is not in the group")
        }
        val signed = "meshcore-log-1\u0000$groupId\u0000".toByteArray() + body
        if (!MeshCrypto.verify(signer.sign, entry.text("s"), signed)) throw MeshException("bad signature")
        when (op) {
            "create", "add" -> {
                if (devices.containsKey(device!!.id) || devices.values.any { it.sign == device.sign }) {
                    throw MeshException("that device is in the list already")
                }
                if (op == "create") tokens += hash(data)
                devices[device.id] = device
                removed.values.removeAll { it == device.id }
                removed.remove(device.sign)
            }
            "remove" -> {
                val gone = data.text("id")
                val token = hash(data)
                val boxes = data.get("sealed")?.takeIf { it.isJsonObject } ?: throw MeshException("invalid removal")
                if (gone == signer.id || token in tokens) throw MeshException("invalid removal")
                devices.remove(gone)?.let { removed[it.sign] = gone }
                tokens += token
                sealed = boxes.asJsonObject
                sealedAad = "meshcore-log-1 seal\u0000$groupId\u0000${size + 1}\u0000$head".toByteArray()
                lastRemove = size + 1
            }
            else -> throw MeshException("unknown entry")
        }
        entries += entry
        hashes += MeshCrypto.hex(MeshCrypto.sha256(body))
    }

    /** The token and key of the last removal, sealed to this device. */
    fun secretsFor(id: String, identity: MeshIdentity): Pair<String, String> {
        val mine = sealed?.get(id)?.takeIf { it.isJsonObject }?.asJsonObject
            ?: throw MeshException("the new key is not for this device")
        val plain = MeshCrypto.unseal(identity.box, mine.text("pk"), mine.text("box"), sealedAad)
        val data = JsonParser.parseString(String(plain, Charsets.UTF_8)).asJsonObject
        val token = data.text("token")
        if (tokenHash(token) != tokenHash) throw MeshException("the new token does not match the list")
        return token to data.text("e2e_key")
    }

    /** Whoever started the list held the group's key, which the hub does not have. */
    private fun startedWith(e2eKey: String): Boolean {
        val first = entries.firstOrNull() ?: return false
        val proof = first.get("p")?.takeIf { it.isJsonPrimitive }?.asString ?: return false
        return MeshCrypto.same(proof, keyProof(e2eKey, groupId, MeshCrypto.unb64(first.text("b"))))
    }

    /**
     * The hub's [offered] list, checked against ours. Returns the list to go on with (this one if
     * the offered one is not newer). A first list must be from a holder of our key and token. Two
     * lists that grew apart: the hub's, unless a device was removed on our side.
     */
    fun follow(offered: List<JsonObject>, token: String, e2eKey: String): MemberLog {
        if (offered.size > MAX_ENTRIES) throw MeshException("the device list is too long")
        val common = entries.zip(offered).takeWhile { (a, b) -> a.get("b") == b.get("b") }.size
        if (common == offered.size) return this
        val next = MemberLog(groupId)
        offered.forEach { next.append(it) }
        if (size == 0) {
            if (!next.startedWith(e2eKey) || next.tokenHash != tokenHash(token)) {
                throw MeshException("this device list does not belong to our group")
            }
        } else if (common < size && (common == 0 || lastRemove > common || next.tokenHash != tokenHash)) {
            throw MeshException("this device list and ours grew apart")
        }
        return next
    }

    companion object {
        private const val MAX_ENTRIES = 500
        private val HASH = Regex("[0-9a-f]{64}")
        private val ID = Regex("[a-z0-9][a-z0-9._-]{0,62}")

        fun tokenHash(token: String) = MeshCrypto.hex(MeshCrypto.sha256(token.toByteArray()))

        /** A list from our own storage, or from the approving device: both are trusted as a start. */
        fun of(groupId: String, entries: List<JsonObject>): MemberLog =
            MemberLog(groupId).also { log -> entries.forEach { log.append(it) } }

        fun parse(groupId: String, json: String): MemberLog = try {
            of(groupId, JsonParser.parseString(json).asJsonArray.map { it.asJsonObject })
        } catch (e: MeshException) {
            throw e
        } catch (e: RuntimeException) {
            throw MeshException("invalid device list", e)
        }

        fun keyProof(e2eKey: String, groupId: String, body: ByteArray): String = MeshCrypto.b64(
            MeshCrypto.hmac(
                MeshCrypto.hkdf(
                    e2eKey.toByteArray(), MeshCrypto.sha256(groupId.toByteArray()),
                    "meshcore-log-1 proof".toByteArray(),
                ),
                body,
            ),
        )

        /** What a device that asks to be listed proves the group key over. */
        fun helloText(info: String, head: String) = "hello\u0000$info\u0000$head".toByteArray()

        /** What a device with an old token signs on the hub's /group path. */
        fun challenge(groupId: String, nonce: String) = "meshcore-group-1\u0000$groupId\u0000$nonce".toByteArray()

        private fun JsonObject.int(name: String): Int? =
            get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asInt

        private fun hash(data: JsonObject) =
            data.text("token").also { if (!HASH.matches(it)) throw MeshException("invalid token hash") }

        private fun device(data: JsonObject): Device {
            val d = data.get("device")?.takeIf { it.isJsonObject }?.asJsonObject ?: throw MeshException("invalid device")
            if (!ID.matches(d.text("id")) || d.text("role") != "device") throw MeshException("invalid device")
            MeshCrypto.publicKey(d.text("sign"))
            MeshCrypto.publicKey(d.text("box"))
            return Device(d.text("id"), d.text("name"), d.text("kind"), d.text("sign"), d.text("box"))
        }
    }
}
