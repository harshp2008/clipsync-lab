package app.clipsync.android.embedded.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.SegmentedListItem
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import app.clipsync.android.embedded.HelperMainUi

/**
 * The phone-to-laptop helper on the main screen: which one to use (only a tap here, or the built-in helper's
 * set-up, changes it), its state, and the one thing the picked helper may need.
 */
@Composable
fun HelperSetting(
    useShizuku: Boolean,
    ui: HelperMainUi,
    onPick: (useShizuku: Boolean) -> Unit,
    onSetUp: () -> Unit,
    onAllowShizuku: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(
        // Apart from the platform widgets above, which have no space of their own; centred and at most 640 dp wide
        // on a tablet (wrapContentWidth first: the hosting view asks for its full width).
        modifier = modifier.padding(top = 16.dp).fillMaxWidth().wrapContentWidth().widthIn(max = 640.dp).fillMaxWidth(),
        shape = MaterialTheme.shapes.extraLarge,
        color = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(
                "Phone-to-laptop helper",
                style = MaterialTheme.typography.titleMediumEmphasized,
                modifier = Modifier.padding(horizontal = 8.dp).semantics { heading() },
            )
            Column(Modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(ListItemDefaults.SegmentedGap)) {
                Choice(0, !useShizuku, "Built-in helper", "Part of clipsync. Starts by itself, also after a reboot.") { onPick(false) }
                Choice(1, useShizuku, "Shizuku app (the old way)", "Needs the separate Shizuku app.") { onPick(true) }
            }
            Text(
                ui.status,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 8.dp).semantics { liveRegion = LiveRegionMode.Polite },
            )
            if (ui.showSetupButton) {
                Button(onClick = onSetUp, shapes = ButtonDefaults.shapes(), modifier = Modifier.fillMaxWidth()) {
                    Text("Set up the built-in helper")
                }
            }
            if (useShizuku) {
                FilledTonalButton(onClick = onAllowShizuku, shapes = ButtonDefaults.shapes(), modifier = Modifier.fillMaxWidth()) {
                    Text("Allow Shizuku")
                }
            }
        }
    }
}

@Composable
private fun Choice(index: Int, selected: Boolean, label: String, supporting: String, onClick: () -> Unit) {
    SegmentedListItem(
        selected = selected,
        onClick = onClick,
        shapes = ListItemDefaults.segmentedShapes(index, count = 2),
        modifier = Modifier.fillMaxWidth().semantics { role = Role.RadioButton },
        leadingContent = { RadioButton(selected = selected, onClick = null) },
        supportingContent = { Text(supporting) },
    ) {
        Text(label)
    }
}
