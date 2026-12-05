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

    @Test
    fun oversizedImageIsNotSent() {
        assertNull(device("phone").onLocalCopy(ClipPayload.image(ByteArray(6_000_001), "image/png")))
    }
}
