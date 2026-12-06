package app.clipsync.android.embedded.ui

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import app.clipsync.android.ConfigStore
import app.clipsync.android.SyncService
import app.clipsync.android.embedded.FixAction
import app.clipsync.android.embedded.HelperFailure
import app.clipsync.android.embedded.HelperLink
import app.clipsync.android.embedded.HelperManager
import app.clipsync.android.embedded.HelperState
import app.clipsync.android.embedded.HelperStore
import app.clipsync.android.embedded.WizardFacts
import app.clipsync.android.embedded.WizardResume
import app.clipsync.android.embedded.WizardStep
import kotlinx.coroutines.delay

/**
 * First-run wizard for the built-in helper: one step per screen, a progress bar, a live check of
 * each requirement, a "why we ask" screen before every permission, and one action per failure.
 * Compose is used only here and in the diagnostics screen; the rest of the app is unchanged.
 */
class HelperSetupActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // "Re-run setup" starts from the top; every other open resumes where the live checks say.
        if (intent.getBooleanExtra(EXTRA_RESTART, false)) HelperStore(this).wizardStep = 0
        setContent { ClipsyncTheme { Wizard(this, restart = intent.getBooleanExtra(EXTRA_RESTART, false)) } }
    }

    override fun onResume() {
        super.onResume()
        HelperManager.get(this).start()
    }

    companion object {
        const val EXTRA_RESTART = "restart"
    }
}

@Composable
private fun Wizard(activity: Activity, restart: Boolean) {
    val manager = remember { HelperManager.get(activity) }
    val store = remember { HelperStore(activity) }
    var tick by remember { mutableIntStateOf(0) }
    // Opens at the first step that is not actually done: requirements are re-checked live, the saved
    // step only covers the pages that have none (welcome, "why we ask", a skipped battery step).
    var step by remember {
        mutableStateOf(
            if (restart) WizardStep.WELCOME else {
                val m = HelperManager.get(activity)
                WizardResume.firstUndone(
                    store.wizardStep,
                    WizardFacts(
                        notificationsOk = m.notificationsAllowed(),
                        developerOptions = m.facts().developerOptions,
                        usbDebugging = m.facts().usbDebugging,
                        wifi = m.wifiConnected(),
                        paired = store.paired,
                        helperRunning = HelperLink.alive,
                    ),
                )
            },
        )
    }
    LaunchedEffect(step) { if (step.ordinal > store.wizardStep) store.wizardStep = step.ordinal }

    // Live check: refresh once a second and whenever the manager changes state.
    LaunchedEffect(Unit) {
        while (true) {
            delay(1_000)
            tick++
        }
    }
    DisposableEffect(Unit) {
        val l: () -> Unit = { tick++ }
        manager.addListener(l)
        onDispose { manager.removeListener(l) }
    }
    @Suppress("UNUSED_EXPRESSION") tick // read so the values below recompute
    val facts = remember(tick) { manager.facts() }
    val state = remember(tick) { manager.state }
    val failure = remember(tick) { manager.failure }
    val notificationsOk = remember(tick) { manager.notificationsAllowed() }
    val batteryOk = remember(tick) { manager.batteryUnrestricted() }

    val steps = WizardStep.values()
    fun next() { step = steps[minOf(step.ordinal + 1, steps.lastIndex)] }
    fun back() { step = steps[maxOf(step.ordinal - 1, 0)] }
    BackHandler(enabled = step != WizardStep.WELCOME) { back() }

    val notifyLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { tick++ }
    val batteryLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { tick++ }

    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.safeDrawingPadding().padding(20.dp).verticalScroll(rememberScrollState())) {
            LinearProgressIndicator(progress = { (step.ordinal + 1f) / steps.size }, modifier = Modifier.fillMaxWidth())
            Text("Step ${step.ordinal + 1} of ${steps.size}", style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(top = 8.dp))
            Spacer(Modifier.height(16.dp))
            Text(step.title, style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(12.dp))
            when (step) {
                WizardStep.WELCOME -> {
                    Body(
                        "Android does not let apps read the clipboard in the background. clipsync gets around this with a small helper " +
                            "that runs with the same rights as a computer connected over adb. It starts this helper itself, also after a " +
                            "reboot, through Wireless debugging. No separate Shizuku app is needed.",
                    )
                    Body("Setup takes about two minutes and needs Wi-Fi. You pair once; after that clipsync starts the helper by itself.")
                    Primary("Start", ::next)
                }
                WizardStep.NOTIFY_WHY -> {
                    WhyWeAsk(
                        allows = "clipsync can show notifications.",
                        why = "You type the pairing code into a clipsync notification, and the status notification tells you when phone to laptop is paused.",
                        notAllowed = "It does not let clipsync read your other notifications.",
                    )
                    Check("Notifications allowed", notificationsOk)
                    if (notificationsOk || Build.VERSION.SDK_INT < 33) Primary("Next", ::next)
                    else Primary("Allow notifications") { notifyLauncher.launch(Manifest.permission.POST_NOTIFICATIONS) }
                    if (!notificationsOk) FailureCard(activity, HelperFailure.NOTIFICATIONS_DENIED)
                    Secondary("Back", ::back)
                }
                WizardStep.BATTERY_WHY -> {
                    WhyWeAsk(
                        allows = "clipsync may keep running in the background without Android putting it to sleep.",
                        why = "If Android stops clipsync, it cannot restart the helper after a reboot or receive clips. clipsync waits for events; it does not poll.",
                        notAllowed = "It does not let clipsync use the internet or the battery more than it needs; you can undo it in Settings.",
                    )
                    Check("Battery: Unrestricted", batteryOk)
                    if (!batteryOk) {
                        Primary("Allow background use") { requestBattery(activity) { batteryLauncher.launch(it) } }
                    }
                    Body("On Samsung also: Settings > Battery > Background usage limits > Never sleeping apps > add clipsync.")
                    OutlinedButton(onClick = { Fixes.perform(activity, FixAction.OPEN_BATTERY_SETTINGS) }, modifier = Modifier.fillMaxWidth()) {
                        Text("Open clipsync's battery page")
                    }
                    if (batteryOk) Primary("Next", ::next) else Secondary("Skip for now", ::next)
                    Secondary("Back", ::back)
                }
                WizardStep.DEVELOPER -> {
                    Body(
                        "Wireless debugging lives in Developer options. To turn them on: Settings > About phone > Software information > " +
                            "tap Build number 7 times. Then in Developer options keep USB debugging on (Android stops adb, and the helper, without it).",
                    )
                    Check("Developer options on", facts.developerOptions)
                    Check("USB debugging on", facts.usbDebugging)
                    when {
                        !facts.developerOptions -> FailureCard(activity, HelperFailure.DEVELOPER_OPTIONS_OFF, FixAction.OPEN_ABOUT_PHONE)
                        !facts.usbDebugging -> FailureCard(activity, HelperFailure.DEVELOPER_OPTIONS_OFF)
                        else -> Primary("Next", ::next)
                    }
                    Secondary("Back", ::back)
                }
                WizardStep.WIFI -> {
                    Body("Wireless debugging only works on Wi-Fi (not mobile data, not this phone's own hotspot).")
                    Check("Connected to Wi-Fi", facts.wifi)
                    if (facts.wifi) Primary("Next", ::next) else FailureCard(activity, HelperFailure.WIFI_OFF)
                    Secondary("Back", ::back)
                }
                WizardStep.PAIR_WHY -> {
                    WhyWeAsk(
                        allows = "Pairing gives clipsync the same rights as a computer you connect over adb (the \"shell\" user). " +
                            "clipsync also uses it once to give itself permission to change secure settings.",
                        why = "The helper needs the shell user to read the clipboard in the background. The secure-settings permission is used only to switch " +
                            "Wireless debugging back on after a reboot or a Wi-Fi change.",
                        notAllowed = "clipsync uses these rights for nothing else: the helper only watches the clipboard and hands clips to the app. " +
                            "It has no network access, and your group token and key never pass through it.",
                    )
                    Body(
                        "Next: clipsync opens Developer options. Turn on Wireless debugging, tap \"Pair device with pairing code\" and leave that " +
                            "window open. Pull down the notification shade and type the 6-digit code into clipsync's notification.",
                    )
                    Primary(if (facts.paired) "Pair again" else "Start pairing") {
                        switchToBuiltInHelper(activity, store)
                        Fixes.startPairing(activity)
                        next()
                    }
                    if (facts.paired) Secondary("Already paired: skip") {
                        switchToBuiltInHelper(activity, store)
                        step = WizardStep.STARTING
                    }
                    Secondary("Back", ::back)
                }
                WizardStep.PAIRING -> {
                    Check("Wireless debugging on", facts.wirelessDebugging == true)
                    Check("Paired", facts.paired)
                    when {
                        facts.paired -> Primary("Next", ::next)
                        state == HelperState.Pairing -> Body("Waiting for the code in the notification…")
                        else -> Body("Pairing is not running.")
                    }
                    failure?.takeIf { !facts.paired }?.let { FailureCard(activity, it) }
                    if (!facts.paired) OutlinedButton(onClick = { Fixes.startPairing(activity) }, modifier = Modifier.fillMaxWidth()) {
                        Text("Open Wireless debugging and pair")
                    }
                    Secondary("Back", ::back)
                }
                WizardStep.STARTING -> {
                    Check("Helper running", state == HelperState.Running && HelperLink.alive)
                    Body("Now: ${describe(state)}")
                    if (state == HelperState.Running) {
                        Primary("Next", ::next)
                    } else {
                        failure?.let { FailureCard(activity, it) }
                    }
                    Secondary("Back", ::back)
                }
                WizardStep.DONE -> {
                    Body("The helper runs. Copy something on the phone and it reaches your other devices.")
                    val warnings = remember(tick) { manager.warnings() }
                    warnings.forEach { FailureCard(activity, it) }
                    Body("Good to know:")
                    Body("• After a reboot clipsync starts the helper by itself once Wi-Fi is connected.")
                    Body("• On a new Wi-Fi network Android asks once whether to allow Wireless debugging there: tap Allow and tick \"Always allow on this network\".")
                    Body("• If you force stop clipsync, Android does not start it after a reboot until you open it once.")
                    Body("• Turning off USB debugging or Developer options stops the helper.")
                    Primary("Finish") {
                        store.setupDone = true
                        activity.finish()
                    }
                }
            }
        }
    }
}

private fun describe(s: HelperState) = when (s) {
    HelperState.NotSetUp -> "not set up"
    HelperState.NeedsDeveloperOptions -> "needs Developer options"
    HelperState.NeedsWirelessDebugging -> "needs Wireless debugging"
    HelperState.NeedsWifi -> "waiting for Wi-Fi"
    HelperState.NeedsPairing -> "needs pairing"
    HelperState.Pairing -> "pairing"
    HelperState.Starting -> "starting…"
    HelperState.Running -> "running"
    HelperState.Died -> "stopped, restarting soon"
    HelperState.Unsupported -> "not supported on this Android version"
}

/** From here on the app uses the built-in helper; the Settings switch can go back to Shizuku. */
private fun switchToBuiltInHelper(activity: Activity, store: HelperStore) {
    if (store.useShizuku) {
        store.useShizuku = false
        if (ConfigStore(activity).serviceEnabled) {
            activity.stopService(Intent(activity, SyncService::class.java))
            SyncService.start(activity)
        }
    }
    HelperManager.get(activity).start()
}

@SuppressLint("BatteryLife")
private fun requestBattery(activity: Activity, launch: (Intent) -> Unit) {
    launch(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + activity.packageName)))
}

@Composable
private fun WhyWeAsk(allows: String, why: String, notAllowed: String) {
    Card(Modifier.fillMaxWidth().padding(bottom = 12.dp)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Label("What it allows"); Text(allows)
            Label("Why clipsync needs it"); Text(why)
            Label("What it does not allow"); Text(notAllowed)
        }
    }
}

@Composable
private fun Label(s: String) = Text(s, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)

@Composable
private fun Body(s: String) = Text(s, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(bottom = 12.dp))

@Composable
private fun Check(label: String, ok: Boolean) {
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(
            if (ok) "✓" else "✗",
            color = if (ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error,
            style = MaterialTheme.typography.titleMedium,
            modifier = Modifier.padding(end = 12.dp),
        )
        Text(label, style = MaterialTheme.typography.bodyLarge)
    }
}

@Composable
private fun Primary(label: String, onClick: () -> Unit) =
    Button(onClick = onClick, modifier = Modifier.fillMaxWidth().padding(top = 12.dp)) { Text(label) }

@Composable
private fun Secondary(label: String, onClick: () -> Unit) =
    TextButton(onClick = onClick, modifier = Modifier.fillMaxWidth()) { Text(label) }

/** A failure: the plain sentence, why it matters, and exactly one action. */
@Composable
fun FailureCard(activity: Activity, f: HelperFailure, action: FixAction = f.action) {
    Card(
        Modifier.fillMaxWidth().padding(vertical = 8.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer),
    ) {
        Column(Modifier.padding(16.dp)) {
            Text(f.sentence, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onErrorContainer)
            Spacer(Modifier.height(6.dp))
            Text(f.why, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onErrorContainer)
            Button(onClick = { Fixes.perform(activity, action) }, modifier = Modifier.padding(top = 10.dp)) { Text(action.label) }
        }
    }
}

@Composable
fun ClipsyncTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val context = LocalContext.current
    val scheme: ColorScheme = when {
        Build.VERSION.SDK_INT >= 31 -> if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        dark -> darkColorScheme()
        else -> lightColorScheme()
    }
    MaterialTheme(colorScheme = scheme, content = content)
}
