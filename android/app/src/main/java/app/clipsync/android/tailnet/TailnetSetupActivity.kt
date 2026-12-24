package app.clipsync.android.tailnet

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import app.clipsync.android.ConfigStore
import app.clipsync.android.SyncService
import app.clipsync.android.embedded.ui.ClipsyncTheme
import kotlinx.coroutines.delay

private enum class Screen { CHOOSE, BROWSER, KEY, KEY_WAIT }

/**
 * Sign the built-in Tailscale in: two ways (browser or auth key), then the one-time advice about
 * key expiry. Also where "Sign in again" leads.
 */
class TailnetSetupActivity : ComponentActivity() {
    private val main = Handler(Looper.getMainLooper())
    private val tick = mutableIntStateOf(0)
    private val resumes = mutableIntStateOf(0)
    private var inBrowser = false
    private lateinit var node: TailnetController
    private val changed: () -> Unit = {
        main.post {
            tick.intValue++
            leaveSignInPage()
        }
    }

    /** Signed in while the sign-in page covers us: come back and close it. */
    private fun leaveSignInPage() {
        if (!inBrowser || node.phase != TailnetPhase.CONNECTED) return
        inBrowser = false
        startActivity(
            Intent(this, TailnetSetupActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        )
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.decorView.importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        node = Tailnet.get(this)
        node.addListener(changed)
        inBrowser = savedInstanceState?.getBoolean(IN_BROWSER) ?: false
        setContent { ClipsyncTheme { Content() } }
    }

    override fun onResume() {
        super.onResume()
        // A signed-in node that is not running (sync stopped, process restarted) comes back here.
        if (AndroidTailnetPrefs(this).enabled && ConfigStore(this).load() != null) startSync()
        resumes.intValue++
        tick.intValue++
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(IN_BROWSER, inBrowser)
    }

    override fun onDestroy() {
        node.removeListener(changed)
        super.onDestroy()
    }

    private fun startSync() {
        ConfigStore(this).serviceEnabled = true
        SyncService.start(this)
    }

    /** Back to the Tailscale app: the running service drops the built-in node. */
    private fun turnOff(prefs: AndroidTailnetPrefs) {
        prefs.enabled = false
        if (ConfigStore(this).serviceEnabled) SyncService.start(this)
        finish()
    }

    // Not Android's "active network": a connected VPN (the Tailscale app) counts as that with no Wi-Fi.
    private fun online() = DefaultNetwork(applicationContext).current().isNotEmpty()

    private fun openPage(url: String): Boolean = try {
        CustomTabsIntent.Builder().setShareState(CustomTabsIntent.SHARE_STATE_OFF).build().launchUrl(this, Uri.parse(url))
        true
    } catch (e: ActivityNotFoundException) {
        false
    }

    /** Sign-in pages are https; only a debug test control server may use anything else. */
    private fun allowedPage(url: String) =
        url.startsWith("https://") || (AndroidTailnetPrefs(this).controlUrl.isNotEmpty() && url.startsWith("http://"))

    @Composable
    private fun Content() {
        val prefs = remember { AndroidTailnetPrefs(this) }
        var screen by rememberSaveable { mutableStateOf(Screen.CHOOSE) }
        var opened by rememberSaveable { mutableStateOf(false) }
        var problem by rememberSaveable { mutableStateOf<TailnetProblem?>(null) }
        var serverSaid by rememberSaveable { mutableStateOf("") }
        var key by remember { mutableStateOf("") } // never saved with the screen's state
        var cueTick by remember { mutableIntStateOf(0) }

        @Suppress("UNUSED_VARIABLE") val t = tick.intValue + cueTick // read, so changes redraw
        val status = node.status
        val phase = node.phase
        val configured = remember(tick.intValue) { ConfigStore(this).load() != null }
        // Read here and passed down: Compose skips a part whose inputs did not change.
        val cueDone = prefs.expiryCueDone

        // The key field must not appear in screenshots or the recent-apps picture.
        LaunchedEffect(screen) {
            if (screen == Screen.KEY) window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            else window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }

        fun back() {
            screen = Screen.CHOOSE
            opened = false
            inBrowser = false
            key = ""
        }

        fun begin(next: Screen): Boolean {
            problem = null
            serverSaid = ""
            if (!online()) {
                problem = TailnetProblem.NO_NETWORK
                return false
            }
            prefs.enabled = true
            startSync()
            screen = next
            opened = false
            return true
        }

        // Browser: open the page as soon as the node reports one.
        val authUrl = status?.authUrl.orEmpty()
        LaunchedEffect(screen, authUrl) {
            if (screen != Screen.BROWSER || opened || authUrl.isEmpty() || !allowedPage(authUrl)) return@LaunchedEffect
            opened = true
            inBrowser = openPage(authUrl)
            if (!inBrowser) {
                back()
                problem = TailnetProblem.NO_BROWSER
            }
        }
        // Back from the page (closed by hand) and still not signed in: say so.
        LaunchedEffect(resumes.intValue) {
            if (screen != Screen.BROWSER || !opened) return@LaunchedEffect
            delay(CANCEL_GRACE_MS)
            if (node.phase != TailnetPhase.CONNECTED && node.phase != TailnetPhase.NEEDS_APPROVAL) {
                back()
                problem = TailnetProblem.SIGN_IN_CANCELLED
            }
        }
        // Nothing back from Tailscale at all.
        LaunchedEffect(screen, opened) {
            if ((screen != Screen.BROWSER || opened) && screen != Screen.KEY_WAIT) return@LaunchedEffect
            delay(NO_ANSWER_MS)
            if (node.phase != TailnetPhase.CONNECTED && node.phase != TailnetPhase.NEEDS_APPROVAL) {
                back()
                problem = TailnetProblem.NO_NETWORK
            }
        }
        val refusal = status?.error.orEmpty()
        LaunchedEffect(screen, refusal) {
            if (screen == Screen.KEY_WAIT && refusal.isNotEmpty() && phase != TailnetPhase.CONNECTED) {
                back()
                screen = Screen.KEY
                serverSaid = redact(refusal)
                problem = TailnetProblem.BAD_KEY
            }
        }
        LaunchedEffect(phase) {
            if (phase == TailnetPhase.CONNECTED) {
                // A redraw can see the new state before the listener does; back() forgets the page.
                leaveSignInPage()
                back()
                problem = null
            }
        }

        BackHandler(enabled = screen != Screen.CHOOSE) { back() }

        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Column(
                Modifier.safeDrawingPadding().verticalScroll(rememberScrollState()).padding(20.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Column(Modifier.widthIn(max = 560.dp).fillMaxWidth()) {
                    Text("Tailscale in this app", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.height(8.dp))
                    problem?.let { Problem(it, serverSaid) }
                    when {
                        !configured -> Body("First save the hub address, group token and E2E key on the main screen.")
                        phase == TailnetPhase.CONNECTED -> Connected(prefs, status, cueDone) { cueTick++ }
                        screen == Screen.BROWSER -> {
                            Waiting(
                                if (!opened) "Asking Tailscale for the sign-in page…"
                                else "Waiting for you to finish signing in. This screen comes back by itself.",
                            )
                            if (opened && authUrl.isNotEmpty()) {
                                Primary("Open the sign-in page again") { inBrowser = openPage(authUrl) }
                            }
                            Secondary("Cancel") { back() }
                        }
                        screen == Screen.KEY -> KeyScreen(key, { key = it }, ::back) {
                            val clean = cleanAuthKey(key)
                            if (clean == null) {
                                problem = TailnetProblem.KEY_FORMAT
                            } else if (begin(Screen.KEY_WAIT)) {
                                key = ""
                                node.signInWithKey(clean)
                            }
                        }
                        screen == Screen.KEY_WAIT -> {
                            Waiting("Joining with the key…")
                            Secondary("Cancel") { back() }
                        }
                        phase == TailnetPhase.NEEDS_APPROVAL -> Body(tailnetLine(phase, status))
                        else -> Choose(phase, prefs.enabled, onBrowser = {
                            if (begin(Screen.BROWSER)) node.signInWithBrowser()
                        }, onKey = {
                            problem = null
                            screen = Screen.KEY
                        })
                    }
                    if (prefs.enabled && screen == Screen.CHOOSE) {
                        Spacer(Modifier.height(16.dp))
                        Secondary("Turn off (use the Tailscale app)") { turnOff(prefs) }
                        if (prefs.joined) Secondary("Sign out and forget this device") {
                            node.signOut()
                            turnOff(prefs)
                        }
                    }
                }
            }
        }
    }

    @Composable
    private fun Choose(phase: TailnetPhase, enabled: Boolean, onBrowser: () -> Unit, onKey: () -> Unit) {
        if (phase == TailnetPhase.SIGN_IN_AGAIN) {
            Body("Sign in again: Tailscale no longer accepts this device (its key expired or it was removed).")
        } else {
            Body("clipsync joins your tailnet by itself, as its own device. The Tailscale app is then not needed.")
        }
        if (enabled && AndroidTailnetPrefs(this).joined && phase == TailnetPhase.CONNECTING) Body("Connecting with the saved sign-in…")
        Choice(
            "Sign in with Google (easiest)",
            "One sign-in page; the device gets your account's access and must sign in again in about 180 days unless you turn key expiry off.",
            onBrowser,
        )
        Choice(
            "Use an auth key (more locked down)",
            "About a minute in the Tailscale admin page; the device can then be limited to just the hub, and tagged devices do not expire by default.",
            onKey,
        )
    }

    @Composable
    private fun Choice(title: String, consequence: String, onClick: () -> Unit) {
        OutlinedCard(onClick = onClick, modifier = Modifier.fillMaxWidth().padding(bottom = 12.dp)) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(title, style = MaterialTheme.typography.titleMedium)
                Text(consequence, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }

    @Composable
    private fun KeyScreen(key: String, onKey: (String) -> Unit, onBack: () -> Unit, onJoin: () -> Unit) {
        Body("In the Tailscale admin page: Settings > Keys > Generate auth key.")
        Body("• Add a tag, for example tag:clipsync (the tag must be in your access rules first, see below).\n• Reusable: off.\n• Ephemeral: off.")
        OutlinedTextField(
            value = key,
            onValueChange = onKey,
            label = { Text("Auth key (tskey-auth-…)") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
            modifier = Modifier.fillMaxWidth(),
        )
        Body("A copied key is synced to your other devices like any clip. With Reusable off it is useless once this device has joined.")
        Primary("Join", onJoin)
        Spacer(Modifier.height(16.dp))
        Text("Example access rule", style = MaterialTheme.typography.titleSmall)
        Body(
            "Add these entries to your existing policy (Access controls). Do not replace the policy. " +
                "Rules only add access: while a rule still lets \"*\" reach \"*\", this device can reach everything.",
        )
        Card(Modifier.fillMaxWidth()) {
            SelectionContainer {
                Text(
                    accessRuleSnippet(node.hubTargets.ifEmpty { configuredHubs() }),
                    fontFamily = FontFamily.Monospace,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(12.dp),
                )
            }
        }
        Secondary("Back", onBack)
    }

    private fun configuredHubs() = ConfigStore(this).load()?.urls?.mapNotNull(::forwardTarget).orEmpty()

    @Composable
    private fun Connected(prefs: AndroidTailnetPrefs, status: NodeStatus?, cueDone: Boolean, redraw: () -> Unit) {
        val machine = status?.machine.orEmpty()
        val expiry = status?.keyExpiry ?: 0
        val now = System.currentTimeMillis()
        Body(tailnetLine(TailnetPhase.CONNECTED, status))
        when {
            expiry <= 0 -> Body("Key expiry is off for this device. Nothing else to do.")
            !cueDone -> {
                Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Turn off key expiry", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "In the Tailscale admin page: Machines, ${machine.ifEmpty { "this device" }}, " +
                                "the three-dot menu, Disable key expiry.",
                        )
                        Text("Otherwise it must sign in again on ${expiryDate(expiry)} (in ${daysUntil(expiry, now)} days).")
                        TextButton(onClick = { openPage(MACHINES_PAGE) }) { Text("Open the Machines page") }
                    }
                }
                Primary("Done") {
                    prefs.expiryCueDone = true
                    redraw()
                }
                Secondary("Remind me later") {
                    prefs.expiryRemindAtMs = System.currentTimeMillis() + REMIND_AFTER_MS
                    finish()
                }
            }
            else -> Body("Tailscale still gives an expiry date for this device: ${expiryDate(expiry)}.")
        }
        if (expiry <= 0 || cueDone) Primary("Close") { finish() }
    }

    @Composable
    private fun Problem(p: TailnetProblem, serverSaid: String) {
        Card(
            Modifier.fillMaxWidth().padding(vertical = 8.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer),
        ) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(p.sentence, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onErrorContainer)
                Text(p.why, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onErrorContainer)
                if (serverSaid.isNotEmpty()) {
                    Text("Tailscale said: $serverSaid", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer)
                }
            }
        }
    }

    @Composable
    private fun Waiting(text: String) {
        CircularProgressIndicator(Modifier.padding(bottom = 12.dp))
        Body(text)
    }

    @Composable
    private fun Body(s: String) = Text(s, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(bottom = 12.dp))

    @Composable
    private fun Primary(label: String, onClick: () -> Unit) =
        Button(onClick = onClick, modifier = Modifier.fillMaxWidth().padding(top = 12.dp)) { Text(label) }

    @Composable
    private fun Secondary(label: String, onClick: () -> Unit) =
        TextButton(onClick = onClick, modifier = Modifier.fillMaxWidth()) { Text(label) }

    private companion object {
        const val IN_BROWSER = "in_browser"
        const val CANCEL_GRACE_MS = 5_000L
        const val NO_ANSWER_MS = 30_000L
        const val MACHINES_PAGE = "https://console.tailscale.com/admin/machines"
    }
}
