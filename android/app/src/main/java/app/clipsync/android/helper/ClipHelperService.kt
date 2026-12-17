package app.clipsync.android.helper

import app.clipsync.android.BuildConfig
import android.annotation.SuppressLint
import android.content.AttributionSource
import android.content.ClipboardManager
import android.content.Context
import android.content.ContextWrapper
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.Parcel
import android.os.ParcelFileDescriptor
import android.os.RemoteException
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
 * Runs in its own process as the shell user (uid 2000), which holds
 * READ_CLIPBOARD_IN_BACKGROUND. It only watches the clipboard and hands each new clip to
 * the app; it has no network and no keys. Two ways to start it: as a Shizuku UserService
 * (old path) or by [HelperMain] through the app's own adb session (embedded helper).
 *
 * Only our app may call it: [allowCaller] checks the calling uid on every transaction (in the
 * embedded mode also that our package was not replaced since the helper started).
 *
 * Text forwarding ran on the phone 2026-12-05. The image path (ClipExtractor +
 * ShellContent) ran on the phone 2026-12-05 with debug-tool clips.
 */
@Keep
class ClipHelperService(
    context: Context,
    private val allowCaller: (Int) -> Boolean,
) : IClipHelper.Stub() {
    /** Shizuku's constructor. Shizuku's own server (shell) may call destroy() on unbind. */
    constructor(context: Context) : this(context, shizukuCallers(context.applicationInfo.uid))

    private val shell = ShellContext(context)
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    @Volatile private var sink: IClipSink? = null
    private var clipboard: ClipboardManager? = null
    private val listener = ClipboardManager.OnPrimaryClipChangedListener { worker.execute(::forward) }
    private val extractor = ClipExtractor(HelperOpener(), "${BuildConfig.APPLICATION_ID}.clips") { Log.i(TAG, it) }

    @SuppressLint("DiscouragedPrivateApi")
    override fun setSink(sink: IClipSink?) {
        this.sink = sink
        // Without a death link, isBinderAlive stays true after the app dies until a call to it
        // fails, and a locked phone makes no calls; the embedded watcher would then never
        // hand its binder to the restarted app.
        sink?.asBinder()?.let { b ->
            try {
                b.linkToDeath({ if (this.sink?.asBinder() === b) this.sink = null }, 0)
            } catch (e: RemoteException) {
                if (this.sink?.asBinder() === b) this.sink = null
            }
        }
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

    /** One read of what is on the clipboard now, after [setSink] (its posted setup runs first). */
    override fun readCurrent(once: IClipSink?) {
        once ?: return
        main.post {
            worker.execute {
                // The app holds incoming clips until this read answers, so it must always answer.
                if (!forwardTo(once, "current clip")) runCatching { once.onNothing() }
            }
        }
    }

    override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
        if (code != INTERFACE_TRANSACTION) {
            val uid = Binder.getCallingUid()
            if (!allowCaller(uid)) {
                Log.w(TAG, "refused a call from uid $uid")
                throw SecurityException("not the clipsync app")
            }
        }
        return super.onTransact(code, data, reply, flags)
    }

    override fun helperVersion(): Int = VERSION

    /** True while the app's sink binder is alive (the embedded starter re-sends its binder when not). */
    fun hasLiveSink(): Boolean = sink?.asBinder()?.let { it.isBinderAlive && it.pingBinder() } == true

    override fun destroy() {
        clipboard?.removePrimaryClipChangedListener(listener)
        System.exit(0)
    }

    private fun forward() {
        val target = sink ?: return Unit.also { Log.i(TAG, "clipboard changed, but the app is not connected") }
        forwardTo(target, "clipboard changed")
    }

    /** Never logs clip content: only types, counts, sizes and provider authorities. */
    private fun forwardTo(target: IClipSink, why: String): Boolean {
        try {
            val clip = clipboard?.primaryClip
            if (clip == null || clip.itemCount == 0) {
                Log.i(TAG, "$why: empty or cleared")
                return false
            }
            val blob = extractor.extract(clip) ?: return false
            Log.i(TAG, "$why: ${blob.mime}, ${blob.bytes.size} bytes")
            send(target, blob)
            return true
        } catch (e: Exception) {
            Log.w(TAG, "could not forward a clip: ${ClipPick.describeError(e)}")
            return false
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

    companion object {
        private const val TAG = "clipsync-helper"
        private const val SHELL_PACKAGE = "com.android.shell"

        /** Bump when the helper's code or interface changes (also Shizuku's UserServiceArgs version). */
        const val VERSION = 7 // 6: marks clips read from our own provider; 7: and from the keyboard (2026-12-18)

        private fun shizukuCallers(appUid: Int): (Int) -> Boolean = { uid -> uid == appUid || uid == 2000 || uid == 0 }
    }
}
