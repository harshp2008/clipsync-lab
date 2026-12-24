package app.clipsync.android

import android.content.Context
import app.clipsync.android.mesh.Grant
import app.clipsync.android.mesh.GroupMember
import app.clipsync.android.mesh.MemberLog
import app.clipsync.android.mesh.MeshException
import app.clipsync.android.mesh.MeshIdentity
import app.clipsync.android.mesh.MeshKey
import app.clipsync.android.net.HubConfig

/** What this device keeps of its group: its two long-term keys (Keystore-wrapped) and the device list. */
class GroupStore(context: Context) {
    private val store = ConfigStore(context)

    fun identity(): MeshIdentity = synchronized(LOCK) { MeshIdentity(key("sign_key"), key("box_key")) }

    private fun key(name: String): MeshKey =
        store.secret(name)?.let { runCatching { MeshKey.load(it) }.getOrNull() }
            ?: MeshKey.generate().also { store.setSecret(name, it.dump()) }

    private fun log(groupId: String): MemberLog = try {
        store.groupLog?.let { MemberLog.parse(groupId, it) } ?: MemberLog(groupId)
    } catch (e: MeshException) {
        MemberLog(groupId) // of another group, or damaged: the hub sends it again
    }

    /** This device was taken out of its group: the saved settings are of no use any more. */
    fun removed(): Boolean =
        store.groupLog != null && log(store.field("group_id")).isRemoved(identity())

    fun devices(): List<MemberLog.Device> = log(store.field("group_id")).devices()

    fun member(config: HubConfig, rekeyed: () -> Unit = {}, removed: () -> Unit = {}) = GroupMember(
        config.groupId, config.deviceId, config.name, config.kind ?: "phone", identity(),
        config.token, config.e2eKey, log(config.groupId),
        save = { log, token, key -> store.saveGroup(log.toJson(), token, key) },
        rekeyed = rekeyed,
        removed = removed,
    )

    /** Save the group we were let into. [reached] is the address where the approval came in. */
    fun joined(grant: Grant, reached: String, name: String) {
        // Checked before anything is stored; it is this group's list, and we are in it.
        val log = MemberLog.of(grant.group, grant.log)
        if (grant.log.isNotEmpty() && !log.isListed(identity(), grant.deviceId)) {
            throw MeshException("The other device did not add this one to its list. Start again.")
        }
        app.clipsync.android.wire.Fernet(grant.e2eKey) // refuses a malformed key
        val urls = (if (grant.viaApprover) grant.urls + reached else listOf(reached) + grant.urls).distinct()
        store.save(urls.joinToString("\n"), grant.token, grant.e2eKey, grant.deviceId, grant.group)
        store.saveName(name)
        if (grant.log.isNotEmpty()) store.saveGroup(log.toJson(), grant.token, grant.e2eKey)
    }

    private companion object {
        val LOCK = Any()
    }
}
