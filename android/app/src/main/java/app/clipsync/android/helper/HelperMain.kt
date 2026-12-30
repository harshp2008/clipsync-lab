package app.clipsync.android.helper

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.os.Binder
import android.os.Bundle
import android.os.IBinder
import android.os.Looper
import android.system.Os
import android.util.Log
import androidx.annotation.Keep
import app.clipsync.android.BuildConfig
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.security.MessageDigest
import kotlin.system.exitProcess

/**
 * Entry point of the embedded helper. The app starts it through its own adb session:
 *
 *   CLASSPATH=<our base.apk> setsid app_process /system/bin --nice-name=clipsync-helper \
 *       app.clipsync.android.helper.HelperMain
 *
 * so it runs as the shell user (uid 2000). It creates the existing [ClipHelperService] and hands
 * its binder to the app through [app.clipsync.android.HelperProvider]. One client only: our
 * package, checked by uid on every call, and by APK path and signing certificate against what
 * was recorded at start. No network, no keys, no clip content in the log.
 *
 * Context creation follows the idea of Shizuku-API's UserService (MIT): system context from
 * ActivityThread.systemMain(), then a package context for our app. Written again here.
 */
@Keep
object HelperMain {
    private const val TAG = "clipsync-helper"
    private const val SCAN_MS = 2_000L

    /** Entry point of the helper process (run by app_process as the shell user). */
    @JvmStatic
    fun main(args: Array<String>) {
        Log.i(TAG, "starting, version ${ClipHelperService.VERSION}, uid ${android.os.Process.myUid()}")
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper()
        val pkg = BuildConfig.APPLICATION_ID
        val context = try {
            packageContext(pkg)
        } catch (e: Throwable) {
            Log.e(TAG, "no package context: ${e.javaClass.simpleName}")
            exitProcess(2)
        }
        val started = PackageIdentity.read(context.packageManager, pkg)
        val classPath = System.getProperty("java.class.path").orEmpty()
        if (started == null || started.sourceDir != classPath) {
            Log.e(TAG, "our APK is not the installed clipsync package; exiting")
            exitProcess(3)
        }
        val service = ClipHelperService(context) { uid ->
            uid == started.uid && PackageIdentity.read(context.packageManager, pkg) == started
        }
        Watcher(service, started, context).start()
        Looper.loop()
    }

    @SuppressLint("PrivateApi")
    private fun packageContext(pkg: String): Context {
        val thread = Class.forName("android.app.ActivityThread").getMethod("systemMain").invoke(null)
        val system = thread.javaClass.getMethod("getSystemContext").invoke(thread) as Context
        return system.createPackageContext(pkg, Context.CONTEXT_INCLUDE_CODE or Context.CONTEXT_IGNORE_SECURITY)
    }

    /**
     * Hands the binder over at start; afterwards, whenever the app's sink is gone, waits for a
     * process of our uid to exist (it never starts a stopped app) and hands it over again. Exits
     * when our APK is replaced or removed.
     */
    private class Watcher(
        private val service: ClipHelperService,
        private val started: PackageIdentity,
        private val context: Context,
    ) : Thread("clipsync-helper-watch") {
        init {
            isDaemon = true
        }

        override fun run() {
            var lastSend = 0L
            var first = true
            while (true) {
                if (!File(started.sourceDir).exists() || PackageIdentity.read(context.packageManager, started.pkg) != started) {
                    Log.i(TAG, "clipsync was updated or removed; exiting")
                    exitProcess(0)
                }
                val now = System.currentTimeMillis()
                if (!service.hasLiveSink() && now - lastSend > 5_000 && (first || appRunning(started.uid))) {
                    lastSend = now
                    first = false
                    val ok = ProviderCall.sendBinder(started.pkg, service)
                    Log.i(TAG, if (ok) "binder handed to the app" else "could not hand the binder to the app")
                }
                sleep(SCAN_MS)
            }
        }

        /** Shell is in group readproc, so it can see every process's owner in /proc. */
        private fun appRunning(uid: Int): Boolean = File("/proc").list()?.any { name ->
            name.isNotEmpty() && name.all { it.isDigit() } && runCatching { Os.stat("/proc/$name").st_uid == uid }.getOrDefault(false)
        } ?: false
    }
}

/** Who our package is: uid, APK path and signing-certificate digest. */
data class PackageIdentity(val pkg: String, val uid: Int, val sourceDir: String, val signer: String) {
    companion object {
        fun read(pm: PackageManager, pkg: String): PackageIdentity? = try {
            val info = pm.getPackageInfo(pkg, PackageManager.GET_SIGNING_CERTIFICATES)
            val signers = info.signingInfo?.apkContentsSigners.orEmpty()
            val digest = MessageDigest.getInstance("SHA-256")
            signers.forEach { digest.update(it.toByteArray()) }
            val app = info.applicationInfo!!
            PackageIdentity(pkg, app.uid, app.sourceDir, digest.digest().joinToString("") { "%02x".format(it) })
        } catch (e: Exception) {
            null
        }
    }
}

/** Calls our provider from the shell process with the binder (IContentProvider.call by API level). */
object ProviderCall {
    private const val TAG = "clipsync-helper"
    const val METHOD = "helper"
    const val EXTRA_BINDER = "binder"

    /** The content provider authority the helper hands its binder to. */
    fun authority(pkg: String) = "$pkg.helper"

    /** Hand the helper's binder to the app through its content provider; true on success. */
    fun sendBinder(pkg: String, binder: IBinder): Boolean {
        val authority = authority(pkg)
        val token = Binder()
        val am = Class.forName("android.app.ActivityManager").getMethod("getService").invoke(null)
        val amMethods = Class.forName("android.app.IActivityManager").methods
        return try {
            val get = amMethods.first { it.name == "getContentProviderExternal" && it.parameterTypes.size == 4 }
            val holder = invoke(get, am, arrayOf(authority, 0, token, TAG)) ?: return false
            val provider = holder.javaClass.getField("provider").get(holder) ?: return false
            val extras = Bundle().apply { putBinder(EXTRA_BINDER, binder) }
            val reply = call(provider, authority, extras)
            reply?.getBoolean("ok") == true
        } catch (e: Throwable) {
            Log.w(TAG, "provider call failed: ${e.javaClass.simpleName}")
            false
        } finally {
            runCatching {
                val remove = amMethods.firstOrNull { it.name == "removeContentProviderExternalAsUser" && it.parameterTypes.size == 3 }
                if (remove != null) remove.invoke(am, authority, token, 0)
                else amMethods.first { it.name == "removeContentProviderExternal" && it.parameterTypes.size == 2 }.invoke(am, authority, token)
            }
        }
    }

    private fun call(provider: Any, authority: String, extras: Bundle): Bundle? {
        for (m in Class.forName("android.content.IContentProvider").methods) {
            if (m.name != "call") continue
            val p = m.parameterTypes
            val args: Array<Any?> = when {
                // API 31+: (AttributionSource, authority, method, arg, extras)
                p.size == 5 && p[0] != String::class.java -> arrayOf(ShellContent.shellAttribution(), authority, METHOD, null, extras)
                // API 30: (callingPkg, featureId, authority, method, arg, extras)
                p.size == 6 -> arrayOf(ShellContent.SHELL_PACKAGE, null, authority, METHOD, null, extras)
                // API 29: (callingPkg, authority, method, arg, extras)
                p.size == 5 -> arrayOf(ShellContent.SHELL_PACKAGE, authority, METHOD, null, extras)
                else -> continue
            }
            return invoke(m, provider, args) as Bundle?
        }
        throw NoSuchMethodException("IContentProvider.call")
    }

    private fun invoke(m: java.lang.reflect.Method, target: Any, args: Array<Any?>): Any? = try {
        m.isAccessible = true
        m.invoke(target, *args)
    } catch (e: InvocationTargetException) {
        throw e.targetException ?: e
    }
}
