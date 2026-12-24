package app.clipsync.android

import android.app.Activity
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.os.Bundle
import android.os.PersistableBundle
import android.util.Log
import app.clipsync.android.clip.ClipBlob
import app.clipsync.android.wire.ClipPayload
import java.io.ByteArrayOutputStream
import kotlin.random.Random

/**
 * DEBUG BUILDS ONLY. Puts a generated test image (never user data) on the clipboard in
 * the shapes real apps use, served from our own provider like Chrome serves from its
 * FileProvider. The helper then reads it through the same path as a real copy.
 *
 *   adb shell am start -n app.clipsync.android/.DebugClipActivity --es variant uri
 *
 * variant: clear    empty the clipboard (end of a test run, so no test clip is left to sync)
 *          uri      ClipData.newUri: description image/png, item = content URI (Chrome, Gallery)
 *          raw      hand-built ClipData: description image/png, item = URI, no provider lookup
 *          rawuri   ClipData.newRawUri: description text/uri-list only
 *          html     description text/html, image only inside <img src> (Samsung Notes shape, guessed)
 *          htmluri  html plus the URI on the same item
 *          richtext formatted text with no image (must arrive as plain text)
 *          text     plain text "clipsync-debug-<time>", or the value given
 * value:   with variant text: --es value CLIPSYNC-TEST-<something>, nothing else is taken
 * sensitive: --ez sensitive true marks that text as password managers do
 * format:  png (default) | jpeg | webp      width/height: pixels (default 640x480)
 * noise:   --ez noise true fills it with random pixels, for images of several MB
 */
class DebugClipActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val variant = intent.getStringExtra("variant") ?: "uri"
        val format = intent.getStringExtra("format") ?: "png"
        val width = intent.getIntExtra("width", 640).coerceIn(1, 8000)
        val height = intent.getIntExtra("height", 480).coerceIn(1, 8000)
        try {
            if (variant == "clear") {
                getSystemService(ClipboardManager::class.java).clearPrimaryClip()
                Log.i(TAG, "debug clip cleared")
                finish()
                return
            }
            val stamp = "clipsync-debug-${System.currentTimeMillis()}"
            val clip = when (variant) {
                "text" -> textClip(stamp)
                "richtext" -> ClipData.newHtmlText(LABEL, stamp, "<p><b>$stamp</b></p>")
                else -> imageClip(variant, format, width, height)
            }
            getSystemService(ClipboardManager::class.java).setPrimaryClip(clip)
            Log.i(TAG, "debug clip set: variant=$variant format=$format ${width}x$height")
        } catch (e: Exception) {
            Log.w(TAG, "debug clip failed: ${e.javaClass.simpleName}: ${e.message}")
        }
        finish()
    }

    private fun textClip(stamp: String): ClipData {
        val value = intent.getStringExtra("value") ?: stamp
        // Test values only: this must not be a way to put arbitrary text on the clipboard.
        require(value == stamp || value.matches(TEST_VALUE)) { "value" }
        val clip = ClipData.newPlainText(LABEL, value)
        if (intent.getBooleanExtra("sensitive", false)) {
            // ClipDescription.EXTRA_IS_SENSITIVE, which only exists from API 33.
            clip.description.extras = PersistableBundle().apply { putBoolean("android.content.extra.IS_SENSITIVE", true) }
        }
        return clip
    }

    private fun imageClip(variant: String, format: String, width: Int, height: Int): ClipData {
        val (mime, compress) = when (format) {
            "jpeg" -> "image/jpeg" to Bitmap.CompressFormat.JPEG
            "webp" -> "image/webp" to Bitmap.CompressFormat.WEBP_LOSSLESS
            else -> "image/png" to Bitmap.CompressFormat.PNG
        }
        val bytes = testImage(width, height, compress, intent.getBooleanExtra("noise", false))
        val payload = ClipPayload.image(bytes, if (mime == "image/webp") "image/webp" else mime)
        val uri = BlobStore.put(this, ClipBlob(mime, bytes), payload.contentHash())
        Log.i(TAG, "debug image: $mime, ${bytes.size} bytes")
        return when (variant) {
            "raw" -> ClipData(ClipDescription(LABEL, arrayOf(mime)), ClipData.Item(uri))
            "rawuri" -> ClipData.newRawUri(LABEL, uri)
            "html" -> ClipData(
                ClipDescription(LABEL, arrayOf(ClipDescription.MIMETYPE_TEXT_HTML)),
                ClipData.Item("", "<p><img src=\"$uri\"></p>", null, null),
            )
            "htmluri" -> ClipData(
                ClipDescription(LABEL, arrayOf(mime, ClipDescription.MIMETYPE_TEXT_HTML)),
                ClipData.Item("", "<p><img src=\"$uri\"></p>", null, uri),
            )
            else -> ClipData.newUri(contentResolver, LABEL, uri)
        }
    }

    /** A gradient with a time stamp in its pixels, so every run is a new clip. */
    private fun testImage(width: Int, height: Int, format: Bitmap.CompressFormat, noise: Boolean): ByteArray {
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        val paint = Paint()
        if (noise) {
            val row = IntArray(width)
            val random = Random(System.nanoTime())
            for (y in 0 until height) {
                for (x in 0 until width) row[x] = random.nextInt() or Color.BLACK
                bitmap.setPixels(row, 0, width, 0, y, width, 1)
            }
        } else for (y in 0 until height step 4) {
            paint.color = Color.rgb(y * 255 / height, 128, 255 - y * 255 / height)
            canvas.drawRect(0f, y.toFloat(), width.toFloat(), (y + 4).toFloat(), paint)
        }
        val seed = System.currentTimeMillis()
        for (i in 0 until 32) bitmap.setPixel(i % width, 0, if ((seed shr i) and 1L == 1L) Color.BLACK else Color.WHITE)
        return ByteArrayOutputStream().also { bitmap.compress(format, 95, it) }.toByteArray().also { bitmap.recycle() }
    }

    private companion object {
        const val TAG = "clipsync"
        const val LABEL = "clipsync-debug"
        val TEST_VALUE = Regex("CLIPSYNC-TEST-[A-Za-z0-9-]{1,40}")
    }
}
