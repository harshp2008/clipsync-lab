package app.clipsync.android.helper

import android.content.AttributionSource
import android.net.Uri
import android.os.Binder
import android.os.Build
import android.os.IBinder
import android.os.ParcelFileDescriptor
import app.clipsync.android.clip.StreamOpener
import java.io.FileNotFoundException
import java.io.InputStream
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Method

/**
 * Reads content URIs with the shell's own identity, the way `adb shell content read`
 * does: ActivityManager.getContentProviderExternal, then IContentProvider.openFile with
 * an AttributionSource for uid 2000 / com.android.shell.
 *
 * Why not ContentResolver: in the Shizuku user-service process the resolver is
 * attributed to app.clipsync.android while the uid is 2000, and that process is not an
 * app ActivityManager knows. Opening a URI from there fails with SecurityException
 * (seen on the phone 2026-12-05). The clipboard grants read access on a copied URI to
 * the package that read the clip, which is com.android.shell, so the shell identity is
 * the one that can open it.
 *
 * Hidden APIs, called by reflection; shapes for API 29, 30 and 31+ are handled.
 * Ran on the phone 2026-12-05 (Android 16): content URIs of a non-exported provider read.
 */
class ShellContent(private val attribution: AttributionSource?) : StreamOpener {
    private val activityManager: Any by lazy {
        Class.forName("android.app.ActivityManager").getMethod("getService").invoke(null)
            ?: throw IllegalStateException("no ActivityManager")
    }

    // Methods come from the public interfaces, not from the binder proxy classes
    // (IActivityManager.Stub.Proxy, ContentProviderProxy), which are not public:
    // invoking a method looked up on a non-public class throws IllegalAccessException.
    private val amMethods: Array<Method> by lazy { Class.forName("android.app.IActivityManager").methods }
    private val providerMethods: Array<Method> by lazy { Class.forName("android.content.IContentProvider").methods }

    override fun type(uri: Uri): String? = withProvider(uri) { provider ->
        val method = providerMethods.firstOrNull { it.name == "getType" && it.parameterTypes.lastOrNull() == Uri::class.java }
            ?: throw NoSuchMethodException("IContentProvider.getType")
        val args: Array<Any?> = if (method.parameterTypes.size == 2) arrayOf(attribution, uri) else arrayOf(uri)
        call(method, provider, args) as String?
    }

    override fun open(uri: Uri): InputStream {
        val fd = withProvider(uri) { provider -> openFile(provider, uri) }
            ?: throw FileNotFoundException("provider returned no file")
        return ParcelFileDescriptor.AutoCloseInputStream(fd)
    }

    private fun openFile(provider: Any, uri: Uri): ParcelFileDescriptor? {
        for (method in providerMethods) {
            if (method.name != "openFile") continue
            val p = method.parameterTypes
            val args: Array<Any?> = when {
                // API 31+: (AttributionSource, Uri, String mode, ICancellationSignal)
                p.size == 4 && p[1] == Uri::class.java && p[0] != String::class.java -> arrayOf(attribution, uri, "r", null)
                // API 30: (String callingPkg, String featureId, Uri, String mode, ICancellationSignal)
                p.size == 5 && p[2] == Uri::class.java -> arrayOf(SHELL_PACKAGE, null, uri, "r", null)
                // API 29: (String callingPkg, Uri, String mode, ICancellationSignal, IBinder)
                p.size == 5 && p[1] == Uri::class.java -> arrayOf(SHELL_PACKAGE, uri, "r", null, null)
                else -> continue
            }
            return call(method, provider, args) as ParcelFileDescriptor?
        }
        throw NoSuchMethodException("IContentProvider.openFile")
    }

    private fun <T> withProvider(uri: Uri, block: (Any) -> T): T {
        val (authority, userId) = splitAuthority(uri)
        val token: IBinder = Binder()
        val am = activityManager
        val get = amMethods.firstOrNull { it.name == "getContentProviderExternal" && it.parameterTypes.size == 4 }
            ?: throw NoSuchMethodException("IActivityManager.getContentProviderExternal")
        val holder = call(get, am, arrayOf(authority, userId, token, TAG))
            ?: throw FileNotFoundException("no provider for ${uri.scheme}://$authority")
        val provider = holder.javaClass.getField("provider").get(holder)
            ?: throw FileNotFoundException("provider ${uri.scheme}://$authority has no binder")
        try {
            return block(provider)
        } finally {
            runCatching {
                val remove = amMethods.firstOrNull {
                    it.name == "removeContentProviderExternalAsUser" && it.parameterTypes.size == 3
                }
                if (remove != null) {
                    remove.invoke(am, authority, token, userId)
                } else {
                    amMethods.first { it.name == "removeContentProviderExternal" && it.parameterTypes.size == 2 }
                        .invoke(am, authority, token)
                }
            }
        }
    }

    private fun splitAuthority(uri: Uri): Pair<String, Int> {
        val raw = uri.encodedAuthority ?: throw FileNotFoundException("URI has no authority")
        val at = raw.indexOf('@')
        val myUser = android.os.Process.myUid() / 100_000
        if (at < 0) return raw to myUser
        return raw.substring(at + 1) to (raw.substring(0, at).toIntOrNull() ?: myUser)
    }

    /** Reflection hides the real exception; hand it back as it was thrown. */
    private fun call(method: Method, target: Any, args: Array<Any?>): Any? = try {
        method.isAccessible = true
        method.invoke(target, *args)
    } catch (e: InvocationTargetException) {
        throw e.targetException ?: e
    }

    companion object {
        private const val TAG = "clipsync-helper"
        const val SHELL_PACKAGE = "com.android.shell"
        const val SHELL_UID = 2000

        fun shellAttribution(): AttributionSource? =
            if (Build.VERSION.SDK_INT >= 31) {
                AttributionSource.Builder(SHELL_UID).setPackageName(SHELL_PACKAGE).build()
            } else {
                null
            }
    }
}
