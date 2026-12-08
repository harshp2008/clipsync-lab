package app.clipsync.android

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import android.util.Log
import app.clipsync.android.clip.BlobTypes
import app.clipsync.android.clip.ClipBlob
import app.clipsync.android.clip.ClipExtractor
import app.clipsync.android.clip.ImageCodec
import app.clipsync.android.clip.StreamOpener
import app.clipsync.android.wire.ClipPayload
import java.io.File
import java.io.FileNotFoundException
import java.io.InputStream

private const val TAG = "clipsync"

/**
 * The one received non-text clip, kept in app cache and served by [ImageProvider].
 * Generic: any MIME with a known extension; files and contacts will add theirs.
 */
object BlobStore {
    private val NAME = Regex("[0-9a-f]{64}\\.[a-z0-9]+")

    fun dir(context: Context) = File(context.cacheDir, "clips").apply { mkdirs() }

    /** Replaces the stored clip and returns its content URI. */
    fun put(context: Context, blob: ClipBlob, hash: String): Uri {
        val extension = BlobTypes.extensionFor(blob.mime) ?: throw IllegalArgumentException("no extension for ${blob.mime}")
        val dir = dir(context)
        // Keep the one before too: an incoming image can be replaced at once by our newer copy and
        // must still be readable from the clipboard history.
        dir.listFiles()?.sortedByDescending { it.lastModified() }?.drop(1)?.forEach { it.delete() }
        val name = "$hash.$extension"
        File(dir, name).writeBytes(blob.bytes)
        return Uri.parse("content://${context.packageName}.clips/$name")
    }

    fun file(context: Context, uri: Uri): File? {
        val name = uri.lastPathSegment ?: return null
        if (!name.matches(NAME)) return null
        return File(dir(context), name).takeIf { it.isFile }
    }

    fun mimeOf(uri: Uri): String? = uri.lastPathSegment?.substringAfterLast('.', "")?.let(BlobTypes::mimeForExtension)

    /** What a paste target shows as the file name: never the hash. */
    fun displayName(uri: Uri): String = "clipsync." + (uri.lastPathSegment?.substringAfterLast('.') ?: "bin")
}

object Clipboard {
    /** Writing is allowed from the background; non-text clips go on as a content URI. */
    fun write(context: Context, payload: ClipPayload) {
        val manager = context.getSystemService(ClipboardManager::class.java)
        val clip = if (payload.kind == "text") {
            ClipData.newPlainText("clipsync", payload.text)
        } else {
            val uri = BlobStore.put(context, BlobTypes.fromPayload(payload), payload.contentHash())
            // newUri asks our provider for the type, so the description says image/png
            // (or jpeg...) and paste targets that filter on image/* accept it. Readers get
            // a read grant from the clipboard service when they read the clip.
            ClipData.newUri(context.contentResolver, "clipsync", uri)
        }
        manager.setPrimaryClip(clip)
    }

    /** Only works while one of our windows has focus (the tile's trampoline activity). */
    fun read(context: Context): ClipPayload? {
        val clip = context.getSystemService(ClipboardManager::class.java).primaryClip ?: return null
        if (clip.itemCount == 0) return null
        return try {
            val opener = object : StreamOpener {
                override fun type(uri: Uri) = context.contentResolver.getType(uri)
                override fun open(uri: Uri): InputStream =
                    context.contentResolver.openInputStream(uri) ?: throw FileNotFoundException("no stream")
            }
            var blob = ClipExtractor(opener) { Log.i(TAG, it) }.extract(clip) ?: return null
            if (BlobTypes.isImage(blob.mime)) {
                val prepared = ImageCodec.prepare(blob)
                Log.i(TAG, prepared.note)
                blob = prepared.blob ?: return null
            }
            BlobTypes.toPayload(blob)
        } catch (e: Exception) {
            null
        }
    }
}

/**
 * Read-only access to the one received clip, granted per paste by the clipboard service.
 * Answers the OpenableColumns query: several paste targets ask for a name and size first.
 */
class ImageProvider : ContentProvider() {
    override fun onCreate() = true

    override fun getType(uri: Uri): String? = BlobStore.mimeOf(uri)

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw FileNotFoundException("read only")
        val file = BlobStore.file(context!!, uri) ?: throw FileNotFoundException("gone")
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? {
        val file = BlobStore.file(context!!, uri) ?: return null
        val columns = projection?.filter { it == OpenableColumns.DISPLAY_NAME || it == OpenableColumns.SIZE }?.toTypedArray()
            ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        return MatrixCursor(columns, 1).apply {
            addRow(columns.map { if (it == OpenableColumns.SIZE) file.length() else BlobStore.displayName(uri) })
        }
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0
}
