package app.clipsync.android.tailnet

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TailnetLogicTest {
    @Test
    fun onlyTailnetAddressesAreForwarded() {
        assertTrue(isTailnetHost("100.64.0.1"))
        assertTrue(isTailnetHost("100.127.255.254"))
        assertTrue(isTailnetHost("rk3188-box.tail1234.ts.net"))
        assertTrue(isTailnetHost("[fd7a:115c:a1e0::1]"))
        listOf("100.63.0.1", "100.128.0.1", "192.168.1.32", "127.0.0.1", "example.com", "ts.net.evil.com", "100.64.0.300").forEach {
            assertFalse(it, isTailnetHost(it))
        }
        assertEquals("100.102.147.28:48765", forwardTarget("ws://100.102.147.28:48765/"))
        assertNull(forwardTarget("ws://192.168.1.32:48765/"))
        assertNull("TLS would not match loopback", forwardTarget("wss://box.tail1.ts.net/"))
        assertNull(forwardTarget("not a url"))
    }

    @Test
    fun loopbackComesFirstAndTheConfiguredAddressesStayAsFallback() {
        val urls = listOf("ws://100.102.147.28:48765/", "ws://192.168.1.32:48765/", "ws://100.78.225.111:48765/")
        val ports = mapOf("100.102.147.28:48765" to 4001, "100.78.225.111:48765" to 4002)
        assertEquals(listOf("ws://127.0.0.1:4001/", "ws://127.0.0.1:4002/") + urls, routedUrls(urls, ports))
        assertEquals(urls, routedUrls(urls, emptyMap()))
        assertTrue(isLoopbackUrl(routedUrls(urls, ports).first()))
        assertFalse(isLoopbackUrl(urls.first()))
    }

    @Test
    fun aStateOfTheNodeBecomesOnePhase() {
        fun phase(state: String, joined: Boolean = false) = phaseOf(true, NodeStatus(state), joined, false)
        assertEquals(TailnetPhase.OFF, phaseOf(false, NodeStatus("Running"), true, false))
        assertEquals(TailnetPhase.FAILED, phaseOf(true, null, false, true))
        assertEquals(TailnetPhase.CONNECTING, phaseOf(true, null, true, false))
        assertEquals(TailnetPhase.CONNECTING, phase("NoState", joined = true))
        assertEquals(TailnetPhase.CONNECTING, phase("Starting"))
        assertEquals(TailnetPhase.CONNECTED, phase("Running"))
        assertEquals(TailnetPhase.NEEDS_SIGN_IN, phase("NeedsLogin"))
        assertEquals(TailnetPhase.SIGN_IN_AGAIN, phase("NeedsLogin", joined = true))
        assertEquals(TailnetPhase.NEEDS_APPROVAL, phase("NeedsMachineAuth"))
    }

    @Test
    fun statusParsesAndNeverPrintsTheSignInPage() {
        val s = NodeStatus.parse(
            """{"state":"NeedsLogin","authUrl":"https://login.tailscale.com/a/secret","keyExpiry":5,"name":"clipsync-x.tail1.ts.net."}""",
        )
        assertEquals("NeedsLogin", s.state)
        assertEquals("clipsync-x", s.machine)
        assertEquals("", s.error)
        assertFalse(s.toString().contains("secret"))
        assertEquals(NodeStatus(), NodeStatus.parse("rubbish"))
    }

    @Test
    fun onlyAnAuthKeyIsAccepted() {
        assertEquals("tskey-auth-kAbc123-XyZ", cleanAuthKey("  tskey-auth-kAbc123-XyZ\n"))
        listOf("", "tskey-auth-", "tskey-api-kAbc123", "tskey-client-kAbc123", "tskey-auth-ab cd1234", "hello").forEach {
            assertNull(it, cleanAuthKey(it))
        }
    }

    @Test
    fun aServerMessageIsRedactedBeforeItIsShown() {
        val out = redact("bad key tskey-auth-kAbc123-XyZ, see https://login.tailscale.com/a/abc")
        assertFalse(out.contains("kAbc123"))
        assertFalse(out.contains("login.tailscale.com"))
    }

    @Test
    fun expiryCueShowsOnceAndComesBackAfterRemindMeLater() {
        val now = 1_000_000L
        assertEquals(ExpiryCue.SHOW, expiryCue(true, 99, false, 0, now))
        assertEquals("expiry already off", ExpiryCue.NONE, expiryCue(true, 0, false, 0, now))
        assertEquals("done", ExpiryCue.NONE, expiryCue(true, 99, true, 0, now))
        assertEquals("later", ExpiryCue.NONE, expiryCue(true, 99, false, now + 1, now))
        assertEquals("due again", ExpiryCue.SHOW, expiryCue(true, 99, false, now - 1, now))
        assertEquals("not connected", ExpiryCue.NONE, expiryCue(false, 99, false, 0, now))
        assertEquals(180L, daysUntil(180L * 86_400 + 10, 0))
    }

    @Test
    fun hostnameIsItsOwnAndValid() {
        assertEquals("clipsync-sm-x616b", nodeHostname("SM-X616B"))
        assertEquals("clipsync", nodeHostname("  "))
        assertTrue(nodeHostname("x".repeat(100)).length <= 63)
    }

    @Test
    fun theExampleRuleNamesTheHubAndItsPort() {
        val rule = accessRuleSnippet(listOf("100.102.147.28:48765"))
        assertTrue(rule.contains("\"dst\": [\"100.102.147.28\"], \"ip\": [\"tcp:48765\"]"))
        assertTrue(rule.contains("\"tagOwners\""))
        assertTrue("no allow-all", !rule.contains("\"*\""))
    }
}
