package app.clipsync.android.embedded.ui

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The green scheme: complete, and readable. */
class ClipsyncThemeTest {
    /** Every colour role of a scheme by name (the getters of an inline class return its Long). */
    private fun roles(scheme: ColorScheme) = ColorScheme::class.java.methods
        .filter { it.name.startsWith("get") && it.parameterCount == 0 && it.returnType == Long::class.javaPrimitiveType }
        .associate { it.name.removePrefix("get").substringBefore('-') to it.invoke(scheme) as Long }

    private fun assertNoBaselineRole(ours: ColorScheme, baseline: ColorScheme) {
        val neutral = setOf(Color.White.value.toLong(), Color.Black.value.toLong())
        val theirs = roles(baseline)
        val left = roles(ours).filter { (name, value) -> value == theirs[name] && value !in neutral }.keys
        assertEquals("roles still on the baseline (purple) scheme", emptySet<String>(), left)
    }

    @Test
    fun noRoleFallsBackToTheBaselineScheme() {
        assertTrue("reflection found the roles", roles(ClipsyncLightColors).size > 40)
        assertNoBaselineRole(ClipsyncLightColors, lightColorScheme())
        assertNoBaselineRole(ClipsyncDarkColors, darkColorScheme())
    }

    @Test
    fun theBrandColourIsUScreenProsGreen() {
        assertEquals(Color(0xFF047857), ClipsyncLightColors.primary)
        assertEquals(Color(0xFF34D399), ClipsyncDarkColors.primary)
    }

    @Test
    fun textColoursReadOnTheirContainers() {
        for (c in listOf(ClipsyncLightColors, ClipsyncDarkColors)) {
            val pairs = listOf(
                "primary" to (c.onPrimary to c.primary),
                "primaryContainer" to (c.onPrimaryContainer to c.primaryContainer),
                "secondary" to (c.onSecondary to c.secondary),
                "secondaryContainer" to (c.onSecondaryContainer to c.secondaryContainer),
                "tertiary" to (c.onTertiary to c.tertiary),
                "tertiaryContainer" to (c.onTertiaryContainer to c.tertiaryContainer),
                "error" to (c.onError to c.error),
                "errorContainer" to (c.onErrorContainer to c.errorContainer),
                "surface" to (c.onSurface to c.surface),
                "surfaceContainer" to (c.onSurfaceVariant to c.surfaceContainer),
                "surfaceContainerHighest" to (c.onSurfaceVariant to c.surfaceContainerHighest),
                "inverseSurface" to (c.inverseOnSurface to c.inverseSurface),
                "primary on surface" to (c.primary to c.surface),
            )
            for ((name, pair) in pairs) {
                val (a, b) = pair
                val high = maxOf(a.luminance(), b.luminance())
                val low = minOf(a.luminance(), b.luminance())
                val contrast = (high + 0.05f) / (low + 0.05f)
                assertTrue("$name: contrast $contrast", contrast >= 4.5f)
            }
        }
    }
}
