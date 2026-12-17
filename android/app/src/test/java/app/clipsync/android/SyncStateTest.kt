package app.clipsync.android

import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.StateFrame
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

private val key = Base64.getUrlEncoder().encodeToString(ByteArray(32) { it.toByte() })

class SyncStateTest {
    private var now = 1_796_400_000_000L

    private fun device(id: String) = SyncState(id, Fernet(key)) { now }

    @Test
    fun writingARemoteClipDoesNotSendItBack() {
        val laptop = device("laptop")
        val phone = device("phone")
        val applied = phone.onFrame(laptop.onLocalCopy(ClipPayload.text("hello"))!!)!!
        assertEquals("hello", applied.text)
        // The helper now reports the clip we just wrote.
        assertNull(phone.onLocalCopy(ClipPayload.text("hello")))
    }

    @Test
    fun htmlWrittenAsPlainTextDoesNotLoop() {
        val phone = device("phone")
        phone.onFrame(device("laptop").onLocalCopy(ClipPayload.text("<b>x</b>", "text/html"))!!)
        assertNull(phone.onLocalCopy(ClipPayload.text("<b>x</b>")))
    }

    @Test
    fun theSameCopyReportedTwiceIsSentOnce() {
        val phone = device("phone")
        assertNotNull(phone.onLocalCopy(ClipPayload.text("a")))
        assertNull(phone.onLocalCopy(ClipPayload.text("a")))
        assertNotNull(phone.onLocalCopy(ClipPayload.text("b")))
        assertNotNull(phone.onLocalCopy(ClipPayload.text("a")))
    }

    @Test
    fun olderValueFromTheHubLosesAndNewerOneDropsTheQueuedCopy() {
        val laptop = device("laptop")
        val phone = device("phone")
        val old = laptop.onLocalCopy(ClipPayload.text("old"))!!
        now += 1000
        val mine = phone.onLocalCopy(ClipPayload.text("copied offline"))!!
        assertNull(phone.onFrame(old))
        assertEquals(mine.toList(), phone.pendingFrame()!!.toList())
        now += 1000
        assertNotNull(phone.onFrame(laptop.onLocalCopy(ClipPayload.text("newer"))!!))
        assertNull(phone.pendingFrame())
    }

    /** The frame `clipsync send` on a freshly started laptop would make, later than before. */
    private fun sentAgain(text: String): ByteArray {
        now += 1000
        return device("laptop").onLocalCopy(ClipPayload.text(text))!!
    }

    @Test
    fun anEqualValueIsSkippedOnlyWhileTheClipboardIsWatched() {
        val phone = device("phone")
        phone.setWatched(true)
        assertNotNull(phone.onFrame(sentAgain("a")))
        assertNull(phone.onFrame(sentAgain("a")))
        // Shizuku stopped: the user may have copied something else, unseen (B25).
        phone.setWatched(false)
        assertNotNull(phone.onFrame(sentAgain("a")))
        assertNotNull(phone.onFrame(sentAgain("a")))
    }

    @Test
    fun whatChangedBeforeWatchingStartedAgainIsUnknown() {
        val phone = device("phone")
        phone.setWatched(true)
        phone.onFrame(sentAgain("a"))
        phone.setWatched(false)
        phone.setWatched(true)
        assertNotNull(phone.onFrame(sentAgain("a")))
        // It is on the clipboard now: the helper's report of that write is not sent back.
        assertNull(phone.onLocalCopy(ClipPayload.text("a")))
        assertNull(phone.onFrame(sentAgain("a")))
    }

    @Test
    fun aChangeThatIsNotSentMakesTheNextEqualValueBeWritten() {
        val phone = device("phone")
        phone.setWatched(true)
        phone.onFrame(sentAgain("a"))
        phone.onUnsentChange() // too large, or a kind that is not sent
        assertNotNull(phone.onFrame(sentAgain("a")))
    }

    @Test
    fun aReceivedGifReadBackUnchangedIsRecognisedBeforeConversion() {
        val phone = device("phone")
        val gif = "GIF89a, not a real picture".toByteArray()
        assertFalse(phone.isSameImage("image/gif", gif)) // nothing seen yet
        val frame = device("laptop").onLocalCopy(ClipPayload.image(gif, "image/gif"))!!
        assertNotNull(phone.onFrame(frame))
        assertTrue(phone.isSameImage("image/gif", gif))
        assertFalse(phone.isSameImage("image/gif", gif + 1))
        assertFalse(phone.isSameImage("image/webp", gif))
        // A kind that is not sent at all is never "the same".
        assertFalse(phone.isSameImage("image/bmp", gif))
        phone.onUnsentChange()
        assertFalse(phone.isSameImage("image/gif", gif))
    }

    @Test
    fun aRepeatedCopyOnThePhoneIsStillSentOnceWhetherWatchedOrNot() {
        val phone = device("phone")
        assertNotNull(phone.onLocalCopy(ClipPayload.text("a")))
        assertNull(phone.onLocalCopy(ClipPayload.text("a")))
    }

    @Test
    fun ownEchoWrongKeyAndFutureClockAreDropped() {
        val phone = device("phone")
        val frame = phone.onLocalCopy(ClipPayload.text("x"))!!
        assertNull(device("phone").onFrame(frame))
        val other = Base64.getUrlEncoder().encodeToString(ByteArray(32) { 9 })
        assertNull(SyncState("laptop", Fernet(other)) { now }.onFrame(frame))
        now -= 10 * 60 * 1000
        assertNull(device("laptop").onFrame(frame))
    }

    @Test
    fun aLocalCopyAfterAReceivedOneGetsAHigherVersion() {
        val laptop = device("laptop")
        val phone = device("phone")
        now += 60_000 // the laptop's clock is a minute ahead of the phone's next reading
        val ahead = laptop.onLocalCopy(ClipPayload.text("from laptop"))!!
        now -= 60_000
        phone.onFrame(ahead)
        val reply = StateFrame.decode(phone.onLocalCopy(ClipPayload.text("reply"))!!)
        assertTrue(reply.version > StateFrame.decode(ahead).version)
    }

    @Test
    fun sequenceStaysAheadOfAnotherSenderWithTheSameDeviceId() {
        val service = device("phone")
        val laptop = device("laptop")
        assertNotNull(laptop.onFrame(service.onLocalCopy(ClipPayload.text("1"))!!))
        now += 5000 // a tile sends from its own, newer SyncState
        assertNotNull(laptop.onFrame(device("phone").onLocalCopy(ClipPayload.text("tile"))!!))
        now += 5000
        assertNotNull(laptop.onFrame(service.onLocalCopy(ClipPayload.text("2"))!!))
    }

    /** Watching, saw "before", then the helper died (what an adbd restart does). */
    private fun phoneInAGap(): SyncState = device("phone").apply {
        setWatched(true)
        assertNotNull(onLocalCopy(ClipPayload.text("before")))
        setWatched(false)
    }

    /** The helper is back: what SyncService does, with [now] on the clipboard. */
    private fun SyncState.reattach(now: ClipPayload): ByteArray? {
        setWatched(true)
        return onCatchUp(now, catchUpMark())
    }

    @Test
    fun aCopyMadeDuringAGapIsSentOnReattach() {
        val phone = phoneInAGap()
        val frame = phone.reattach(ClipPayload.text("copied in the gap"))
        assertNotNull(frame)
        assertEquals("copied in the gap", device("laptop").onFrame(frame!!)!!.text)
        // It is also queued, in case the hub was not reachable just then.
        assertEquals(frame.toList(), phone.pendingFrame()!!.toList())
    }

    @Test
    fun noChangeDuringAGapSendsNothing() {
        val phone = phoneInAGap()
        assertNull(phone.reattach(ClipPayload.text("before")))
        // And the phone knows again that it holds that value: an equal one is not rewritten.
        assertNull(phone.onFrame(sentAgain("before")))
    }

    @Test
    fun theCatchUpAndTheListenerDoNotSendTheSameCopyTwice() {
        val first = phoneInAGap()
        assertNotNull(first.reattach(ClipPayload.text("new")))
        assertNull(first.onLocalCopy(ClipPayload.text("new")))
        assertNull(first.reattach(ClipPayload.text("new"))) // a second attach

        val second = phoneInAGap()
        second.setWatched(true)
        val mark = second.catchUpMark()
        assertNotNull(second.onLocalCopy(ClipPayload.text("new"))) // the listener was quicker
        assertNull(second.onCatchUp(ClipPayload.text("new"), mark))
    }

    @Test
    fun aClipFromTheHubDuringTheGapIsNotSentBack() {
        val phone = phoneInAGap()
        assertNotNull(phone.onFrame(sentAgain("from the laptop"))) // the app writes it itself
        assertNull(phone.reattach(ClipPayload.text("from the laptop")))
    }

    @Test
    fun aCatchUpReadOvertakenByAHubClipIsDropped() {
        val phone = phoneInAGap()
        phone.setWatched(true)
        val mark = phone.catchUpMark()
        assertNotNull(phone.onFrame(sentAgain("newer, from the laptop")))
        // The helper had read the old clipboard before that write.
        assertNull(phone.onCatchUp(ClipPayload.text("copied in the gap"), mark))
    }

    @Test
    fun withNothingKnownTheCurrentClipIsNotedButNotSent() {
        val phone = device("phone") // the app just started
        assertNull(phone.reattach(ClipPayload.text("of unknown age")))
        phone.setWatched(false)
        assertNotNull(phone.reattach(ClipPayload.text("copied in the next gap")))
    }

    @Test
    fun aCopyAfterSomethingUnsendableIsStillCaughtUp() {
        val phone = phoneInAGap()
        phone.setWatched(true)
        phone.onUnsentChange() // too large, or a kind that is not sent
        phone.setWatched(false)
        assertNotNull(phone.reattach(ClipPayload.text("before")))
    }

    @Test
    fun anImageUnchangedAcrossAGapIsRecognisedBeforeConversion() {
        val phone = device("phone")
        phone.setWatched(true)
        val gif = "GIF89a, not a real picture".toByteArray()
        assertNotNull(phone.onFrame(device("laptop").onLocalCopy(ClipPayload.image(gif, "image/gif"))!!))
        phone.setWatched(false)
        phone.setWatched(true)
        assertTrue(phone.isKnownImage("image/gif", gif))
        assertFalse(phone.isKnownImage("image/gif", gif + 1))
        assertFalse(phone.isKnownImage("image/bmp", gif))
    }

    @Test
    fun oversizedImageIsNotSent() {
        assertNull(device("phone").onLocalCopy(ClipPayload.image(ByteArray(app.clipsync.android.wire.Limits.MAX_IMAGE_BYTES + 1), "image/png")))
    }
}
