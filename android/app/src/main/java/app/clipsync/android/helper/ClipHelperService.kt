package app.clipsync.android.helper

import android.annotation.SuppressLint
import android.content.AttributionSource
import android.content.ClipboardManager
import android.content.Context
import android.content.ContextWrapper
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.util.Log
import androidx.annotation.Keep
import app.clipsync.android.wire.Limits
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.util.concurrent.Executors

/**
 * Shizuku UserService: runs in its own process as the shell user (uid 2000), which holds
 * READ_CLIPBOARD_IN_BACKGROUND. It only watches the clipboard and hands each new clip to
 * the app; it has no network and no keys.
 *
 * NOT RUN ON A DEVICE YET.
 */
@Keep
class ClipHelperService(context: Context) : IClipHelper.Stub() {
    private val shell = ShellContext(context)
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    @Volatile private var sink: IClipSink? = null
    private var clipboard: ClipboardManager? = null
    private val listener = ClipboardManager.OnPrimaryClipChangedListener { worker.execute(::forward) }

    @SuppressLint("DiscouragedPrivateApi")
    override fun setSink(sink: IClipSink?) {
        this.sink = sink
        main.post {
            if (clipboard != null) return@post
            try {
                // The system service checks that the package name belongs to the calling
                // uid, so the manager has to be built on a "com.android.shell" context.
                val constructor = ClipboardManager::class.java
                    .getDeclaredConstructor(Context::class.java, Handler::class.java)
                constructor.isAccessible = true
                clipboard = constructor.newInstance(shell, main).also {
                    it.addPrimaryClipChangedListener(listener)
                }
                Log.i(TAG, "listening")
            } catch (e: Exception) {
                Log.e(TAG, "cannot listen to the clipboard: ${e.javaClass.simpleName}")
            }
        }
    }

    override fun destroy() {
        clipboard?.removePrimaryClipChangedListener(listener)
        System.exit(0)
    }

    /** Never logs clip content. */
    private fun forward() {
        val target = sink ?: return
        try {
            val clip = clipboard?.primaryClip ?: return // cleared (Android does after 1 h)
            if (clip.itemCount == 0) return
            // Password managers mark their clips; those never leave the phone.
            if (clip.description.extras?.getBoolean("android.content.extra.IS_SENSITIVE") == true) return
            val item = clip.getItemAt(0)
            val uri = item.uri
            val imageMime = uri?.let { shell.contentResolver.getType(it) }?.takeIf { it in Limits.IMAGE_MIMES }
            val mime: String
            val data: ByteArray
            if (uri != null && imageMime != null) {
                data = shell.contentResolver.openInputStream(uri)?.use { readAtMost(it, Limits.MAX_IMAGE_BYTES) }
                    ?: return
                mime = imageMime
            } else {
                data = item.text?.toString()?.toByteArray(Charsets.UTF_8) ?: return
                if (data.size > Limits.MAX_TEXT_BYTES) return
                mime = "text/plain"
            }
            if (data.isEmpty()) return
            Log.i(TAG, "clipboard changed: $mime, ${data.size} bytes")
            send(target, mime, data)
        } catch (e: Exception) {
            Log.w(TAG, "could not forward a clip: ${e.javaClass.simpleName}")
        }
    }

    private fun send(target: IClipSink, mime: String, data: ByteArray) {
        val (read, write) = ParcelFileDescriptor.createPipe()
        read.use { target.onClip(mime, it) } // oneway: the app reads on its own thread
        ParcelFileDescriptor.AutoCloseOutputStream(write).use { it.write(data) }
    }

    private fun readAtMost(input: InputStream, limit: Int): ByteArray? {
        val out = ByteArrayOutputStream()
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) return out.toByteArray()
            if (out.size() + count > limit) return null
            out.write(buffer, 0, count)
        }
    }

    private class ShellContext(base: Context) : ContextWrapper(base) {
        override fun getPackageName() = SHELL_PACKAGE
        override fun getOpPackageName() = SHELL_PACKAGE
        override fun getApplicationContext(): Context = this

        override fun getAttributionSource(): AttributionSource {
            check(Build.VERSION.SDK_INT >= 31)
            return AttributionSource.Builder(SHELL_UID).setPackageName(SHELL_PACKAGE).build()
        }
    }

    private companion object {
        const val TAG = "clipsync-helper"
        const val SHELL_PACKAGE = "com.android.shell"
        const val SHELL_UID = 2000
    }
}
