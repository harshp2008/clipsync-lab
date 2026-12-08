package app.clipsync.android.tailnet

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TailnetControllerTest {
    private class FakeNode : TailnetHandle {
        var state = "NeedsLogin"
        var error = ""
        var logins = 0
        var logouts = 0
        var closed = false
        val forwarded = mutableListOf<String>()
        lateinit var changed: () -> Unit

        override fun status() = """{"state":"$state","error":"$error"}"""
        override fun forward(target: String): Int = 5000 + forwarded.size.also { forwarded.add(target) }
        override fun login() {
            logins++
        }

        override fun logout() {
            logouts++
        }

        override fun networkChanged(ifName: String) {}
        override fun close() {
            closed = true
        }

        fun becomes(next: String, message: String = "") {
            state = next
            error = message
            changed()
        }
    }

    private class FakePrefs : TailnetPrefs {
        override var enabled = true
        override var joined = false
        override var authKey: String? = null
        override var signInNotified = false
        override var expiryCueDone = false
        override var expiryRemindAtMs = 0L
        override val controlUrl = ""
    }

    private class Rig {
        val prefs = FakePrefs()
        val nodes = mutableListOf<FakeNode>()
        val keys = mutableListOf<String>()
        val notices = mutableListOf<Boolean>()
        val lines = mutableListOf<String>()
        val delayed = mutableListOf<() -> Unit>()
        var wipes = 0
        var fail = false
        var startState = "NeedsLogin"
        val node get() = nodes.last()

        val controller = TailnetController(
            { key, _, changed ->
                if (fail) throw IllegalStateException("boom tskey-auth-kSecret123")
                keys.add(key)
                FakeNode().also {
                    it.changed = changed
                    it.state = startState
                    nodes.add(it)
                }
            },
            prefs,
            object : TailnetScheduler {
                override fun execute(task: () -> Unit) = task()
                override fun later(delayMs: Long, task: () -> Unit) {
                    delayed.add(task)
                }
            },
            wipeState = { wipes++ },
            signInNeeded = { notices.add(it) },
            log = { lines.add(it) },
        )

        fun runDelayed() = delayed.toList().also { delayed.clear() }.forEach { it() }
    }

    private val urls = listOf("ws://100.64.0.9:48765/", "ws://192.168.1.32:48765/")

    @Test
    fun offStartsNothingAndRoutesAsBefore() {
        val rig = Rig()
        rig.prefs.enabled = false
        rig.controller.start(urls)
        assertTrue(rig.nodes.isEmpty())
        assertEquals(urls, rig.controller.route(urls))
        assertEquals(TailnetPhase.OFF, rig.controller.phase)
    }

    @Test
    fun loopbackIsUsedOnlyWhileTheNodeRuns() {
        val rig = Rig()
        rig.controller.start(urls)
        assertEquals(listOf("100.64.0.9:48765"), rig.node.forwarded)
        assertEquals(urls, rig.controller.route(urls))
        rig.node.becomes("Running")
        assertEquals(listOf("ws://127.0.0.1:5000/") + urls, rig.controller.route(urls))
        rig.node.becomes("NeedsLogin")
        assertEquals(urls, rig.controller.route(urls))
    }

    @Test
    fun theAuthKeyIsDeletedOnceJoinedAndNeverLogged() {
        val rig = Rig()
        rig.controller.start(urls)
        rig.controller.signInWithKey("tskey-auth-kSecret123")
        assertEquals("tskey-auth-kSecret123", rig.keys.last())
        assertEquals("a fresh identity", 1, rig.wipes)
        assertEquals(1, rig.nodes.first().logouts)
        assertTrue(rig.nodes.first().closed)
        assertEquals("the new node forwards the hub too", listOf("100.64.0.9:48765"), rig.node.forwarded)
        assertEquals("kept until joined", "tskey-auth-kSecret123", rig.prefs.authKey)
        rig.node.becomes("Running")
        assertNull(rig.prefs.authKey)
        assertTrue(rig.prefs.joined)
        assertFalse(rig.lines.any { it.contains("kSecret123") })
    }

    @Test
    fun aRefusedKeyIsDeletedToo() {
        val rig = Rig()
        rig.controller.signInWithKey("tskey-auth-kSecret123")
        rig.node.becomes("NeedsLogin", "invalid key")
        assertNull(rig.prefs.authKey)
        assertFalse(rig.prefs.joined)
    }

    @Test
    fun anExpiredKeyGivesOneNotificationAndAnotherOnlyAfterTheNextSignIn() {
        val rig = Rig()
        rig.controller.start(urls)
        rig.node.becomes("Running")
        rig.prefs.expiryCueDone = true
        rig.node.becomes("NeedsLogin")
        assertTrue("not at once", rig.notices.isEmpty())
        rig.runDelayed()
        rig.node.becomes("NeedsLogin")
        rig.runDelayed()
        assertEquals(listOf(true), rig.notices)
        assertEquals(TailnetPhase.SIGN_IN_AGAIN, rig.controller.phase)
        assertFalse("the advice is due again", rig.prefs.expiryCueDone)
        rig.node.becomes("Running")
        assertEquals(listOf(true, false), rig.notices)
        rig.node.becomes("NeedsLogin")
        rig.runDelayed()
        assertEquals(listOf(true, false, true), rig.notices)
    }

    @Test
    fun aMomentOfNeedsLoginAtStartIsNotAnAlarm() {
        val rig = Rig()
        rig.prefs.joined = true
        rig.controller.start(urls)
        rig.node.becomes("Running")
        rig.runDelayed()
        assertTrue(rig.notices.isEmpty())
    }

    @Test
    fun aFirstTimeSignInNeverNotifies() {
        val rig = Rig()
        rig.controller.start(urls)
        rig.runDelayed()
        assertTrue(rig.notices.isEmpty())
        assertEquals(TailnetPhase.NEEDS_SIGN_IN, rig.controller.phase)
    }

    @Test
    fun browserSignInAsksARunningNodeForANewPageButNotANewNode() {
        val rig = Rig()
        rig.controller.signInWithBrowser()
        assertEquals("a new node asks by itself", 0, rig.node.logins)
        rig.controller.signInWithBrowser()
        assertEquals(1, rig.node.logins)
        assertEquals(1, rig.nodes.size)
        rig.controller.start(urls)
        assertEquals("forwards added once the hubs are known", listOf("100.64.0.9:48765"), rig.node.forwarded)
    }

    @Test
    fun stopClosesAndAnOldNodesNewsIsIgnored() {
        val rig = Rig()
        rig.controller.start(urls)
        val old = rig.node
        rig.controller.stop()
        assertTrue(old.closed)
        old.becomes("Running")
        assertNull(rig.controller.status)
        rig.controller.start(urls)
        assertEquals("forwarded again on the new node", listOf("100.64.0.9:48765"), rig.node.forwarded)
    }

    @Test
    fun aNodeThatCannotStartSaysSoWithoutTheKey() {
        val rig = Rig()
        rig.fail = true
        rig.controller.start(urls)
        assertEquals(TailnetPhase.FAILED, rig.controller.phase)
        assertEquals(urls, rig.controller.route(urls))
        assertFalse(rig.lines.any { it.contains("kSecret123") })
    }

    @Test
    fun signOutForgetsEverything() {
        val rig = Rig()
        rig.controller.start(urls)
        rig.node.becomes("Running")
        rig.prefs.expiryCueDone = true
        rig.controller.signOut()
        assertEquals(1, rig.node.logouts)
        assertTrue(rig.node.closed)
        assertFalse(rig.prefs.joined)
        assertFalse(rig.prefs.expiryCueDone)
        assertEquals(1, rig.wipes)
    }
}
