package app.clipsync.android.embedded

import android.Manifest
import android.annotation.SuppressLint
import android.app.KeyguardManager
import android.content.Context
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.ssl.SSLSockets
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import app.clipsync.android.BuildConfig
import app.clipsync.android.adb.AdbConnection
import app.clipsync.android.adb.AdbException
import app.clipsync.android.adb.AdbTls
import app.clipsync.android.adb.KeyingMaterial
import app.clipsync.android.helper.ClipHelperService
import app.clipsync.android.helper.IClipHelper
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors

/**
 * Runs the embedded helper's life cycle in the app process: gathers facts, asks [HelperMachine]
 * what to do, switches Wireless debugging on, connects to adbd, launches the helper and restarts
 * it with back-off. Used by SyncService (background) and the wizard (foreground). Does nothing
 * while "Use the old Shizuku app instead" is on.
 */
class HelperManager private constructor(private val app: Context) : HelperLink.Listener {
    private val store = HelperStore(app)
    private val machine = HelperMachine()
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "clipsync-helper-manager") }
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<() -> Unit>()
    private val retry = Runnable { evaluate("retry") }
    private val keepalive = object : Runnable {
        override fun run() {
            worker.execute { refreshKeyIfOld() }
            main.postDelayed(this, KEEPALIVE_CHECK_MS)
        }
    }

    @Volatile var state: HelperState = HelperState.NotSetUp
        private set
    @Volatile var failure: HelperFailure? = null
        private set
    @Volatile var pairingInProgress = false
        private set
    @Volatile private var launchInProgress = false
    @Volatile private var active = false
    @Volatile private var startedAt = 0L
    /** When an attached helper was last seen, or our start / last launch, whichever is later. */
    @Volatile private var lastAttachProgressAt = 0L
    @Volatile private var attachedAt: Long? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    /** Be told when the helper's state changes. */
    fun addListener(l: () -> Unit) { listeners += l }
    /** Stop being told about state changes. */
    fun removeListener(l: () -> Unit) { listeners -= l }

    val enabled: Boolean get() = !store.useShizuku

    /** Start watching (SyncService start, wizard open). Safe to call again. */
    fun start() {
        if (!enabled) {
            // B44: in Shizuku mode this manager is idle; do not keep reporting a stale Running.
            if (state != HelperState.NotSetUp || failure != null) setState(HelperState.NotSetUp, null, "Shizuku mode")
            return
        }
        if (!active) {
            active = true
            startedAt = System.currentTimeMillis()
            lastAttachProgressAt = startedAt
            HelperLink.addListener(this)
            registerNetworkCallback()
            main.postDelayed(keepalive, KEEPALIVE_CHECK_MS)
            // A helper left running reaches us within about 2 s of our process starting; give it
            // the time before deciding to launch another one.
            if (store.paired && !HelperLink.alive) main.postDelayed({ evaluate("start") }, FIRST_LOOK_MS) else evaluate("start")
        } else {
            evaluate("start again")
        }
    }

    /** Stop watching and relaunching the helper. */
    fun stop() {
        active = false
        HelperLink.removeListener(this)
        main.removeCallbacks(retry)
        main.removeCallbacks(keepalive)
        networkCallback?.let { runCatching { app.getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(it) } }
        networkCallback = null
    }

    /** "Restart helper": stop the running one; the death restarts it at once. */
    fun restartHelper() {
        machine.resetBackoff()
        store.addHistory("restart requested")
        if (HelperLink.alive) HelperLink.stop() else evaluate("restart")
    }

    /** "Try again" on a failure card, or something changed for the better. */
    fun retryNow() {
        machine.resetBackoff()
        main.removeCallbacks(retry)
        evaluate("retry now")
    }

    /** Look at the facts again on the worker thread ([reason] goes to the history). */
    fun evaluate(reason: String) {
        if (!enabled) return
        worker.execute { step(reason) }
    }

    // --- pairing hooks (PairingService) ---

    /** Pairing began (PairingService). */
    fun pairingStarted() {
        pairingInProgress = true
        setState(HelperState.Pairing, null, "pairing started")
    }

    /** A code was wrong (or similar); the notification stays up for another try. */
    fun pairingAttemptFailed(f: HelperFailure) {
        store.addError("pairing: ${f.name}")
        setState(HelperState.Pairing, f, "pairing attempt failed")
    }

    /** Pairing ended, well or with [failure] (PairingService). */
    fun pairingFinished(ok: Boolean, failure: HelperFailure?) {
        pairingInProgress = false
        if (ok) {
            store.paired = true
            store.setupDone = true
            store.addHistory("paired")
            machine.resetBackoff()
            machine.connected()
        } else if (failure != null) {
            store.addError("pairing: ${failure.name}")
            setState(HelperState.NeedsPairing, failure, "pairing failed")
        }
        evaluate(if (ok) "paired" else "pairing failed")
    }

    // --- HelperLink.Listener ---

    override fun onHelperAttached(helper: IClipHelper) {
        attachedAt = SystemClock.elapsedRealtime()
        lastAttachProgressAt = System.currentTimeMillis()
        evaluate("helper attached")
        notifyListeners()
    }

    override fun onHelperDetached() {
        if (!enabled) return
        lastAttachProgressAt = System.currentTimeMillis()
        // Read now, before the retry changes anything.
        val death = describeDeath()
        worker.execute {
            if (state == HelperState.Running) {
                store.addError(death)
                apply(machine.helperDied())
            } else {
                step("helper detached")
            }
        }
    }

    private fun describeDeath(): String {
        val usb = app.registerReceiver(null, IntentFilter("android.hardware.usb.action.USB_STATE"))
        val functions = listOf("rndis", "mtp", "ptp", "adb").filter { usb?.getBooleanExtra(it, false) == true }
        return Diagnostics.helperDeath(
            upSeconds = attachedAt?.let { (SystemClock.elapsedRealtime() - it) / 1000 },
            screenOn = app.getSystemService(PowerManager::class.java).isInteractive,
            locked = app.getSystemService(KeyguardManager::class.java).isKeyguardLocked,
            usb = if (usb == null) "?" else functions.joinToString("+").ifEmpty { "none" },
            wirelessDebugging = readWirelessDebugging(),
        )
    }

    // --- the work, on the worker thread ---

    private fun step(reason: String) {
        if (!enabled) return
        // A helper left running by a dead app process hands its binder over within about 2 s of
        // our start. Until then never decide to launch (a second start() call, a retry or the
        // network callback must not race it, or two helpers end up running).
        val settle = startedAt + FIRST_LOOK_MS - System.currentTimeMillis()
        if (settle > 0 && store.paired && !HelperLink.alive && !launchInProgress) {
            main.postDelayed({ evaluate("$reason (after first look)") }, settle + 200)
            return
        }
        apply(machine.evaluate(facts()), reason)
    }

    private fun apply(d: HelperDecision, reason: String = "") {
        setState(d.state, d.failure, reason)
        when (val a = d.action) {
            HelperAction.None -> Unit
            HelperAction.EnableWirelessDebugging -> enableThenLaunch()
            HelperAction.Launch -> launch(waitForPortMs = 8_000)
            is HelperAction.RetryIn -> {
                main.removeCallbacks(retry)
                main.postDelayed(retry, a.ms)
                store.addHistory("retry in ${a.ms / 1000} s")
            }
        }
    }

    private fun enableThenLaunch() {
        try {
            Settings.Global.putInt(app.contentResolver, ADB_WIFI_ENABLED, 1)
            store.addHistory("switched Wireless debugging on")
        } catch (e: SecurityException) {
            apply(HelperDecision(HelperState.NeedsWirelessDebugging, HelperAction.None, HelperFailure.SECURE_SETTINGS_MISSING), "no permission")
            return
        }
        // On a network Android does not trust yet it switches the setting straight back off and
        // shows its own "Allow wireless debugging on this network?" dialog.
        Thread.sleep(1_500)
        if (readWirelessDebugging() == false) {
            apply(machine.launchFailed(LaunchError.WIRELESS_DEBUGGING_SWITCHED_OFF), "switched back off")
            return
        }
        launch(waitForPortMs = 12_000)
    }

    private fun launch(waitForPortMs: Long) {
        launchInProgress = true
        setState(HelperState.Starting, null, "launching")
        try {
            val ports = AdbMdns(app).findPorts(AdbMdns.CONNECT, waitForPortMs)
            Log.i(TAG, "adb connect ports announced: $ports")
            if (ports.isEmpty()) {
                launchInProgress = false
                apply(machine.launchFailed(LaunchError.PORT_NOT_FOUND), "no connect port")
                return
            }
            val key = store.adbKey()
            // Only an old helper that has not attached for longer than the attach timeout is killed;
            // never one that is still starting or attached, and never the one the last attempt launched.
            val killOld = !HelperLink.alive && System.currentTimeMillis() - lastAttachProgressAt > ATTACH_WAIT_MS
            val report = firstListening(ports) { AdbConnection.connect("127.0.0.1", it, key, AdbTls.context(key)) }.use { adb ->
                machine.connected()
                store.lastAdbConnect = System.currentTimeMillis()
                lastAttachProgressAt = System.currentTimeMillis()
                // Keeps the connection open until the shell ends: adbd kills the shell (and the
                // launch) when we hang up early (B45).
                HelperLauncher.launch(adb, HelperLauncher.command(app.packageName, app.applicationInfo.sourceDir, killOld))
            }
            store.lastGrantOk = report.granted
            store.authTimeoutMs = report.authTimeoutMs ?: AUTH_DEFAULT
            store.addHistory("adb ok: launched=${report.launched} grant=${report.granted} timeout_off=${report.authTimeoutDisabled}")
            // Wait for the helper to hand its binder over.
            val deadline = System.currentTimeMillis() + ATTACH_WAIT_MS
            while (!HelperLink.alive && System.currentTimeMillis() < deadline) Thread.sleep(200)
            lastAttachProgressAt = System.currentTimeMillis()
            launchInProgress = false
            if (HelperLink.alive) {
                store.setupDone = true
                apply(machine.evaluate(facts()), "helper up")
            } else {
                store.addError("helper did not attach")
                apply(machine.launchFailed(LaunchError.HELPER_DID_NOT_ATTACH), "no binder")
            }
        } catch (e: HelperLauncher.LaunchFailed) {
            launchInProgress = false
            store.addError("launch: ${e.message}; output: ${e.output.replace("\n", " | ")}")
            apply(machine.launchFailed(LaunchError.LAUNCH_NOT_CONFIRMED), "launch not confirmed")
        } catch (e: AdbException) {
            launchInProgress = false
            store.addError("adb: ${e.reason}")
            val error = when (e.reason) {
                AdbException.Reason.NOT_AUTHORIZED -> LaunchError.NOT_AUTHORIZED
                AdbException.Reason.CLOSED_AFTER_TLS -> LaunchError.CLOSED_AFTER_TLS
                AdbException.Reason.NOT_LISTENING -> LaunchError.NOT_LISTENING
                else -> LaunchError.REFUSED
            }
            val decision = machine.launchFailed(error)
            if (decision.state == HelperState.NeedsPairing) store.paired = false
            apply(decision, "adb ${e.reason}")
        } catch (e: Exception) {
            launchInProgress = false
            store.addError("launch: ${e.javaClass.simpleName}")
            apply(machine.launchFailed(LaunchError.REFUSED), "launch error")
        }
    }

    /** Android revokes a paired key unused for 7 days unless the developer option disables it. */
    private fun refreshKeyIfOld() {
        if (!enabled || !store.paired || store.authTimeoutMs == 0L) return
        if (System.currentTimeMillis() - store.lastAdbConnect < KEY_REFRESH_MS) return
        if (readWirelessDebugging() != true) return
        val port = AdbMdns(app).findPort(AdbMdns.CONNECT, 5_000) ?: return
        runCatching {
            val key = store.adbKey()
            AdbConnection.connect("127.0.0.1", port, key, AdbTls.context(key)).use { it.shell(HelperLauncher.KEEPALIVE) }
            store.lastAdbConnect = System.currentTimeMillis()
            store.addHistory("adb key refreshed")
        }
    }

    // --- facts ---

    /** What the state machine needs to know, read from the system now. */
    fun facts(): HelperFacts {
        val cr = app.contentResolver
        return HelperFacts(
            sdk = Build.VERSION.SDK_INT,
            setupDone = store.setupDone,
            developerOptions = Settings.Global.getInt(cr, Settings.Global.DEVELOPMENT_SETTINGS_ENABLED, 0) == 1,
            usbDebugging = Settings.Global.getInt(cr, Settings.Global.ADB_ENABLED, 0) == 1,
            wifi = wifiConnected(),
            wirelessDebugging = readWirelessDebugging(),
            canWriteSecureSettings = canWriteSecureSettings(),
            paired = store.paired,
            helperAlive = HelperLink.alive,
            pairingInProgress = pairingInProgress,
            launchInProgress = launchInProgress,
        )
    }

    /** Whether Wireless debugging is on; null if the setting cannot be read. */
    fun readWirelessDebugging(): Boolean? = try {
        Settings.Global.getInt(app.contentResolver, ADB_WIFI_ENABLED, 0) == 1
    } catch (e: SecurityException) {
        null
    }

    /** True if the app holds WRITE_SECURE_SETTINGS (granted by the helper's `pm grant`). */
    fun canWriteSecureSettings() = app.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) == PackageManager.PERMISSION_GRANTED

    /** True if the app may post notifications. */
    fun notificationsAllowed() = Build.VERSION.SDK_INT < 33 ||
        app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    /** True if the app is exempt from battery optimisation. */
    fun batteryUnrestricted() = app.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(app.packageName)

    /** True if any network is Wi-Fi. */
    @Suppress("DEPRECATION")
    fun wifiConnected(): Boolean {
        val cm = app.getSystemService(ConnectivityManager::class.java)
        return cm.allNetworks.any { n -> cm.getNetworkCapabilities(n)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true }
    }

    /** Warnings that do not stop the helper but should be fixed (shown under the state). */
    fun warnings(): List<HelperFailure> = buildList {
        if (!notificationsAllowed()) add(HelperFailure.NOTIFICATIONS_DENIED)
        if (!batteryUnrestricted()) add(HelperFailure.BATTERY_OPTIMIZED)
        if (store.paired && store.lastGrantOk == false && !canWriteSecureSettings()) add(HelperFailure.SECURE_SETTINGS_MISSING)
        if (store.authTimeoutMs > 0 || store.authTimeoutMs == AUTH_DEFAULT) add(HelperFailure.AUTH_TIMEOUT_ON)
    }

    /** The diagnostics report for the helper (no secrets). */
    fun diagnostics(): String {
        val f = facts()
        val authText = when (val t = store.authTimeoutMs) {
            -1L -> "not read yet"
            AUTH_DEFAULT -> "Android default (7 days): option off"
            0L -> "disabled (option on)"
            else -> "${t / 3_600_000} hours: option off"
        }
        return Diagnostics.report(
            listOf(
                "app" to listOf(
                    "version" to "${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})${if (BuildConfig.DEBUG) " debug" else ""}",
                    "helper version" to ClipHelperService.VERSION.toString(),
                    "helper mode" to if (store.useShizuku) "old Shizuku app" else "built-in helper",
                ),
                "phone" to listOf(
                    "model" to "${Build.MANUFACTURER} ${Build.MODEL}",
                    "android" to "${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})",
                    "build" to Build.DISPLAY,
                ),
                "helper" to listOf(
                    "state" to if (enabled) state.name else "not used (old Shizuku app mode)",
                    "failure" to (failure?.name ?: "none"),
                    "warnings" to warnings().joinToString { it.name }.ifEmpty { "none" },
                    "restarts in a row" to machine.attempts.toString(),
                ),
                "checks" to listOf(
                    "developer options" to f.developerOptions.toString(),
                    "usb debugging" to f.usbDebugging.toString(),
                    "wi-fi" to f.wifi.toString(),
                    "wireless debugging" to (f.wirelessDebugging?.toString() ?: "cannot read"),
                    "paired" to f.paired.toString(),
                    "secure settings permission" to f.canWriteSecureSettings.toString(),
                    "notifications" to notificationsAllowed().toString(),
                    "battery unrestricted" to batteryUnrestricted().toString(),
                    "adb authorisation timeout" to authText,
                    "last adb connection" to if (store.lastAdbConnect == 0L) "never" else java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.ROOT).format(java.util.Date(store.lastAdbConnect)),
                ),
            ),
            store.history(),
            store.errors(),
        )
    }

    private fun setState(s: HelperState, f: HelperFailure?, reason: String) {
        val changed = s != state || f != failure
        state = s
        failure = f
        if (changed) {
            store.addHistory("$s${f?.let { " ($it)" } ?: ""}${if (reason.isNotEmpty()) " <- $reason" else ""}")
            Log.i(TAG, "helper state $s${f?.let { " ($it)" } ?: ""}")
        }
        notifyListeners()
    }

    private fun notifyListeners() = main.post { listeners.forEach { it() } }

    private fun registerNetworkCallback() {
        val cm = app.getSystemService(ConnectivityManager::class.java)
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                // Wi-Fi arrived (also after a boot without it): try at once with short delays.
                // Registration also reports the current Wi-Fi at once: skip that one, start() looks.
                if (System.currentTimeMillis() - startedAt < FIRST_LOOK_MS) return
                machine.resetBackoff()
                main.removeCallbacks(retry)
                evaluate("wi-fi available")
            }

            override fun onLost(network: Network) = evaluate("wi-fi lost")
        }
        runCatching {
            cm.registerNetworkCallback(NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build(), cb)
            networkCallback = cb
        }
    }

    companion object {
        private const val TAG = "clipsync"
        const val ADB_WIFI_ENABLED = "adb_wifi_enabled"
        private const val FIRST_LOOK_MS = 3_000L
        private const val ATTACH_WAIT_MS = 10_000L
        private const val KEEPALIVE_CHECK_MS = 6L * 3600 * 1000
        private const val KEY_REFRESH_MS = 3L * 24 * 3600 * 1000
        private const val AUTH_DEFAULT = -2L

        /** Android: the public SSLSockets API exports TLS keying material (API 29+). */
        val keyingMaterial = KeyingMaterial { socket, label, length -> SSLSockets.exportKeyingMaterial(socket, label, null, length) ?: throw javax.net.ssl.SSLException("no keying material") }

        @SuppressLint("StaticFieldLeak") // application context only
        @Volatile private var instance: HelperManager? = null

        fun get(context: Context): HelperManager =
            instance ?: synchronized(this) { instance ?: HelperManager(context.applicationContext).also { instance = it } }
    }
}
