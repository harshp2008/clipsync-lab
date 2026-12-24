package app.clipsync.android

import app.clipsync.android.wire.AckEvent
import app.clipsync.android.wire.Acks
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Control
import app.clipsync.android.wire.DeliveryTracker
import app.clipsync.android.wire.DeliveryTracker.Action
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.StateVersion
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Base64

private val key = Base64.getUrlEncoder().encodeToString(ByteArray(32) { it.toByte() })
private val v1 = StateVersion(1000, 0, "tablet")
private val v2 = StateVersion(2000, 0, "tablet")

class DeliveryTest {
    private var now = 100_000L
    private val tracker = DeliveryTracker({ now })

    private fun after(ms: Long): Action? {
        now += ms
        return tracker.tick()
    }

    @Test
    fun oneResendThenAReconnectOnlyWhenTheHubIsSilent() {
        tracker.published(v1, 100)
        tracker.sent(v1)
        assertNull(after(1_900))
        assertEquals(Action.RETRANSMIT, after(200))
        tracker.sent(v1)
        assertEquals(Action.RECONNECT, after(3_000))
        tracker.connected()
        tracker.sent(v1)
        assertNull(after(3_000))
        assertEquals(v1, tracker.pending)
    }

    @Test
    fun aHeldLargeClipIsNotResentWhileTheReceiversDownload() {
        // 2026-12-18 (B61): an 8 MB image (14.4 MB frame) was resent after 17 s while two phones
        // were still downloading it, and the hub forwarded it to both again.
        tracker.published(v1, 14_400_000)
        tracker.sent(v1)
        now += 15_000
        assertNull(tracker.tick(queuedBytes = 0)) // not due yet: 2 s + 14.4 s upload wait
        now += 400
        tracker.held(v1, setOf("phone", "laptop"))
        assertNull(after(17_000))
        tracker.acked(v1, "laptop")
        assertNull(after(42_000)) // 59 s after the hub's answer; it waits 2 s + 57.6 s
        assertEquals(Action.RETRANSMIT, after(1_000))
    }

    @Test
    fun aHeldClipThatJustFinishedUploadingWaitsForTheReceivers() {
        tracker.published(v1, 4_000_000)
        tracker.sent(v1)
        now += 6_000
        assertNull(tracker.tick(queuedBytes = 500_000))
        now += 500
        tracker.held(v1, setOf("phone"))
        now += DeliveryTracker.UPLOAD_POLL_MS
        assertNull(tracker.tick(queuedBytes = 0)) // it has left; the hub already has it
        assertNull(after(3_000)) // the old rule resent it here, 2 s after it left
        assertNull(after(13_000))
        assertEquals(Action.RETRANSMIT, after(1_000)) // 2 s + 16 s after the hub's answer
    }

    @Test
    fun aHeldSmallClipKeepsTheUsualResend() {
        tracker.published(v1, 200)
        tracker.sent(v1)
        now += 100
        tracker.held(v1, setOf("phone"))
        assertEquals(Action.RETRANSMIT, after(2_000))
    }

    @Test
    fun nothingIsResentWhileTheClipIsStillUploading() {
        // 2026-12-18: a 2.7 MB frame on a ~200 KB/s uplink, resent after 4.7 s and dropped after 9.4 s.
        tracker.published(v1, 2_700_000)
        tracker.sent(v1)
        now += 4_700
        assertNull(tracker.tick(queuedBytes = 1_800_000))
        for (left in listOf(1_600_000L, 1_400_000L, 1_000_000L, 400_000L)) {
            now += DeliveryTracker.UPLOAD_POLL_MS
            assertNull(tracker.tick(queuedBytes = left))
        }
        now += DeliveryTracker.UPLOAD_POLL_MS
        assertNull(tracker.tick(queuedBytes = 0)) // it has left: the hub gets its usual 2 s
        assertNull(after(1_900))
        assertEquals(Action.RETRANSMIT, after(200))
    }

    @Test
    fun anUploadThatStopsMovingIsADeadLink() {
        tracker.published(v1, 2_700_000)
        tracker.sent(v1)
        now += 4_700
        assertNull(tracker.tick(queuedBytes = 900_000))
        var action: Action? = null
        var waited = 0L
        while (action == null && waited < 60_000) {
            now += DeliveryTracker.UPLOAD_POLL_MS
            waited += DeliveryTracker.UPLOAD_POLL_MS
            action = tracker.tick(queuedBytes = 900_000)
        }
        assertEquals(Action.RECONNECT, action)
        assertEquals(DeliveryTracker.STALL_MS, waited)
    }

    @Test
    fun aHubThatAnswersIsNotReconnected() {
        tracker.published(v1, 0)
        tracker.sent(v1)
        assertNotNull(after(3_000))
        tracker.sent(v1)
        tracker.held(v1, setOf("laptop"))
        assertNull(after(3_000))
    }

    @Test
    fun confirmedSupersededOrTooOldEndsIt() {
        tracker.published(v1, 0)
        tracker.acked(v1, "laptop") // beat the hub's list
        tracker.held(v1, setOf("laptop"))
        assertNull(tracker.pending)

        tracker.published(v1, 0)
        tracker.held(v1, emptySet())
        assertNull(tracker.pending)

        tracker.published(v1, 0)
        tracker.superseded(StateVersion(500, 0, "laptop"))
        assertEquals(v1, tracker.pending)
        tracker.superseded(StateVersion(1500, 0, "laptop"))
        assertNull(tracker.pending)

        tracker.published(v2, 0)
        tracker.sent(v2)
        assertNull(after(DeliveryTracker.TTL_MS))
        assertNull(tracker.pending)
    }

    @Test
    fun aTabletSaysItIsAPhoneWithASubkind() {
        // The same JSON as meshcore.messages.encode_hello_message; tests/test_tablet_kind.py has the other half.
        assertEquals(
            """{"device_id":"tab","group_id":"g","kind":"phone","name":"Tablet","subkind":"tablet","type":"hello","will_hub":false}""",
            Control.hello("tab", "Tablet", "g", "tablet"),
        )
        assertEquals(
            """{"device_id":"p","kind":"phone","name":"Phone","type":"hello","will_hub":false}""",
            Control.hello("p", "Phone", "default", "phone"),
        )
    }

    @Test
    fun messagesAsThePythonHubSendsThem() {
        assertEquals(AckEvent.Ready, Acks.parse("""{"type":"ack_ready","v":1}"""))
        assertEquals(
            AckEvent.Held(v1, setOf("laptop")),
            Acks.parse("""{"id":[1000,0,"tablet"],"type":"clip_held","v":1,"waiting":["laptop"]}"""),
        )
        assertEquals(
            AckEvent.Ack(v1, "laptop"),
            Acks.parse("""{"from":"laptop","id":[1000,0,"tablet"],"type":"clip_ack","v":1}"""),
        )
        assertNull(Acks.parse("""{"type":"clip_ack","v":2,"id":[1,0,"a"],"from":"b"}"""))
        assertNull(Acks.parse("""{"type":"roster","devices":[]}"""))
        assertNull(Acks.parse("not json"))
        assertEquals("""{"id":[1000,0,"tablet"],"type":"clip_ack","v":1}""", Acks.ack(v1))
    }

    @Test
    fun aConfirmedClipSentAgainIsConfirmedAgainButNotWrittenAgain() {
        var clock = 1_796_400_000_000L
        val tablet = SyncState("tablet", Fernet(key)) { clock }
        val laptop = SyncState("laptop", Fernet(key)) { clock }
        val frame = laptop.onLocalCopy(ClipPayload.text("once"))!!

        val first = tablet.receive(frame)!!
        assertEquals("once", first.payload?.text)
        assertNull("not applied yet: nothing to confirm", tablet.receive(frame))
        tablet.confirmed(first.version)
        val again = tablet.receive(frame)!!
        assertNull(again.payload)
        assertEquals(first.version, again.version)

        clock += 1000
        var written = 0
        val acked = mutableListOf<StateVersion>()
        val inbound = InboundClips(tablet, { written++; true }, { false }, {}, { acked += it })
        inbound.received(again)
        assertEquals(0, written)
        assertEquals(listOf(first.version), acked)
    }
}
