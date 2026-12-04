package app.clipsync.android

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Limits
import java.io.File
import java.io.FileNotFoundException

private val EXTENSIONS = mapOf(
    "image/png" to "png",
    "image/jpeg" to "jpg",
    "image/webp" to "webp",
    "image/gif" to "gif",
)

private fun imageDir(context: Context) = File(context.cacheDir, "clips").apply { mkdirs() }

object Clipboard {
    /** Writing is allowed from the background; images go on the clipboard as a content URI. */
    fun write(context: Context, payload: ClipPayload) {
        val manager = context.getSystemService(ClipboardManager::class.java)
        val clip = if (payload.kind == "text") {
            ClipData.newPlainText("clipsync", payload.text)
        } else {
            val dir = imageDir(context)
            dir.listFiles()?.forEach { it.delete() } // keep only the latest
            val name = payload.contentHash() + "." + EXTENSIONS.getValue(payload.mime)
            File(dir, name).writeBytes(payload.body)
            val uri = Uri.parse("content://${context.packageName}.clips/$name")
            ClipData.newUri(context.contentResolver, "clipsync", uri)
        }
        manager.setPrimaryClip(clip)
    }

    /** Only works while one of our windows has focus (the tile's trampoline activity). */
    fun read(context: Context): ClipPayload? {
        val clip = context.getSystemService(ClipboardManager::class.java).primaryClip ?: return null
        if (clip.itemCount == 0) return null
        if (clip.description.extras?.getBoolean("android.content.extra.IS_SENSITIVE") == true) return null
        val item = clip.getItemAt(0)
        return try {
            val uri = item.uri
            val mime = uri?.let { context.contentResolver.getType(it) }
            if (uri != null && mime != null && mime in Limits.IMAGE_MIMES) {
                val data = context.contentResolver.openInputStream(uri)?.use { it.readNBytesCompat(Limits.MAX_IMAGE_BYTES) }
                data?.let { ClipPayload.image(it, mime) }
            } else {
                item.text?.toString()?.let { ClipPayload.text(it) }
            }
        } catch (e: Exception) {
            null
        }
    }
}

/** Reads the whole stream, or returns null if it is longer than [limit]. */
fun java.io.InputStream.readNBytesCompat(limit: Int): ByteArray? {
    val out = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(64 * 1024)
    while (true) {
        val count = read(buffer)
        if (count < 0) return out.toByteArray()
        if (out.size() + count > limit) return null
        out.write(buffer, 0, count)
    }
}

/** Read-only access to the one received image, granted per paste by the clipboard service. */
class ImageProvider : ContentProvider() {
    override fun onCreate() = true

    override fun getType(uri: Uri): String? {
        val extension = uri.lastPathSegment?.substringAfterLast('.')
        return EXTENSIONS.entries.firstOrNull { it.value == extension }?.key
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val name = uri.lastPathSegment ?: throw FileNotFoundException()
        if (mode != "r" || !name.matches(Regex("[0-9a-f]{64}\\.[a-z]+"))) throw FileNotFoundException()
        return ParcelFileDescriptor.open(File(imageDir(context!!), name), ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0
}
