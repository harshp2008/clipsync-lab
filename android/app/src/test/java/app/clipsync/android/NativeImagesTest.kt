package app.clipsync.android

import app.clipsync.android.clip.ClipPick
import app.clipsync.android.clip.PasteTypes
import app.clipsync.android.wire.Announce
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.DataEnvelope
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

/** 2026-12-18 images-and-ui: native format, one item with a PNG copy, own-write marker, notices. */
class NativeImagesTest {
    private val key = Base64.getUrlEncoder().encodeToString(ByteArray(32) { it.toByte() })
    private var now = 1_796_400_000_000L
    private fun device(id: String) = SyncState(id, Fernet(key)) { now }

    // --- One clipboard item, several types (PasteTypes) ---

    @Test
    fun nativeModeOffersTheOriginalThenOnePngCopy() {
        assertEquals(listOf("image/jpeg", "image/png"), PasteTypes.offered("image/jpeg", PasteTypes.NATIVE))
        assertEquals(listOf("image/avif", "image/png"), PasteTypes.offered("image/avif", PasteTypes.NATIVE))
        // A PNG needs no copy of itself.
        assertEquals(listOf("image/png"), PasteTypes.offered("image/png", PasteTypes.NATIVE))
        assertEquals("image/webp", PasteTypes.storedType("image/webp", PasteTypes.NATIVE))
    }

    @Test
    fun alwaysPngOrJpegStoresAndOffersOnlyThatType() {
        assertEquals("image/png", PasteTypes.storedType("image/heic", PasteTypes.PNG))
        assertEquals("image/jpeg", PasteTypes.storedType("image/png", PasteTypes.JPEG))
        assertEquals(listOf("image/png"), PasteTypes.offered("image/png", PasteTypes.PNG))
        assertEquals(listOf("image/jpeg"), PasteTypes.offered("image/jpeg", PasteTypes.JPEG))
    }

    @Test
    fun anUnknownSettingMeansNative() {
        assertEquals(PasteTypes.NATIVE, PasteTypes.mode(null))
        assertEquals(PasteTypes.NATIVE, PasteTypes.mode("gif"))
        assertEquals(PasteTypes.PNG, PasteTypes.mode("png"))
    }

    @Test
    fun mimeFiltersMatchLikeAndroid() {
        assertTrue(PasteTypes.matches("image/png", "image/*"))
        assertTrue(PasteTypes.matches("image/png", "*/*"))
        assertTrue(PasteTypes.matches("image/png", "IMAGE/PNG"))
        assertFalse(PasteTypes.matches("image/png", "image/jpeg"))
        assertFalse(PasteTypes.matches("image/png", "text/*"))
    }

    // --- Echo test: what clipsync wrote never goes back ---

    @Test
    fun ourOwnProviderIsRecognisedByAuthority() {
        // ClipExtractor marks a clip read from this authority as our own (it is never sent).
        assertEquals("content://app.clipsync.android.clips", ClipPick.authorityOf("content://app.clipsync.android.clips/clip/3f2a.jpg"))
        assertFalse(ClipPick.authorityOf("content://media/external/images/1") == "content://app.clipsync.android.clips")
    }

    @Test
    fun anImageStoredAsPngIsNotSentBackWhenReadBack() {
        val laptop = device("laptop")
        val phone = device("phone")
        val jpeg = ByteArray(300) { 7 }
        val incoming = phone.receive(laptop.onLocalCopy(ClipPayload.image(jpeg, "image/jpeg"))!!)!!
        // Always PNG: the clipboard holds other bytes than the ones that came in.
        val png = ClipPayload.image(ByteArray(500) { 3 }, "image/png")
        phone.storedAs(incoming.payload!!, png)
        phone.wrote(incoming.payload!!)
        assertNull(phone.onLocalCopy(png)) // the helper's read-back of our own write
        assertTrue(phone.isSameImage("image/png", png.body))
        // A different image copied afterwards still goes out.
        assertNotNull(phone.onLocalCopy(ClipPayload.image(ByteArray(400) { 9 }, "image/png")))
    }

    @Test
    fun withoutTheAliasTheConvertedBytesWouldLookNew() {
        // Shows why storedAs is needed: this is the echo the 2026-12-18 test guards against.
        val laptop = device("laptop")
        val phone = device("phone")
        val incoming = phone.receive(laptop.onLocalCopy(ClipPayload.image(ByteArray(300) { 7 }, "image/jpeg"))!!)!!
        phone.wrote(incoming.payload!!)
        assertNotNull(phone.onLocalCopy(ClipPayload.image(ByteArray(500) { 3 }, "image/png")))
    }

    @Test
    fun theOriginalBytesPutBackAfterAlwaysPngAreNotSent() {
        // 2026-12-18 E3: the phone stored the laptop's JPEG as PNG; 0.4 s later Samsung's
        // clipboard sync put the tablet's copy (the original JPEG) back on the phone.
        val laptop = device("laptop")
        val phone = device("phone")
        val jpeg = ClipPayload.image(ByteArray(300) { 7 }, "image/jpeg")
        val incoming = phone.receive(laptop.onLocalCopy(jpeg)!!)!!
        val png = ClipPayload.image(ByteArray(500) { 3 }, "image/png")
        phone.storedAs(incoming.payload!!, png)
        phone.wrote(incoming.payload!!)
        assertTrue(phone.isSameImage("image/jpeg", jpeg.body))
        assertNull(phone.onLocalCopy(jpeg))
        assertNull(phone.onLocalCopy(png))
    }

    @Test
    fun aKeyboardRepostSoonAfterASyncedImageIsNotSent() {
        // The tablet stored the laptop's JPEG as it is; Samsung's sync then brought the phone's
        // PNG copy onto the tablet through Samsung Keyboard's provider.
        val laptop = device("laptop")
        val tablet = device("tablet")
        val incoming = tablet.receive(laptop.onLocalCopy(ClipPayload.image(ByteArray(300) { 7 }, "image/jpeg"))!!)!!
        tablet.wrote(incoming.payload!!)
        now += 800
        val phoneCopy = ByteArray(500) { 3 }
        assertTrue(tablet.isKeyboardRepost("image/png", phoneCopy))
        assertTrue(tablet.isSameImage("image/png", phoneCopy)) // and a later repeat of it
        assertNull(tablet.onLocalCopy(ClipPayload.image(phoneCopy, "image/png")))
    }

    @Test
    fun aKeyboardImageLongAfterTheLastSyncIsTheUsersCopy() {
        val laptop = device("laptop")
        val tablet = device("tablet")
        val incoming = tablet.receive(laptop.onLocalCopy(ClipPayload.image(ByteArray(300) { 7 }, "image/jpeg"))!!)!!
        tablet.wrote(incoming.payload!!)
        now += 6_000
        val copied = ByteArray(500) { 3 }
        assertFalse(tablet.isKeyboardRepost("image/png", copied))
        assertNotNull(tablet.onLocalCopy(ClipPayload.image(copied, "image/png")))
    }

    @Test
    fun anAnnouncedImageThatSamsungSyncBroughtFirstIsNotSentAgain() {
        // The phone copies a 2 MB image; its announce reaches the tablet first, then Samsung's
        // sync puts the same bytes on the tablet through the keyboard before the hub's copy lands.
        val tablet = device("tablet")
        val image = ClipPayload.image(ByteArray(600) { 5 }, "image/jpeg")
        tablet.announced(image.contentHash())
        now += 700
        assertTrue(tablet.isKeyboardRepost("image/jpeg", image.body))
        // A keyboard image nobody announced, long after any sync, is the user's own copy.
        assertFalse(tablet.isKeyboardRepost("image/jpeg", ByteArray(600) { 6 }))
        now += 130_000
        assertFalse(tablet.isKeyboardRepost("image/jpeg", image.body))
    }

    @Test
    fun theClipboardsOwnImageIsCurrent() {
        val phone = device("phone")
        val image = ClipPayload.image(ByteArray(600) { 5 }, "image/jpeg")
        assertNotNull(phone.onLocalCopy(image))
        assertTrue(phone.isCurrentImage(image.contentHash()))
        assertFalse(phone.isCurrentImage("ab".repeat(32)))
    }

    @Test
    fun aTextWriteOpensNoRepostWindow() {
        val laptop = device("laptop")
        val phone = device("phone")
        val incoming = phone.receive(laptop.onLocalCopy(ClipPayload.of("text", "text/plain", "hi".toByteArray()))!!)!!
        phone.wrote(incoming.payload!!)
        assertFalse(phone.isKeyboardRepost("image/png", ByteArray(500) { 3 }))
    }

    @Test
    fun receiveGivesTheContentHashForTheNotice() {
        val payload = ClipPayload.image(ByteArray(300) { 7 }, "image/jpeg")
        val incoming = device("phone").receive(device("laptop").onLocalCopy(payload)!!)!!
        assertEquals(payload.contentHash(), incoming.hash)
    }

    // --- "Image on its way" announce, same JSON as clipsync/notices.py ---

    private val pythonAnnounce =
        "{\"t\":\"incoming\",\"v\":1,\"id\":\"${"ab".repeat(32)}\",\"mime\":\"image/jpeg\",\"size\":3300000,\"name\":\"Laptop\",\"to\":null}"

    @Test
    fun theAnnounceMatchesThePythonBytes() {
        val parsed = Announce.parse(pythonAnnounce.toByteArray())!!
        assertEquals(Announce("ab".repeat(32), "image/jpeg", 3_300_000, "Laptop", null), parsed)
        assertEquals(pythonAnnounce, String(parsed.encode()))
        assertTrue(parsed.addressedTo("phone"))
        assertFalse(parsed.copy(to = listOf("tablet")).addressedTo("phone"))
    }

    @Test
    fun badAnnouncesAreIgnored() {
        assertNull(Announce.parse(ByteArray(0)))
        assertNull(Announce.parse("not json".toByteArray()))
        assertNull(Announce.parse(pythonAnnounce.replace("incoming", "other").toByteArray()))
        assertNull(Announce.parse(pythonAnnounce.replace("image/jpeg", "text/plain").toByteArray()))
        assertNull(Announce.parse(pythonAnnounce.replace("3300000", "-1").toByteArray()))
        assertNull(Announce.parse(("{" + " ".repeat(3000) + "}").toByteArray()))
        // A missing name is shown as another device, never left blank.
        assertEquals("another device", Announce.parse(pythonAnnounce.replace("\"Laptop\"", "\" \"").toByteArray())!!.name)
    }

    @Test
    fun theHubEnvelopeUnwraps() {
        val header = "{\"from\":\"laptop\"}".toByteArray()
        val payload = byteArrayOf(1, 2, 3)
        val raw = byteArrayOf(0, 'm'.code.toByte(), 'c'.code.toByte(), '2'.code.toByte(), 'd'.code.toByte(), 0) +
            byteArrayOf(0, 0, 0, header.size.toByte()) + header + payload
        assertTrue(DataEnvelope.isEnvelope(raw))
        val (from, body) = DataEnvelope.unwrap(raw)!!
        assertEquals("laptop", from)
        assertArrayEquals(payload, body)
        assertFalse(DataEnvelope.isEnvelope("{\"v\":1}".toByteArray()))
        assertNull(DataEnvelope.unwrap(raw.copyOf(12))) // cut short
    }

    // --- The quiet notice ---

    private class Clock {
        val timers = mutableListOf<Pair<Long, () -> Unit>>()
        val shown = mutableListOf<String>()
        var hidden = 0
        fun fire() = timers.removeAt(0).second()
    }

    private fun notices(clock: Clock) = ImageNotices(
        "phone",
        schedule = { delay, run -> val entry = delay to run; clock.timers += entry; { clock.timers.remove(entry) } },
        show = { title, _, _ -> clock.shown += title },
        hide = { clock.hidden++ },
    )

    private val info = Announce("ab".repeat(32), "image/jpeg", 3_300_000, "Laptop", null)

    @Test
    fun anImageThatArrivesWithinASecondShowsNothing() {
        val clock = Clock()
        val n = notices(clock)
        n.incoming(info, "laptop")
        assertEquals(Announce.NOTICE_DELAY_MS, clock.timers.single().first)
        n.arrived(info.id)
        assertTrue(clock.timers.isEmpty())
        assertTrue(clock.shown.isEmpty())
    }

    @Test
    fun aSlowImageShowsSyncingThenReady() {
        val clock = Clock()
        val n = notices(clock)
        n.incoming(info, "laptop")
        clock.fire()
        assertEquals(listOf("Syncing image from Laptop…"), clock.shown)
        n.arrived("cd".repeat(32)) // some other image: still waiting
        assertEquals(1, clock.shown.size)
        n.arrived(info.id)
        assertEquals("Image from Laptop is ready to paste", clock.shown.last())
    }

    @Test
    fun anImageThatNeverComesSaysSo() {
        val clock = Clock()
        val n = notices(clock)
        n.incoming(info, "laptop")
        clock.fire()
        assertEquals(ImageNotices.timeoutMs(info.size), clock.timers.single().first)
        clock.fire()
        assertEquals("Image from Laptop didn't arrive", clock.shown.last())
    }

    @Test
    fun ourOwnAndOtherDevicesAnnouncesAreIgnored() {
        val clock = Clock()
        val n = notices(clock)
        n.incoming(info, "phone")
        n.incoming(info.copy(to = listOf("tablet")), "laptop")
        assertTrue(clock.timers.isEmpty())
    }

    @Test
    fun timeoutsAndSizesReadWell() {
        assertEquals(ImageNotices.TIMEOUT_MIN_MS, ImageNotices.timeoutMs(50_000))
        assertEquals(ImageNotices.TIMEOUT_MAX_MS, ImageNotices.timeoutMs(100_000_000))
        assertEquals("3.3 MB", ImageNotices.size(3_300_000))
        assertEquals("48 KB", ImageNotices.size(48_000))
        assertEquals("1 KB", ImageNotices.size(10))
    }
}
