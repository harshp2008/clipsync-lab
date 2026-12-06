package app.clipsync.android.embedded.ui

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import app.clipsync.android.embedded.HelperManager

/** Copyable, redacted report: versions, checks, state history, last errors. */
class DiagnosticsActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val manager = HelperManager.get(this)
        setContent {
            ClipsyncTheme {
                var report by remember { mutableStateOf(manager.diagnostics()) }
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.safeDrawingPadding().padding(16.dp)) {
                        Text("Diagnostics", style = MaterialTheme.typography.headlineSmall)
                        Text("No tokens, keys, pairing codes or clip text are included.", style = MaterialTheme.typography.bodySmall)
                        Row(Modifier.padding(vertical = 12.dp)) {
                            Button(onClick = { Fixes.copyDiagnostics(this@DiagnosticsActivity) }) { Text("Copy") }
                            Spacer(Modifier.width(8.dp))
                            OutlinedButton(onClick = { report = manager.diagnostics() }) { Text("Refresh") }
                        }
                        SelectionContainer(Modifier.verticalScroll(rememberScrollState())) {
                            Text(report, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
    }
}
