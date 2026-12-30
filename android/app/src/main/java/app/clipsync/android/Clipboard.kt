package app.clipsync.android

import android.content.ClipData
import android.content.res.AssetFileDescriptor
import android.os.Bundle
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
import app.clipsync.android.clip.ImageSniffer
import app.clipsync.android.clip.PasteTypes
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

    /** The cache folder that holds the received clip. */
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
        // Converted copies of clips that are gone go too.
        val kept = dir.listFiles()?.map { it.name.substringBefore('.') }?.toSet() ?: emptySet()
        typedDir(context).listFiles()?.filter { it.name.substringBefore('.') !in kept }?.forEach { it.delete() }
        return Uri.parse("content://${context.packageName}.clips/$name")
    }

    private fun typedDir(context: Context) = File(context.cacheDir, "clips-typed").apply { mkdirs() }

    /**
     * The stored clip of [uri] as [mime], converted on first use and kept next to it (2026-12-18:
     * the PNG copy an app gets when it cannot paste the original type). Null if it cannot be made.
     */
    @Synchronized
    fun typed(context: Context, uri: Uri, mime: String): File? {
        val source = file(context, uri) ?: return null
        val extension = BlobTypes.extensionFor(mime) ?: return null
        val out = File(typedDir(context), source.name.substringBefore('.') + ".$extension")
        if (out.isFile) return out
        val bytes = ImageCodec.convert(source.readBytes(), mime) ?: return null
        val partial = File(out.path + ".part")
        partial.writeBytes(bytes)
        return out.takeIf { partial.renameTo(it) }
    }

    /** The stored clip file behind one of our content URIs, or null. */
    fun file(context: Context, uri: Uri): File? {
        val name = uri.lastPathSegment ?: return null
        if (!name.matches(NAME)) return null
        return File(dir(context), name).takeIf { it.isFile }
    }

    /** The MIME type of one of our content URIs, from its extension. */
    fun mimeOf(uri: Uri): String? = uri.lastPathSegment?.substringAfterLast('.', "")?.let(BlobTypes::mimeForExtension)

    /** What a paste target shows as the file name: never the hash. */
    fun displayName(uri: Uri): String = "clipsync." + (uri.lastPathSegment?.substringAfterLast('.') ?: "bin")
}

/** Reads and writes the system clipboard, and holds the "Paste images as" setting. */
object Clipboard {
    /** The "Paste images as" setting: one of [PasteTypes.MODES]. */
    fun pasteMode(context: Context): String =
        PasteTypes.mode(context.getSharedPreferences("clipsync", Context.MODE_PRIVATE).getString(PASTE_MODE_KEY, null))

    /** Save the "Paste images as" setting. */
    fun setPasteMode(context: Context, mode: String) {
        context.getSharedPreferences("clipsync", Context.MODE_PRIVATE).edit().putString(PASTE_MODE_KEY, PasteTypes.mode(mode)).apply()
    }

    const val PASTE_MODE_KEY = "image_paste_format"

    /**
     * Writing is allowed from the background; non-text clips go on as a content URI. Returns
     * what the clipboard holds now, as the helper will read it back: for an image converted by
     * Always PNG / Always JPEG that is the converted image, so its echo is still recognised.
     */
    fun write(context: Context, payload: ClipPayload): ClipPayload {
        val manager = context.getSystemService(ClipboardManager::class.java)
        var stored = payload
        val clip = if (payload.kind == "text") {
            ClipData.newPlainText(BlobTypes.OWN_CLIP_LABEL, payload.text)
        } else {
            var blob = BlobTypes.fromPayload(payload)
            val target = PasteTypes.storedType(blob.mime, pasteMode(context))
            if (BlobTypes.isImage(blob.mime) && target != blob.mime) {
                val converted = ImageCodec.convert(blob.bytes, target)
                if (converted != null) blob = ClipBlob(target, converted)
                else Log.w(TAG, "could not convert ${blob.mime} to $target, kept as it is")
            }
            // What the helper will report: it sniffs the type from the bytes.
            val readBack = ImageSniffer.mimeOf(blob.bytes)?.takeIf { it != blob.mime } ?: blob.mime
            stored = runCatching { ClipPayload.of(payload.kind, readBack, blob.bytes) }.getOrElse {
                runCatching { ClipPayload.of(payload.kind, blob.mime, blob.bytes) }.getOrDefault(payload)
            }
            val uri = BlobStore.put(context, blob, stored.contentHash())
            // newUri asks our provider for the type and the stream types, so the description
            // lists the original type and the PNG copy (one item, one clipboard history entry),
            // and paste targets that filter on image/* accept it. Readers get a read grant from
            // the clipboard service when they read the clip.
            ClipData.newUri(context.contentResolver, BlobTypes.OWN_CLIP_LABEL, uri)
        }
        manager.setPrimaryClip(clip)
        return stored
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
            var blob = ClipExtractor(opener, log = { Log.i(TAG, it) }).extract(clip) ?: return null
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

    /** The stored type and, in the Native setting, the PNG copy (PasteTypes.offered). */
    override fun getStreamTypes(uri: Uri, mimeTypeFilter: String): Array<String>? {
        val stored = BlobStore.mimeOf(uri) ?: return null
        val types = PasteTypes.offered(stored, Clipboard.pasteMode(context!!)).filter { PasteTypes.matches(it, mimeTypeFilter) }
        return types.toTypedArray().takeIf { it.isNotEmpty() }
    }

    /** An app that asks for a type the stored image is not gets the converted copy. */
    override fun openTypedAssetFile(uri: Uri, mimeTypeFilter: String, opts: Bundle?): AssetFileDescriptor? {
        val stored = BlobStore.mimeOf(uri) ?: throw FileNotFoundException("gone")
        if (PasteTypes.matches(stored, mimeTypeFilter)) return super.openTypedAssetFile(uri, mimeTypeFilter, opts)
        val target = PasteTypes.offered(stored, Clipboard.pasteMode(context!!)).firstOrNull { PasteTypes.matches(it, mimeTypeFilter) }
            ?: throw FileNotFoundException("not offered as $mimeTypeFilter")
        val file = BlobStore.typed(context!!, uri, target) ?: throw FileNotFoundException("cannot convert")
        Log.i(TAG, "pasted as $target (converted from $stored)")
        return AssetFileDescriptor(ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY), 0, file.length())
    }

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
