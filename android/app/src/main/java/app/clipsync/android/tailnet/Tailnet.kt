package app.clipsync.android.tailnet

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Build
import android.util.Log
import app.clipsync.android.BuildConfig
import app.clipsync.android.ConfigStore
import app.clipsync.android.R
import app.clipsync.tsnet.tsbridge.Host
import app.clipsync.tsnet.tsbridge.Node
import app.clipsync.tsnet.tsbridge.Tsbridge
import com.google.gson.Gson
import java.io.File
import java.net.NetworkInterface
import java.util.Collections
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** The Android side of the built-in Tailscale: one controller per process. */
object Tailnet {
    private const val CHANNEL = "tailnet"
    private const val NOTIFICATION = 7
    private var instance: TailnetController? = null

    /** The app's one controller, made on first use. */
    @Synchronized
    fun get(context: Context): TailnetController = instance ?: create(context.applicationContext).also { instance = it }

    private fun create(app: Context): TailnetController {
        // No backup: these are the node's private keys.
        val dir = File(app.noBackupFilesDir, "tailscale")
        val executor = Executors.newSingleThreadScheduledExecutor()
        val scheduler = object : TailnetScheduler {
            override fun execute(task: () -> Unit) {
                executor.execute { guard(task) }
            }

            override fun later(delayMs: Long, task: () -> Unit) {
                executor.schedule({ guard(task) }, delayMs, TimeUnit.MILLISECONDS)
            }

            private fun guard(task: () -> Unit) =
                runCatching(task).onFailure { Log.w("clipsync", "tailnet: ${it.javaClass.simpleName}") }.let {}
        }
        val network = DefaultNetwork(app)
        val engine = GoEngine(dir, nodeHostname(Build.MODEL), network)
        val controller = TailnetController(
            engine, AndroidTailnetPrefs(app), scheduler,
            wipeState = { dir.deleteRecursively() },
            signInNeeded = { needed -> notifySignIn(app, needed) },
            log = { Log.i("clipsync", it) },
        )
        network.watch { controller.networkChanged(it) }
        return controller
    }

    private fun notifySignIn(app: Context, needed: Boolean) {
        val manager = app.getSystemService(NotificationManager::class.java)
        if (!needed) {
            manager.cancel(NOTIFICATION)
            return
        }
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, "Tailscale sign-in", NotificationManager.IMPORTANCE_DEFAULT),
        )
        val open = PendingIntent.getActivity(
            app, 2, Intent(app, TailnetSetupActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE,
        )
        manager.notify(
            NOTIFICATION,
            Notification.Builder(app, CHANNEL)
                .setSmallIcon(R.drawable.ic_clip)
                .setContentTitle("clipsync: sign in to Tailscale again")
                .setContentText("This device's Tailscale key is no longer accepted. Tap to sign in.")
                .setContentIntent(open)
                .setAutoCancel(true)
                .build(),
        )
        Log.i("clipsync", "tailnet: sign-in-again notification shown")
    }
}

/**
 * The physical network the node uses (never a VPN), and a call whenever it changes. Android gives
 * Go no notice of this by itself.
 */
internal class DefaultNetwork(private val app: Context) {
    private data class Link(val name: String, val wifi: Boolean)

    private val links = LinkedHashMap<Network, Link>()
    @Volatile private var name = ""

    /** The same choice as [watch], answered now: the node needs it before it starts. */
    fun current(): String {
        val connectivity = app.getSystemService(ConnectivityManager::class.java)
        @Suppress("DEPRECATION") // the callback answers too late for a starting node
        val found = connectivity.allNetworks.mapNotNull { network ->
            val can = connectivity.getNetworkCapabilities(network) ?: return@mapNotNull null
            if (!can.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) ||
                !can.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
            ) {
                return@mapNotNull null
            }
            val iface = connectivity.getLinkProperties(network)?.interfaceName ?: return@mapNotNull null
            Link(iface, can.hasTransport(NetworkCapabilities.TRANSPORT_WIFI))
        }
        return (found.firstOrNull { it.wifi } ?: found.firstOrNull())?.name.orEmpty()
    }

    /** Call [changed] with the interface name when the internet network changes. */
    fun watch(changed: (String) -> Unit) {
        val connectivity = app.getSystemService(ConnectivityManager::class.java)
        // A plain request means "internet, and not a VPN".
        val request = NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build()
        connectivity.registerNetworkCallback(
            request,
            object : ConnectivityManager.NetworkCallback() {
                override fun onLinkPropertiesChanged(network: Network, properties: LinkProperties) {
                    val wifi = connectivity.getNetworkCapabilities(network)
                        ?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
                    synchronized(links) { links[network] = Link(properties.interfaceName.orEmpty(), wifi) }
                    report(changed, force = true)
                }

                override fun onLost(network: Network) {
                    synchronized(links) { links.remove(network) }
                    report(changed, force = false)
                }
            },
        )
    }

    private fun report(changed: (String) -> Unit, force: Boolean) {
        val best = synchronized(links) { (links.values.firstOrNull { it.wifi } ?: links.values.firstOrNull())?.name.orEmpty() }
        val differs = best != name
        name = best
        if (differs || force) changed(best)
    }
}

/** The gomobile library built by scripts/build_tsbridge.sh. */
private class GoEngine(
    private val dir: File,
    private val hostname: String,
    private val network: DefaultNetwork,
) : TailnetEngine {
    override fun start(authKey: String, controlUrl: String, onChanged: () -> Unit): TailnetHandle {
        var told = ""
        val host = object : Host {
            override fun interfacesJSON(): String = interfaces()
            override fun defaultInterface(): String = network.current().also { told = it }
            override fun changed() = onChanged()
        }
        val node: Node = Tsbridge.start(dir.absolutePath, hostname, authKey, controlUrl, host)
        // Only if it moved while the node was starting; see Host.DefaultInterface.
        network.current().let { if (it != told) node.networkChanged(it) }
        return object : TailnetHandle {
            override fun status(): String = node.status()
            override fun forward(target: String): Int = node.forward(target).toInt()
            override fun login() = node.login()
            override fun logout() = node.logout()
            override fun networkChanged(ifName: String) = node.networkChanged(ifName)
            override fun close() = node.close()
        }
    }

    private data class Interface(
        val name: String, val index: Int, val mtu: Int, val up: Boolean, val loopback: Boolean,
        val pointToPoint: Boolean, val multicast: Boolean, val addrs: List<String>,
    )

    private fun interfaces(): String = Gson().toJson(
        runCatching { Collections.list(NetworkInterface.getNetworkInterfaces()) }.getOrDefault(emptyList()).mapNotNull { nif ->
            runCatching {
                Interface(
                    nif.name, nif.index, nif.mtu, nif.isUp, nif.isLoopback, nif.isPointToPoint, nif.supportsMulticast(),
                    nif.interfaceAddresses.mapNotNull { a ->
                        // "fe80::1%wlan0" -> "fe80::1"
                        a.address?.hostAddress?.substringBefore('%')?.let { "$it/${a.networkPrefixLength}" }
                    },
                )
            }.getOrNull()
        },
    )
}

/** [TailnetPrefs] kept in the app's "tailnet" shared preferences. */
class AndroidTailnetPrefs(context: Context) : TailnetPrefs {
    private val prefs = context.getSharedPreferences("tailnet", Context.MODE_PRIVATE)
    private val secrets = ConfigStore(context)

    private fun flag(name: String) = prefs.getBoolean(name, false)
    private fun set(name: String, value: Boolean) = prefs.edit().putBoolean(name, value).apply()

    override var enabled: Boolean
        get() = flag("enabled")
        set(v) = set("enabled", v)
    override var joined: Boolean
        get() = flag("joined")
        set(v) = set("joined", v)
    override var authKey: String?
        get() = secrets.secret(AUTH_KEY)
        set(v) = secrets.setSecret(AUTH_KEY, v)
    override var signInNotified: Boolean
        get() = flag("sign_in_notified")
        set(v) = set("sign_in_notified", v)
    override var expiryCueDone: Boolean
        get() = flag("cue_done")
        set(v) = set("cue_done", v)
    override var expiryRemindAtMs: Long
        get() = prefs.getLong("cue_remind_at", 0)
        set(v) = prefs.edit().putLong("cue_remind_at", v).apply()
    override val controlUrl: String
        get() = if (BuildConfig.DEBUG) prefs.getString("debug_control_url", "")!! else ""

    /** Debug builds only: point the node at a test control server. */
    fun setDebugControlUrl(url: String) = prefs.edit().putString("debug_control_url", url).apply()

    private companion object {
        const val AUTH_KEY = "ts_auth_key"
    }
}
