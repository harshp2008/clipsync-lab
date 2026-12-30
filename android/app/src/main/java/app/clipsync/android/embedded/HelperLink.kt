package app.clipsync.android.embedded

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.net.Uri
import android.os.Binder
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import app.clipsync.android.helper.ClipHelperService
import app.clipsync.android.helper.IClipHelper
import app.clipsync.android.helper.ProviderCall
import java.util.concurrent.CopyOnWriteArraySet

/**
 * Receives the embedded helper's binder. Only a caller running as shell (uid 2000) or root can
 * hand one over; the manifest also guards it with INTERACT_ACROSS_USERS_FULL, which apps
 * cannot hold. The binder is checked (descriptor and version) before it is used.
 */
class HelperProvider : ContentProvider() {
    override fun call(method: String, arg: String?, extras: Bundle?): Bundle? {
        val uid = Binder.getCallingUid()
        if (method != ProviderCall.METHOD) return null
        if (uid != SHELL_UID && uid != 0) {
            Log.w(TAG, "helper binder refused from uid $uid")
            return null
        }
        val binder = extras?.getBinder(ProviderCall.EXTRA_BINDER) ?: return null
        val ok = HelperLink.attach(binder)
        return Bundle().apply { putBoolean("ok", ok) }
    }

    override fun onCreate() = true
    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, selectionArgs: Array<out String>?, sortOrder: String?): Cursor? = null
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?) = 0

    private companion object {
        const val TAG = "clipsync"
        const val SHELL_UID = 2000
    }
}

/** The embedded helper as seen by the app: at most one live binder, listeners on the main thread. */
object HelperLink {
    private const val TAG = "clipsync"
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<Listener>()

    @Volatile
    var helper: IClipHelper? = null
        private set

    interface Listener {
        fun onHelperAttached(helper: IClipHelper)
        fun onHelperDetached()
    }

    val alive: Boolean get() = helper?.asBinder()?.isBinderAlive == true

    /** Be told when a helper attaches or detaches. */
    fun addListener(l: Listener) {
        listeners += l
        helper?.let { h -> main.post { if (helper === h) l.onHelperAttached(h) } }
    }

    /** Stop being told about the helper. */
    fun removeListener(l: Listener) {
        listeners -= l
    }

    /** Called from the provider (binder thread). */
    fun attach(binder: IBinder): Boolean {
        if (binder.interfaceDescriptor != IClipHelper.DESCRIPTOR) {
            Log.w(TAG, "helper binder has the wrong interface")
            return false
        }
        val h = IClipHelper.Stub.asInterface(binder)
        val version = runCatching { h.helperVersion() }.getOrDefault(-1)
        if (version != ClipHelperService.VERSION) {
            Log.i(TAG, "helper version $version is not ${ClipHelperService.VERSION}: asking it to exit")
            runCatching { h.destroy() }
            return false
        }
        if (helper?.asBinder() == binder) return true
        try {
            binder.linkToDeath({ onDeath(binder) }, 0)
        } catch (e: Exception) {
            return false
        }
        helper = h
        Log.i(TAG, "embedded helper attached")
        main.post { if (helper === h) listeners.forEach { it.onHelperAttached(h) } }
        return true
    }

    /** Ask the running helper to exit (Restart helper, mode switch). */
    fun stop() {
        val h = helper ?: return
        runCatching { h.destroy() } // the helper exits; death is reported through onDeath
    }

    private fun onDeath(binder: IBinder) {
        if (helper?.asBinder() != binder) return
        helper = null
        Log.i(TAG, "embedded helper gone")
        main.post { listeners.forEach { it.onHelperDetached() } }
    }
}
