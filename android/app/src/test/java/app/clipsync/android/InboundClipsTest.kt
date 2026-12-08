package app.clipsync.android

import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.StateVersion
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Base64

private val key = Base64.getUrlEncoder().encodeToString(ByteArray(32) { it.toByte() })

class InboundClipsTest {
    private var now = 1_796_400_000_000L
    private val state = SyncState("tablet", Fernet(key)) { now }
    private val laptop = SyncState("laptop", Fernet(key)) { now }

    private var clipboard: String? = null
    private val written = mutableListOf<String>()
    private val acked = mutableListOf<StateVersion>()
    private var locked = false
    private var timers = 0

    private val inbound = InboundClips(
        state,
        write = { clipboard = it.text; written += it.text; true },
        locked = { locked },
        startTimer = { assertEquals(InboundClips.HOLD_MS, it); timers++ },
        applied = { acked += it },
    )

    private fun frame(text: String): ByteArray {
        now += 1000
        return laptop.onLocalCopy(ClipPayload.text(text))!!
    }

    private fun arrives(frame: ByteArray) = state.receive(frame)?.let(inbound::received)

    /** What SyncService does on attach: watch, then read once and send what is new. */
    private fun attach(): () -> ByteArray? {
        state.setWatched(true)
        val number = inbound.helperAttached()
        val mark = state.catchUpMark()
        return {
            now += 1000
            val sent = clipboard?.let { state.onCatchUp(ClipPayload.text(it), mark) }
            inbound.readDone(number)
            sent
        }
    }

    /** Attached, saw "before", then the helper died (what an adbd restart does). */
    private fun inAGap() {
        attach()
        clipboard = "before"
        assertNotNull(state.onLocalCopy(ClipPayload.text("before")))
        state.setWatched(false)
        inbound.helperGone()
    }

    @Test
    fun aCopyMadeInTheGapIsSentBeforeTheIncomingClipOverwritesIt() {
        inAGap()
        clipboard = "X" // copied while nobody watched
        arrives(frame("Y"))
        assertEquals("held", "X", clipboard)
        assertEquals(1, timers)

        val read = attach()
        assertEquals("still held until the read answers", "X", clipboard)
        val sent = read()

        assertEquals("X reaches the laptop", "X", laptop.onFrame(sent!!)!!.text)
        assertEquals("Y reaches the tablet, then the newer X is back", listOf("Y", "X"), written)
        assertEquals(1, acked.size)
        assertEquals("both ends agree on the last writer", "X", clipboard)
        // The helper reporting either write sends nothing back.
        assertNull(state.onLocalCopy(ClipPayload.text("Y")))
        assertNull(state.onLocalCopy(ClipPayload.text("X")))
    }

    @Test
    fun withNothingCopiedInTheGapTheIncomingClipIsWrittenAfterTheRead() {
        inAGap()
        arrives(frame("Y"))
        assertNull(attach()())
        assertEquals(listOf("Y"), written)
        assertEquals("Y", clipboard)
        assertNull(state.onLocalCopy(ClipPayload.text("Y")))
    }

    @Test
    fun aLockedDeviceIsWrittenAtOnce() {
        inAGap()
        locked = true
        arrives(frame("Y"))
        assertEquals("Y", clipboard)
        assertEquals(0, timers)
        assertEquals(1, acked.size)
    }

    @Test
    fun theHoldEndsWhenNoReadComesInTime() {
        inAGap()
        arrives(frame("Y"))
        assertEquals(emptyList<String>(), written)
        assertEquals("nothing is acked while held", 0, acked.size)
        inbound.expired()
        assertEquals("Y", clipboard)
        assertEquals(1, acked.size)
        // A helper that comes back later does not send Y back as its own copy.
        assertNull(attach()())
        inbound.expired()
        assertEquals(listOf("Y"), written)
    }

    @Test
    fun theSameClipTwiceIsHeldAndWrittenOnce() {
        inAGap()
        val y = frame("Y")
        arrives(y)
        arrives(y) // the sender's retry
        assertEquals(1, timers)
        attach()()
        arrives(y)
        assertEquals(listOf("Y"), written)
        assertEquals(1, acked.size)
    }

    @Test
    fun onlyTheNewestOfSeveralHeldClipsIsWritten() {
        inAGap()
        arrives(frame("Y1"))
        arrives(frame("Y2"))
        assertEquals(1, timers)
        attach()()
        assertEquals(listOf("Y2"), written)
    }

    @Test
    fun anIncomingClipNewerThanTheGapCopyStaysOnTheClipboard() {
        inAGap()
        clipboard = "X"
        val read = attach()
        now += 1000
        assertNotNull(state.onCatchUp(ClipPayload.text("X"), state.catchUpMark()))
        now += 60_000
        arrives(frame("Y")) // sent after X: the last writer
        read()
        assertEquals("Y", clipboard)
        assertEquals(listOf("Y"), written)
    }

    @Test
    fun beforeAnyHelperNothingIsHeld() {
        arrives(frame("Y"))
        assertEquals("Y", clipboard)
        assertEquals(0, timers)
    }

    @Test
    fun aReadAnsweringAfterThatHelperDiedDoesNotEndTheGap() {
        inAGap()
        val stale = attach()
        state.setWatched(false)
        inbound.helperGone()
        arrives(frame("Y"))
        stale()
        assertEquals("before", clipboard)
        inbound.expired()
        assertEquals("Y", clipboard)
    }
}
