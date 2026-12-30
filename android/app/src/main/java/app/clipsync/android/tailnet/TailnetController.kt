package app.clipsync.android.tailnet

import java.util.concurrent.CopyOnWriteArrayList

/** One running embedded node. The real one is the Go bridge ([GoEngine]). */
interface TailnetHandle {
    /** The node's status as JSON (see [NodeStatus.parse]). */
    fun status(): String
    /** Forward a local port to [target] (`host:port`) through the tailnet; returns the port. */
    fun forward(target: String): Int
    /** Start an interactive sign-in. */
    fun login()
    /** Sign this node out of the tailnet. */
    fun logout()
    /** The device's network changed to [ifName]. */
    fun networkChanged(ifName: String)
    /** Stop the node. */
    fun close()
}

/** Starts the built-in Tailscale node (the real one wraps tsbridge; tests use a fake). */
fun interface TailnetEngine {
    /** [authKey] is used only if the node is not signed in. [onChanged] may come from any thread. */
    fun start(authKey: String, controlUrl: String, onChanged: () -> Unit): TailnetHandle
}

/** The built-in Tailscale settings the controller reads and writes. */
interface TailnetPrefs {
    var enabled: Boolean
    var joined: Boolean
    /** Kept wrapped by the Android Keystore; set to null to delete it. */
    var authKey: String?
    var signInNotified: Boolean
    var expiryCueDone: Boolean
    var expiryRemindAtMs: Long
    /** Empty for Tailscale itself. Only debug builds can set another. */
    val controlUrl: String
}

/** Runs tasks one at a time, in order; the node's calls block, so never on the main thread. */
interface TailnetScheduler {
    /** Run [task] after the tasks before it. */
    fun execute(task: () -> Unit)
    /** Run [task] after [delayMs], in order with the others. */
    fun later(delayMs: Long, task: () -> Unit)
}

/**
 * Owns the one node of the process: starts and stops it, forwards the hub addresses to loopback,
 * and turns its state into what the app shows. Logs states only: no key, no sign-in URL.
 */
class TailnetController(
    private val engine: TailnetEngine,
    private val prefs: TailnetPrefs,
    private val scheduler: TailnetScheduler,
    private val wipeState: () -> Unit,
    /** True: tell the user to sign in again (called once per episode). False: that is over. */
    private val signInNeeded: (Boolean) -> Unit,
    private val log: (String) -> Unit = {},
) {
    private var handle: TailnetHandle? = null
    private var targets: List<String> = emptyList()
    @Volatile private var ports: Map<String, Int> = emptyMap()
    private var generation = 0
    private var checkingSignIn = false
    private var lastState = ""

    @Volatile var status: NodeStatus? = null
        private set

    @Volatile var startFailed = false
        private set

    private val listeners = CopyOnWriteArrayList<() -> Unit>()

    /** Be told when the phase or the routes change. */
    fun addListener(l: () -> Unit) {
        listeners.add(l)
    }

    /** Stop being told about changes. */
    fun removeListener(l: () -> Unit) {
        listeners.remove(l)
    }

    val phase: TailnetPhase get() = phaseOf(prefs.enabled, status, prefs.joined, startFailed)

    /** The "host:port" addresses behind the configured hubs. */
    val hubTargets: List<String> get() = targets

    /** What the hub client should try now; the loopback ports only while the node can carry them. */
    fun route(urls: List<String>): List<String> =
        routedUrls(urls, if (phase == TailnetPhase.CONNECTED) ports else emptyMap())

    /** Start the node (if the built-in Tailscale is on) and forward the hubs in [urls]. */
    fun start(urls: List<String>) {
        val wanted = urls.mapNotNull(::forwardTarget).distinct()
        scheduler.execute {
            targets = wanted
            if (prefs.enabled) run()
        }
    }

    /** Stop the node (the settings stay). */
    fun stop() = scheduler.execute { close() }

    /** The user chose the browser: make sure there is a node, and a sign-in page if it needs one. */
    fun signInWithBrowser() = scheduler.execute {
        prefs.authKey = null
        val had = handle != null
        run()
        val node = handle ?: return@execute
        val now = status
        // A new node asks for its page by itself; one that is already up has to be asked.
        if (had && now != null && now.state != "Running" && now.authUrl.isEmpty()) {
            runCatching { node.login() }.onFailure { log("tailnet: sign-in request failed") }
            refresh()
        }
    }

    /** A new identity from [key]: sign the old one out, forget it, and join with the key. */
    fun signInWithKey(key: String) = scheduler.execute {
        handle?.let { node -> runCatching { node.logout() } }
        close()
        forget()
        prefs.authKey = key
        run()
    }

    /** Remove this device from the tailnet and forget its keys. */
    fun signOut() = scheduler.execute {
        handle?.let { node -> runCatching { node.logout() }.onFailure { log("tailnet: sign-out failed") } }
        close()
        forget()
        publish()
    }

    /** Tell the node the device's network changed. */
    fun networkChanged(ifName: String) = scheduler.execute { handle?.networkChanged(ifName) }

    private fun forget() {
        wipeState()
        prefs.joined = false
        prefs.authKey = null
        prefs.expiryCueDone = false
        prefs.expiryRemindAtMs = 0
        clearSignInNeeded()
    }

    private fun run() {
        var node = handle
        if (node == null) {
            val mine = ++generation
            startFailed = false
            node = try {
                engine.start(prefs.authKey.orEmpty(), prefs.controlUrl) {
                    scheduler.execute { if (mine == generation) refresh() }
                }
            } catch (e: Exception) {
                log("tailnet: start failed: ${redact(e.message.orEmpty())}")
                startFailed = true
                publish()
                return
            }
            handle = node
            log("tailnet: node started")
        }
        val missing = targets.filter { it !in ports }
        for (target in missing) {
            runCatching { node.forward(target) }
                .onSuccess {
                    ports = ports + (target to it)
                    log("tailnet: $target is on loopback port $it")
                }
                .onFailure { log("tailnet: cannot forward $target") }
        }
        refresh()
    }

    private fun close() {
        generation++
        ports = emptyMap()
        status = null
        startFailed = false
        checkingSignIn = false
        lastState = ""
        handle?.let { runCatching { it.close() } }
        handle = null
        publish()
    }

    private fun refresh() {
        val node = handle ?: return
        val now = NodeStatus.parse(node.status())
        status = now
        if (now.state != lastState) {
            lastState = now.state
            log("tailnet: state ${now.state}")
        }
        when (now.state) {
            "Running" -> {
                prefs.joined = true
                if (prefs.authKey != null) {
                    prefs.authKey = null // used up: the node has its own key now
                    log("tailnet: joined; the auth key is deleted")
                }
                clearSignInNeeded()
            }
            "NeedsLogin" -> if (prefs.joined && !prefs.signInNotified) checkSignInLater()
        }
        // A key the server refused is not worth keeping, or trying again at the next start.
        if (now.state != "Running" && now.error.isNotEmpty() && prefs.authKey != null) {
            prefs.authKey = null
            log("tailnet: the key was refused and is deleted")
        }
        publish()
    }

    // A node can pass through NeedsLogin for a moment while it starts, so look twice.
    private fun checkSignInLater() {
        if (checkingSignIn) return
        checkingSignIn = true
        val mine = generation
        scheduler.later(SIGN_IN_CHECK_MS) {
            if (mine != generation) return@later
            checkingSignIn = false
            val node = handle ?: return@later
            if (NodeStatus.parse(node.status()).state != "NeedsLogin" || prefs.signInNotified) return@later
            prefs.signInNotified = true
            // The next sign-in gets a new key, so the expiry advice is due again.
            prefs.expiryCueDone = false
            prefs.expiryRemindAtMs = 0
            signInNeeded(true)
            publish()
        }
    }

    private fun clearSignInNeeded() {
        if (!prefs.signInNotified) return
        prefs.signInNotified = false
        signInNeeded(false)
    }

    private fun publish() = listeners.forEach { it() }

    companion object {
        const val SIGN_IN_CHECK_MS = 15_000L
    }
}
