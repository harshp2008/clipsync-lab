package app.clipsync.android

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import app.clipsync.android.embedded.ui.ClipsyncTheme
import app.clipsync.android.mesh.GroupClient
import app.clipsync.android.mesh.HubAddress
import app.clipsync.android.mesh.Joiner
import app.clipsync.android.mesh.MeshException
import app.clipsync.android.tailnet.AndroidTailnetPrefs
import app.clipsync.android.tailnet.Tailnet
import kotlinx.coroutines.delay
import kotlin.concurrent.thread

/** What the join screen shows. */
sealed interface JoinState {
    data class Form(val problem: String? = null) : JoinState
    data class Waiting(val code: String, val joiner: Joiner, val note: String) : JoinState
    data class Done(val group: String, val deviceId: String, val approvedBy: String) : JoinState
}

/**
 * "Join a group": this device shows a code, someone types it on a device of the group, and the
 * settings arrive by themselves (docs/design/easy-setup.md). Nothing secret is typed or shown.
 */
class JoinActivity : ComponentActivity() {
    private var state by mutableStateOf<JoinState>(JoinState.Form())
    private var worker: Thread? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE) // the code is on screen
        val store = ConfigStore(this)
        val address = store.field("urls").split(Regex("[\\s,]+")).firstOrNull().orEmpty()
        val name = store.field("name").ifEmpty { deviceName(this) }
        setContent {
            ClipsyncTheme { JoinScreen(state, address, name, store.load() != null, ::join, ::cancel, ::finish) }
        }
    }

    override fun onDestroy() {
        worker?.interrupt()
        super.onDestroy()
    }

    private fun cancel() {
        worker?.interrupt()
        worker = null
        state = JoinState.Form()
    }

    private fun join(typedAddress: String, name: String) {
        val url = HubAddress.url(typedAddress)
        if (url == null) {
            state = JoinState.Form("That is not an address. Example: 100.101.102.103 or 192.168.1.20:48765")
            return
        }
        worker?.interrupt()
        val app = applicationContext
        worker = thread(name = "join") {
            val me = Thread.currentThread()
            // Only the newest attempt may change the screen or the settings.
            fun show(next: JoinState) = runOnUiThread { if (worker === me) state = next }
            try {
                val groups = GroupStore(app)
                val kind = DeviceName.kindForWidth(resources.configuration.smallestScreenWidthDp)
                val identity = groups.identity()
                val joiner = Joiner(Joiner.info(Joiner.cleanId(name), name, kind, identity), identity.sign)
                val code = Joiner.shown(joiner.code)
                show(JoinState.Waiting(code, joiner, "Waiting for the approval…"))
                val (grant, reached) = GroupClient.join(routes(app, url), joiner) { show(JoinState.Waiting(code, joiner, it)) }
                // The built-in Tailscale's local address is not one to remember.
                groups.joined(grant, if (reached.startsWith("ws://127.0.0.1:")) url else reached, Joiner.cleanName(name))
                val store = ConfigStore(app)
                store.serviceEnabled = true
                Log.i(TAG, "joined a group as ${grant.deviceId}")
                show(JoinState.Done(grant.group, grant.deviceId, grant.approvedBy))
                runOnUiThread {
                    app.stopService(Intent(app, SyncService::class.java))
                    SyncService.start(app)
                }
            } catch (e: InterruptedException) {
                Log.i(TAG, "join cancelled")
            } catch (e: MeshException) {
                show(JoinState.Form(e.message))
            } catch (e: Exception) {
                Log.w(TAG, "join failed: ${e.javaClass.simpleName}")
                show(JoinState.Form("Joining failed (${e.javaClass.simpleName}). Start again."))
            }
        }
    }

    /** The address, and before it the way through the built-in Tailscale when that is on. */
    private fun routes(app: Context, url: String): List<String> {
        if (!AndroidTailnetPrefs(app).enabled) return listOf(url)
        val node = Tailnet.get(app)
        // With the hubs in use, so a running sync keeps its way.
        node.start(listOf(url) + ConfigStore(app).load()?.urls.orEmpty())
        val until = SystemClock.elapsedRealtime() + TAILNET_WAIT_MS
        while (node.route(listOf(url)).size < 2 && SystemClock.elapsedRealtime() < until) Thread.sleep(200)
        return node.route(listOf(url))
    }

    private companion object {
        const val TAG = "clipsync"
        const val TAILNET_WAIT_MS = 10_000L

        fun deviceName(context: Context): String =
            Settings.Global.getString(context.contentResolver, Settings.Global.DEVICE_NAME)?.takeIf { it.isNotBlank() }
                ?: DeviceName.forWidth(context.resources.configuration.smallestScreenWidthDp)
    }
}

@Composable
private fun JoinScreen(
    state: JoinState,
    address: String,
    name: String,
    configured: Boolean,
    join: (String, String) -> Unit,
    cancel: () -> Unit,
    close: () -> Unit,
) {
    var typedAddress by remember { mutableStateOf(address) }
    var typedName by remember { mutableStateOf(name) }
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(
            Modifier.safeDrawingPadding().padding(20.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text("Join a group", style = MaterialTheme.typography.headlineSmall)
            when (state) {
                is JoinState.Form -> {
                    Text("This device will show a code. Type it on a laptop that is already in the group. That is all.")
                    if (configured) Text("This replaces the group this device is in now.")
                    state.problem?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                    OutlinedTextField(
                        typedAddress, { typedAddress = it },
                        label = { Text("Address of the hub") },
                        supportingText = { Text("The box or a laptop of the group, for example 100.101.102.103") },
                        // On a tablet held sideways the keyboard covers the button.
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go),
                        keyboardActions = KeyboardActions(onGo = { join(typedAddress, typedName) }),
                        singleLine = true, modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        typedName, { typedName = it },
                        label = { Text("Name of this device") },
                        singleLine = true, modifier = Modifier.fillMaxWidth(),
                    )
                    Button({ join(typedAddress, typedName) }, Modifier.fillMaxWidth()) { Text("Show the code") }
                }
                is JoinState.Waiting -> {
                    Text("On a laptop that is already in the group, run")
                    Text("clipsync approve", fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.titleMedium)
                    Text("and type this code:")
                    Card(Modifier.fillMaxWidth()) {
                        Text(
                            state.code, Modifier.padding(20.dp), fontFamily = FontFamily.Monospace,
                            style = MaterialTheme.typography.displaySmall,
                        )
                    }
                    Remaining(state.joiner)
                    Text(state.note)
                    OutlinedButton(cancel, Modifier.fillMaxWidth()) { Text("Cancel") }
                }
                is JoinState.Done -> {
                    Text("Done. This device is in the group ${state.group} as ${state.deviceId}.")
                    if (state.approvedBy.isNotEmpty()) Text("Approved by ${state.approvedBy}. Sync is on.")
                    Text("To send what you copy here by itself, set up the helper on the first screen.")
                    Button(close, Modifier.fillMaxWidth()) { Text("Close") }
                }
            }
        }
    }
}

@Composable
private fun Remaining(joiner: Joiner) {
    var left by remember { mutableLongStateOf(joiner.remainingMs) }
    LaunchedEffect(joiner) {
        while (true) {
            left = joiner.remainingMs
            delay(1_000)
        }
    }
    Text("Valid for ${left / 60_000}:${"%02d".format(left / 1000 % 60)}, for one device.")
}
