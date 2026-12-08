package app.clipsync.android.embedded

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.util.Log
import app.clipsync.android.adb.AdbException
import java.net.InetAddress
import java.net.NetworkInterface
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Finds this phone's own adbd services over mDNS: `_adb-tls-pairing._tcp` (only while the
 * "Pair device with pairing code" window is open) and `_adb-tls-connect._tcp` (while Wireless
 * debugging is on; the port changes each time it is switched on). Services of other devices on
 * the Wi-Fi are ignored: only an address of one of our own interfaces counts.
 */
class AdbMdns(context: Context) {
    private val nsd = context.getSystemService(NsdManager::class.java)

    /** Blocks up to [timeoutMs]; returns the port or null. Call off the main thread. */
    fun findPort(serviceType: String, timeoutMs: Long): Int? = findPorts(serviceType, timeoutMs).firstOrNull()

    /**
     * Every port announced for us, newest answer first. After Wi-Fi has been off, the first answer
     * can be a port nothing listens on any more (tablet, 2026-12-08), so after it we wait
     * [SETTLE_MS] for more.
     */
    fun findPorts(serviceType: String, timeoutMs: Long): List<Int> {
        val found = CopyOnWriteArrayList<Int>()
        val finished = AtomicBoolean(false)
        val done = CountDownLatch(1)
        val queue = ArrayDeque<NsdServiceInfo>()
        var resolving = false
        lateinit var resolveNext: () -> Unit
        val resolveListener = object : NsdManager.ResolveListener {
            override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) {
                synchronized(queue) { resolving = false }
                resolveNext()
            }

            override fun onServiceResolved(serviceInfo: NsdServiceInfo) {
                @Suppress("DEPRECATION")
                val host = serviceInfo.host
                if (host != null && isOwnAddress(host) && serviceInfo.port > 0) {
                    found.addIfAbsent(serviceInfo.port)
                    done.countDown()
                }
                synchronized(queue) { resolving = false }
                resolveNext()
            }
        }
        // One resolve at a time (older NsdManager refuses parallel resolves), the rest wait.
        resolveNext = {
            val next = synchronized(queue) {
                if (resolving || finished.get()) null else queue.removeFirstOrNull()?.also { resolving = true }
            }
            @Suppress("DEPRECATION")
            if (next != null) runCatching { nsd.resolveService(next, resolveListener) }.onFailure {
                synchronized(queue) { resolving = false }
            }
        }
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) = Unit
            override fun onDiscoveryStopped(serviceType: String) = Unit
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                Log.w(TAG, "mDNS discovery failed: $errorCode")
                done.countDown()
            }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
            override fun onServiceLost(service: NsdServiceInfo) = Unit
            override fun onServiceFound(service: NsdServiceInfo) {
                synchronized(queue) { queue.addLast(service) }
                resolveNext()
            }
        }
        try {
            nsd.discoverServices(serviceType, NsdManager.PROTOCOL_DNS_SD, listener)
            if (done.await(timeoutMs, TimeUnit.MILLISECONDS) && found.isNotEmpty()) Thread.sleep(SETTLE_MS)
        } catch (e: Exception) {
            Log.w(TAG, "mDNS: ${e.javaClass.simpleName}")
        } finally {
            finished.set(true)
            runCatching { nsd.stopServiceDiscovery(listener) }
        }
        return found.reversed()
    }

    companion object {
        private const val TAG = "clipsync"
        private const val SETTLE_MS = 1_500L
        const val PAIRING = "_adb-tls-pairing._tcp"
        const val CONNECT = "_adb-tls-connect._tcp"

        fun isOwnAddress(address: InetAddress): Boolean = runCatching {
            address.isLoopbackAddress || NetworkInterface.getNetworkInterfaces().asSequence().any { nic ->
                nic.inetAddresses.asSequence().any { it == address }
            }
        }.getOrDefault(false)
    }
}

/** [attempt] on each port in turn while nothing is listening there; any other failure ends it. */
fun <T> firstListening(ports: List<Int>, attempt: (Int) -> T): T {
    require(ports.isNotEmpty())
    var last: AdbException? = null
    for (port in ports) {
        try {
            return attempt(port)
        } catch (e: AdbException) {
            if (e.reason != AdbException.Reason.NOT_LISTENING) throw e
            last = e
        }
    }
    throw last!!
}
