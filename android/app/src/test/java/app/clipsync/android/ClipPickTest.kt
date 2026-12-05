package app.clipsync.android

import app.clipsync.android.clip.Candidate
import app.clipsync.android.clip.ClipPick
import app.clipsync.android.clip.ItemInfo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ClipPickTest {
    private val chromeUri = "content://com.android.chrome.FileProvider/images/screenshot/secret-name.png"

    @Test
    fun chromeShapeGivesTheUriWithTheImageHint() {
        val got = ClipPick.candidates(listOf("image/png"), listOf(ItemInfo(null, null, chromeUri)))
        assertEquals(listOf(Candidate.Stream(chromeUri, "image/png", fromHtml = false)), got)
    }

    @Test
    fun imagesComeBeforeTextAndHtmlImagesAfterUris() {
        val html = """<p>caption</p><IMG alt="x" src='content://notes.provider/a/1.jpg?x=1&amp;y=2'>"""
        val items = listOf(
            ItemInfo("caption", html, null),
            ItemInfo(null, null, chromeUri),
        )
        val got = ClipPick.candidates(listOf("text/html", "image/jpeg"), items)
        assertEquals(
            listOf(
                Candidate.Stream(chromeUri, "image/jpeg", false),
                Candidate.Stream("content://notes.provider/a/1.jpg?x=1&y=2", "image/jpeg", true),
                Candidate.Text("caption"),
            ),
            got,
        )
    }

    @Test
    fun samsungNotesShapeWithoutTextStillFindsTheImage() {
        // 2026-12-05: Samsung Notes image copy, description text/html, no plain text.
        val items = listOf(ItemInfo(null, "<img src=\"content://com.samsung.notes/clip/2.jpg\">", null))
        val got = ClipPick.candidates(listOf("text/html"), items)
        assertEquals(listOf(Candidate.Stream("content://com.samsung.notes/clip/2.jpg", null, true)), got)
    }

    @Test
    fun htmlWithoutAContentImageIsSentAsItsPlainText() {
        val items = listOf(ItemInfo("rich words", "<p><b>rich words</b><img src=\"https://x/a.png\"></p>", null))
        assertEquals(listOf(Candidate.Text("rich words")), ClipPick.candidates(listOf("text/html"), items))
    }

    @Test
    fun plainTextAndNonContentUrisAreNotStreams() {
        assertEquals(listOf(Candidate.Text("probe-bg-1")), ClipPick.candidates(listOf("text/plain"), listOf(ItemInfo("probe-bg-1", null, null))))
        val web = ClipPick.candidates(listOf("text/uri-list"), listOf(ItemInfo("https://x", null, "https://example.com/a.png")))
        assertEquals(listOf(Candidate.Text("https://x")), web)
        assertEquals(emptyList<Candidate>(), ClipPick.candidates(emptyList(), listOf(ItemInfo("", null, null))))
        assertEquals(1, ClipPick.candidates(listOf("image/*"), listOf(ItemInfo(null, null, chromeUri), ItemInfo(null, null, chromeUri))).size)
        assertEquals(null, (ClipPick.candidates(listOf("image/*"), listOf(ItemInfo(null, null, chromeUri)))[0] as Candidate.Stream).hint)
    }

    @Test
    fun logLinesCarryNoContent() {
        val items = listOf(ItemInfo("my secret text", "<b>my secret html</b><img src=\"content://a.b/x/y.png\">", chromeUri))
        val line = ClipPick.describe(listOf("text/html", "image/png"), items)
        assertEquals("items=1 types=[text/html,image/png] #0{uri=content://com.android.chrome.FileProvider text=14ch html=54ch img=1}", line)
        assertFalse(line.contains("secret"))
    }

    @Test
    fun errorsAreRedactedToTheAuthority() {
        val e = SecurityException("Permission Denial: reading $chromeUri from pid=1, uid=2000 requires grant")
        val text = ClipPick.describeError(e)
        assertTrue(text, text.startsWith("SecurityException: Permission Denial: reading content://com.android.chrome.FileProvider/… from pid=1, uid=2000"))
        assertFalse(text.contains("secret-name"))
        assertEquals("content://media", ClipPick.authorityOf("content://0@media/external/images/1"))
        assertEquals("IllegalStateException", ClipPick.describeError(IllegalStateException()))
    }
}
