package app.clipsync.android.mesh

import app.clipsync.android.net.HubClient
import app.clipsync.android.net.HubConfig
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * The app's side of a join, two new group keys and a removal, against real meshcore nodes. Skipped
 * unless scripts/android_join_check.py started them. The two sides take turns through files.
 */
class JoinInteropTest {
    private val dir by lazy { File(System.getenv("CLIPSYNC_JOIN_DIR")!!) }

    private fun tell(step: String, text: String = "") {
        File(dir, "$step.tmp").writeText(text)
        File(dir, "$step.tmp").renameTo(File(dir, step))
    }

    private fun await(step: String) {
        val until = System.currentTimeMillis() + 30_000
        while (!File(dir, step).exists()) {
            assertTrue("python did not reach '$step'", System.currentTimeMillis() < until)
            Thread.sleep(20)
        }
    }

    @Test
    fun joinsFollowsNewKeysAndNoticesItsRemoval() {
        val url = System.getenv("CLIPSYNC_JOIN_URL")
        assumeTrue("no Python nodes running", url != null)
        val identity = MeshIdentity(MeshKey.generate(), MeshKey.generate())
        val joiner = Joiner(Joiner.info("tab", "Tab", "tablet", identity), identity.sign)
        tell("code", joiner.code)
        val (grant, reached) = GroupClient.join(listOf("ws://127.0.0.1:1/", url!!), joiner) {}
        assertEquals(url, reached)
        assertEquals("tab", grant.deviceId)

        val events = LinkedBlockingQueue<String>()
        var log = MemberLog.of(grant.group, grant.log)
        var token = grant.token
        var key = grant.e2eKey
        fun client(): HubClient {
            val member = GroupMember(
                grant.group, grant.deviceId, "Tab", "tablet", identity, token, key, log,
                save = { l, t, k -> log = l; token = t; key = k },
                rekeyed = { events.add("rekeyed") }, removed = { events.add("removed") },
            )
            return HubClient(
                HubConfig(listOf(url), token, key, grant.deviceId, "Tab", grant.group, "tablet"),
                SyncState(grant.deviceId, Fernet(key)),
                onRemoteClip = { it.payload?.let { p -> events.add("clip ${p.text}") } },
                onStatus = { if (it == "connected") events.add(it) },
                member = member,
                onNote = { events.add("note $it") },
            ).also { it.start() }
        }
        fun expect(event: String) = assertEquals(event, events.poll(20, TimeUnit.SECONDS))

        val first = client()
        expect("connected")
        tell("connected")
        // Someone else is removed while we are connected.
        expect("rekeyed")
        first.close()
        val second = client()
        expect("connected")
        tell("rekeyed")
        expect("clip with the second key")
        second.close()

        // And once more while we are away: our token is refused, and the list explains it.
        tell("away")
        await("changed-while-away")
        val old = token
        val third = client()
        expect("rekeyed")
        third.close()
        assertTrue(token != old)
        events.clear()
        val fourth = client()
        expect("connected")
        // The group's current clip, encrypted again with the new key, and then the next one.
        expect("clip with the second key")
        tell("back")
        expect("clip with the third key")
        expect("removed")
        fourth.close()
    }
}
