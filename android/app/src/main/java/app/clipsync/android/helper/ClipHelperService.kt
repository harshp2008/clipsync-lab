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
import android.net.Uri
import app.clipsync.android.clip.ClipBlob
import app.clipsync.android.clip.ClipExtractor
import app.clipsync.android.clip.ClipPick
import app.clipsync.android.clip.StreamOpener
import java.io.FileNotFoundException
import java.io.InputStream
import java.util.concurrent.Executors

/**
 * Shizuku UserService: runs in its own process as the shell user (uid 2000), which holds
 * READ_CLIPBOARD_IN_BACKGROUND. It only watches the clipboard and hands each new clip to
 * the app; it has no network and no keys.
 *
 * Text forwarding ran on the phone 2026-12-05. The image path (ClipExtractor +
 * ShellContent) is NOT RUN ON A DEVICE YET.
 */
@Keep
class ClipHelperService(context: Context) : IClipHelper.Stub() {
    private val shell = ShellContext(context)
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    @Volatile private var sink: IClipSink? = null
    private var clipboard: ClipboardManager? = null
    private val listener = ClipboardManager.OnPrimaryClipChangedListener { worker.execute(::forward) }
    private val extractor = ClipExtractor(HelperOpener()) { Log.i(TAG, it) }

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

    /** Never logs clip content: only types, counts, sizes and provider authorities. */
    private fun forward() {
        val target = sink ?: return Unit.also { Log.i(TAG, "clipboard changed, but the app is not connected") }
        try {
            val clip = clipboard?.primaryClip
            if (clip == null || clip.itemCount == 0) {
                Log.i(TAG, "clipboard changed: empty or cleared")
                return
            }
            // Password managers mark their clips; those never leave the phone.
            if (clip.description.extras?.getBoolean("android.content.extra.IS_SENSITIVE") == true) {
                Log.i(TAG, "clipboard changed: sensitive, not sent")
                return
            }
            val blob = extractor.extract(clip) ?: return
            Log.i(TAG, "clipboard changed: ${blob.mime}, ${blob.bytes.size} bytes")
            send(target, blob)
        } catch (e: Exception) {
            Log.w(TAG, "could not forward a clip: ${ClipPick.describeError(e)}")
        }
    }

    private fun send(target: IClipSink, blob: ClipBlob) {
        val (read, write) = ParcelFileDescriptor.createPipe()
        read.use { target.onClip(blob.mime, blob.name, it) } // oneway: the app reads on its own thread
        ParcelFileDescriptor.AutoCloseOutputStream(write).use { it.write(blob.bytes) }
    }

    /**
     * Shell identity first (the route that holds the clipboard's URI grant). If that
     * fails, the old ContentResolver route is tried too, only so its error is logged.
     */
    private inner class HelperOpener : StreamOpener {
        private val shellContent = ShellContent(ShellContent.shellAttribution())

        override fun type(uri: Uri): String? = try {
            shellContent.type(uri)
        } catch (e: Exception) {
            Log.w(TAG, "shell getType failed: ${ClipPick.authorityOf(uri.toString())} ${ClipPick.describeError(e)}")
            shell.contentResolver.getType(uri)
        }

        override fun open(uri: Uri): InputStream = try {
            shellContent.open(uri)
        } catch (e: Exception) {
            Log.w(TAG, "shell open failed: ${ClipPick.authorityOf(uri.toString())} ${ClipPick.describeError(e)}")
            try {
                shell.contentResolver.openInputStream(uri) ?: throw FileNotFoundException("resolver returned null")
            } catch (e2: Exception) {
                Log.w(TAG, "resolver open failed: ${ClipPick.authorityOf(uri.toString())} ${ClipPick.describeError(e2)}")
                throw e
            }
        }
    }

    private class ShellContext(base: Context) : ContextWrapper(base) {
        override fun getPackageName() = SHELL_PACKAGE
        override fun getOpPackageName() = SHELL_PACKAGE
        override fun getApplicationContext(): Context = this

        override fun getAttributionSource(): AttributionSource {
            check(Build.VERSION.SDK_INT >= 31)
            return ShellContent.shellAttribution()!!
        }
    }

    private companion object {
        const val TAG = "clipsync-helper"
        const val SHELL_PACKAGE = "com.android.shell"
        const val SHELL_UID = 2000
    }
}
