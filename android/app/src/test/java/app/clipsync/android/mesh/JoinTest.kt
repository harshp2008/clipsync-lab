package app.clipsync.android.mesh

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** The join and the device list against values made by meshcore (scripts/gen_join_vectors.py). */
class JoinTest {
    private val vectors = JsonParser.parseString(
        JoinTest::class.java.classLoader!!.getResourceAsStream("meshcore_join_v1.json")!!
            .reader(Charsets.UTF_8).readText(),
    ).asJsonObject
    private val join = vectors.getAsJsonObject("join")
    private val list = vectors.getAsJsonObject("list")
    private val group = list.text("group")
    private val token = list.text("token")
    private val e2e = list.text("e2e_key")
    private val entries = list.getAsJsonArray("entries").map { it.asJsonObject }
    private val b = identity("b")
    private val c = identity("c")

    private fun identity(id: String) =
        list.getAsJsonObject(id).let { MeshIdentity(MeshKey.load(it.text("sign")), MeshKey.load(it.text("box"))) }

    private var now = 0L

    private fun joiner() = Joiner(
        join.text("info"), MeshKey.load(join.text("sign_key")), { now }, join.text("code"), join.text("room"),
        MeshKey.load(join.text("joiner_key")),
    )

    private fun assertRefused(part: String, work: () -> Unit) {
        val e = assertThrows(MeshException::class.java) { work() }
        assertTrue("${e.message}", part in e.message!!)
    }

    @Test
    fun theJoinMatchesPython() {
        val joiner = joiner()
        val open = JsonParser.parseString(joiner.openMessage()).asJsonObject
        assertEquals(join.text("info"), open.text("info"))
        assertEquals(4, assertThrows(WrongCode::class.java) { joiner.onAccept(join.getAsJsonObject("wrong_accept")) }.left)
        val confirm = JsonParser.parseString(joiner.onAccept(join.getAsJsonObject("accept"))).asJsonObject
        assertEquals(join.text("confirm_mac"), confirm.text("mac"))
        val grant = joiner.onGrant(join.getAsJsonObject("grant"))
        assertEquals(join.getAsJsonObject("done"), JsonParser.parseString(joiner.doneMessage()))
        assertEquals(listOf(group, token, e2e, "b", "a"), listOf(grant.group, grant.token, grant.e2eKey, grant.deviceId, grant.approvedBy))
        // The relay first; a peer that never hubs (d) is left out.
        assertEquals(
            listOf("ws://100.64.0.1:48765/", "ws://100.64.0.2:48765/", "ws://192.168.1.2:48765/"), grant.urls,
        )
        assertTrue(grant.viaApprover)
        assertTrue(MemberLog.of(group, grant.log).isListed(b, "b"))
        assertRefused("used up") { joiner.onGrant(join.getAsJsonObject("grant")) }
    }

    @Test
    fun aCodeEndsAfterFiveWrongTriesOrTenMinutes() {
        val wrong = join.getAsJsonObject("wrong_accept")
        val joiner = joiner()
        repeat(5) { assertThrows(WrongCode::class.java) { joiner.onAccept(wrong) } }
        assertRefused("used up") { joiner.onAccept(join.getAsJsonObject("accept")) }
        val late = joiner()
        now += Joiner.LIFETIME_MS
        assertRefused("expired") { late.onAccept(join.getAsJsonObject("accept")) }
    }

    @Test
    fun aGrantBeforeTheCodeWasProvedIsRefused() {
        assertRefused("Unexpected") { joiner().onGrant(join.getAsJsonObject("grant")) }
        val joiner = joiner().also { it.onAccept(join.getAsJsonObject("accept")) }
        val bad = JsonObject().apply { addProperty("step", "grant"); addProperty("box", MeshCrypto.b64(ByteArray(60))) }
        assertRefused("does not open") { joiner.onGrant(bad) }
    }

    @Test
    fun codesAndSecretsDoNotShowInText() {
        val joiner = joiner()
        assertFalse(joiner.code in joiner.toString())
        joiner.onAccept(join.getAsJsonObject("accept"))
        assertFalse(token in joiner.onGrant(join.getAsJsonObject("grant")).toString())
        assertEquals("ABCD-EFGH", Joiner.shown(joiner.code))
        assertTrue(List(50) { Joiner.newCode() }.all { Regex("[A-HJKMNP-Z2-9]{8}").matches(it) })
    }

    @Test
    fun namesAndAddresses() {
        assertEquals("harsh-s-tab-s9", Joiner.cleanId(" Harsh’s Tab S9 "))
        assertEquals("device", Joiner.cleanId("टैब"))
        assertEquals("Android device", Joiner.cleanName(" \n"))
        assertEquals("ws://100.64.0.1:48765/", HubAddress.url(" 100.64.0.1 "))
        assertEquals("ws://box.tail1.ts.net:5000/", HubAddress.url("ws://box.tail1.ts.net:5000/"))
        assertEquals("ws://[fd7a::1]:48765/", HubAddress.url("[fd7a::1]"))
        for (bad in listOf("", "a b", "http://x", "x/pair", "fd7a::1", "me@x")) assertNull(bad, HubAddress.url(bad))
    }

    @Test
    fun theDeviceListMatchesPython() {
        val log = MemberLog.of(group, entries)
        assertEquals(list.getAsJsonArray("hashes").last().asString, log.head)
        assertEquals(listOf("a", "b"), log.devices().map { it.id })
        assertEquals(list.text("token2") to list.text("e2e_key2"), log.secretsFor("b", b))
        assertTrue(log.isRemoved(c) && !log.isRemoved(b) && log.isListed(b, "b"))
        assertThrows(MeshException::class.java) { log.secretsFor("c", c) }
        assertEquals(log.head, MemberLog.parse(group, log.toJson()).head)
        val hello = list.getAsJsonObject("hello")
        assertEquals(
            hello.text("proof"),
            MemberLog.keyProof(list.text("e2e_key2"), group, MemberLog.helloText(hello.text("info"), hello.text("head"))),
        )
        val challenge = list.getAsJsonObject("challenge")
        val signed = MemberLog.challenge(group, challenge.text("nonce"))
        assertTrue(MeshCrypto.verify(b.sign.public, challenge.text("sig"), signed))
        assertTrue(MeshCrypto.verify(b.sign.public, b.sign.sign(signed), signed))
        assertFalse(MeshCrypto.verify(c.sign.public, challenge.text("sig"), signed))
    }

    @Test
    fun aChangedListIsRefused() {
        assertThrows(MeshException::class.java) { MemberLog.of("other-group", entries) }
        assertRefused("out of order") { MemberLog.of(group, listOf(entries[0], entries[2])) }
        val forged = entries[1].deepCopy().apply { addProperty("s", entries[2].text("s")) }
        assertRefused("signature") { MemberLog.of(group, listOf(entries[0], forged)) }
        // A first list from someone without our key, or with another token.
        assertRefused("does not belong") { MemberLog(group).follow(entries.take(3), token, list.text("e2e_key2")) }
        assertRefused("does not belong") { MemberLog(group).follow(entries.take(3), "other", e2e) }
        assertRefused("does not belong") {
            val noProof = entries[0].deepCopy().apply { remove("p") }
            MemberLog(group).follow(listOf(noProof), token, e2e)
        }
    }

    @Test
    fun anOlderListChangesNothingAndARemovalIsNeverUndone() {
        val full = MemberLog.of(group, entries)
        assertSame(full, full.follow(entries.take(2), list.text("token2"), list.text("e2e_key2")))
        val three = MemberLog(group).follow(entries.take(3), token, e2e)
        assertEquals(4, three.follow(entries, token, e2e).size)
        assertEquals(3, three.size)
    }

    private fun message(vararg of: JsonObject) = JsonObject().apply {
        addProperty("type", "group_log")
        add("entries", com.google.gson.JsonArray().apply { of.forEach { add(it) } })
    }

    private class Seen {
        var saved: Triple<Int, String, String>? = null
        var rekeyed = 0
        var removed = 0
    }

    private fun member(id: String, who: MeshIdentity, log: MemberLog, seen: Seen) = GroupMember(
        group, id, id, "phone", who, token, e2e, log,
        save = { l, t, k -> seen.saved = Triple(l.size, t, k) },
        rekeyed = { seen.rekeyed++ }, removed = { seen.removed++ },
    )

    @Test
    fun aRemovalBringsTheNewKeyOrTheEnd() {
        val seen = Seen()
        val stays = member("b", b, MemberLog.of(group, entries.take(3)), seen)
        assertTrue("\"n\":3" in stays.onConnected())
        assertNull(stays.onMessage(message(*entries.toTypedArray())))
        assertEquals(Triple(4, list.text("token2"), list.text("e2e_key2")), seen.saved)
        assertEquals(1 to 0, seen.rekeyed to seen.removed)
        stays.onMessage(message(*entries.toTypedArray()))
        assertEquals(1, seen.rekeyed) // the same list again is no news

        val out = Seen()
        val goes = member("c", c, MemberLog.of(group, entries.take(3)), out)
        goes.onMessage(message(*entries.toTypedArray()))
        assertTrue(goes.isRemoved)
        assertEquals(0 to 1, out.rekeyed to out.removed)
        assertEquals(token, out.saved!!.second)
    }

    @Test
    fun aDeviceSetUpByHandAsksToBeListed() {
        val newcomer = MeshIdentity(MeshKey.generate(), MeshKey.generate())
        val seen = Seen()
        val phone = member("phone", newcomer, MemberLog(group), seen)
        assertNull(phone.onMessage(message())) // no list yet
        val asked = phone.onMessage(message(*entries.take(3).toTypedArray()))
        assertNotNull(asked)
        val hello = JsonParser.parseString(asked).asJsonObject
        assertEquals("group_hello", hello.text("type"))
        assertEquals("phone", JsonParser.parseString(hello.text("info")).asJsonObject.text("id"))
        // One whose name is taken by another key does not ask.
        assertNull(member("b", newcomer, MemberLog(group), Seen()).onMessage(message(*entries.take(3).toTypedArray())))
    }
}
