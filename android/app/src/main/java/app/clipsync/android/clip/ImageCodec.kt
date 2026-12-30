package app.clipsync.android.clip

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import app.clipsync.android.wire.Limits
import java.io.ByteArrayOutputStream

/** Result of making an image sendable. [note] is a content-free log line. */
class Prepared(val blob: ClipBlob?, val note: String)

/**
 * Makes a copied image sendable: within [Limits.MAX_IMAGE_BYTES]. A wire image type that
 * already fits is not touched (2026-12-18: any of [Limits.IMAGE_MIMES], not only PNG and
 * JPEG), so the hash stays that of the clipboard bytes and the echo of a clip we wrote is
 * still recognised. A bigger one, or a BMP, becomes PNG or JPEG. Runs in the app process
 * (Android graphics), policy in [ImageFit].
 */
object ImageCodec {
    /** Largest decoded size; bigger sources are subsampled while decoding. */
    private const val MAX_DECODE_PIXELS = 24_000_000L

    /** The image as it will be sent: as is if it fits [limit], else re-encoded smaller. */
    fun prepare(blob: ClipBlob, limit: Int = Limits.MAX_IMAGE_BYTES): Prepared {
        val inBytes = blob.bytes.size
        if (!ImageFit.needsReencode(blob.mime, inBytes, limit)) return Prepared(blob, "image kept: ${blob.mime}, $inBytes bytes")
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(blob.bytes, 0, inBytes, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            return Prepared(null, "image dropped: ${blob.mime}, $inBytes bytes, cannot decode")
        }
        var sample = 1
        while (bounds.outWidth.toLong() * bounds.outHeight / (sample.toLong() * sample) > MAX_DECODE_PIXELS) sample *= 2
        val bitmap = BitmapFactory.decodeByteArray(blob.bytes, 0, inBytes, BitmapFactory.Options().apply { inSampleSize = sample })
            ?: return Prepared(null, "image dropped: ${blob.mime}, $inBytes bytes, cannot decode")
        try {
            val fitted = ImageFit.fit(blob.mime, bitmap.width, bitmap.height, limit) { encode(bitmap, it) }
                ?: return Prepared(null, "image dropped: ${blob.mime}, $inBytes bytes, cannot fit $limit bytes")
            val a = fitted.attempt
            return Prepared(
                ClipBlob(fitted.mime, fitted.bytes, blob.name),
                "image converted: ${blob.mime} $inBytes bytes ${bounds.outWidth}x${bounds.outHeight} -> " +
                    "${fitted.mime} ${fitted.bytes.size} bytes ${a.width}x${a.height} q${a.quality}",
            )
        } finally {
            bitmap.recycle()
        }
    }

    /**
     * The image as [target] (image/png or image/jpeg) at full size, for an app that pastes only
     * that type, or for the Always PNG / Always JPEG setting. Null if it cannot be decoded.
     */
    fun convert(bytes: ByteArray, target: String): ByteArray? {
        val format = when (target) {
            "image/png" -> ImageFormat.PNG
            "image/jpeg" -> ImageFormat.JPEG
            else -> return null
        }
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var sample = 1
        while (bounds.outWidth.toLong() * bounds.outHeight / (sample.toLong() * sample) > MAX_DECODE_PIXELS) sample *= 2
        val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
            ?: return null
        return try {
            encode(bitmap, EncodeAttempt(format, if (format == ImageFormat.PNG) 100 else ImageFit.JPEG_QUALITIES[0], bitmap.width, bitmap.height))
        } finally {
            bitmap.recycle()
        }
    }

    private fun encode(source: Bitmap, attempt: EncodeAttempt): ByteArray? {
        var bitmap = source
        if (attempt.width != source.width || attempt.height != source.height) {
            bitmap = Bitmap.createScaledBitmap(source, attempt.width, attempt.height, true)
        }
        if (attempt.format == ImageFormat.JPEG && bitmap.hasAlpha()) {
            // JPEG has no alpha: put the picture on white, as most apps do.
            val flat = Bitmap.createBitmap(bitmap.width, bitmap.height, Bitmap.Config.ARGB_8888)
            Canvas(flat).apply {
                drawColor(Color.WHITE)
                drawBitmap(bitmap, 0f, 0f, Paint(Paint.FILTER_BITMAP_FLAG))
            }
            if (bitmap !== source) bitmap.recycle()
            bitmap = flat
        }
        return try {
            val out = ByteArrayOutputStream()
            val format = if (attempt.format == ImageFormat.PNG) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG
            if (bitmap.compress(format, attempt.quality, out)) out.toByteArray() else null
        } finally {
            if (bitmap !== source) bitmap.recycle()
        }
    }
}
