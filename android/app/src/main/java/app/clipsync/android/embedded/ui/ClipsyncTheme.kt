/*
 * The app's Material 3 Expressive theme. The brand colour is UScreen Pro's green (#047857 light, #34D399 dark),
 * with its surfaces, in place of the wallpaper's dynamic colour. Every colour role is set, so none falls back to
 * the baseline purple. Type, shape and motion are the library's Material 3 defaults.
 */
package app.clipsync.android.embedded.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialExpressiveTheme
import androidx.compose.material3.MotionScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// The "fixed" roles are the same in both schemes.
private val PrimaryFixed = Color(0xFFA7F3D0)
private val PrimaryFixedDim = Color(0xFF6EE7B7)
private val OnPrimaryFixed = Color(0xFF002114)
private val OnPrimaryFixedVariant = Color(0xFF005138)
private val SecondaryFixed = Color(0xFFC9EBD9)
private val SecondaryFixedDim = Color(0xFFAECFBE)
private val OnSecondaryFixed = Color(0xFF0B2A1D)
private val OnSecondaryFixedVariant = Color(0xFF2F4A3C)
private val TertiaryFixed = Color(0xFFC4EFD0)
private val TertiaryFixedDim = Color(0xFF8FD6A3)
private val OnTertiaryFixed = Color(0xFF00210D)
private val OnTertiaryFixedVariant = Color(0xFF005227)

internal val ClipsyncLightColors: ColorScheme = lightColorScheme(
    primary = Color(0xFF047857),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFDCEDE3),
    onPrimaryContainer = Color(0xFF0B2A1D),
    inversePrimary = Color(0xFF34D399),
    secondary = Color(0xFF0B2A1D),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFC9EBD9),
    onSecondaryContainer = Color(0xFF0B2A1D),
    tertiary = Color(0xFF1B6B3A),
    onTertiary = Color(0xFFFFFFFF),
    tertiaryContainer = Color(0xFFC4EFD0),
    onTertiaryContainer = Color(0xFF00210D),
    background = Color(0xFFF5FBF7),
    onBackground = Color(0xFF141D1B),
    surface = Color(0xFFF5FBF7),
    onSurface = Color(0xFF141D1B),
    surfaceVariant = Color(0xFFD4E7E0),
    onSurfaceVariant = Color(0xFF3A4A45),
    surfaceTint = Color(0xFF047857),
    inverseSurface = Color(0xFF29322F),
    inverseOnSurface = Color(0xFFECF6F1),
    error = Color(0xFFBA1A1A),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFFDAD6),
    onErrorContainer = Color(0xFF410002),
    outline = Color(0xFF6B7C75),
    outlineVariant = Color(0xFFB8CBC4),
    scrim = Color(0xFF000000),
    surfaceBright = Color(0xFFF5FBF7),
    surfaceDim = Color(0xFFD4E2DB),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFECF6F1),
    surfaceContainer = Color(0xFFE6F0EC),
    surfaceContainerHigh = Color(0xFFDDEBE5),
    surfaceContainerHighest = Color(0xFFD4E7E0),
    primaryFixed = PrimaryFixed,
    primaryFixedDim = PrimaryFixedDim,
    onPrimaryFixed = OnPrimaryFixed,
    onPrimaryFixedVariant = OnPrimaryFixedVariant,
    secondaryFixed = SecondaryFixed,
    secondaryFixedDim = SecondaryFixedDim,
    onSecondaryFixed = OnSecondaryFixed,
    onSecondaryFixedVariant = OnSecondaryFixedVariant,
    tertiaryFixed = TertiaryFixed,
    tertiaryFixedDim = TertiaryFixedDim,
    onTertiaryFixed = OnTertiaryFixed,
    onTertiaryFixedVariant = OnTertiaryFixedVariant,
)

internal val ClipsyncDarkColors: ColorScheme = darkColorScheme(
    primary = Color(0xFF34D399),
    onPrimary = Color(0xFF00382A),
    primaryContainer = Color(0xFF183F2C),
    onPrimaryContainer = Color(0xFFCFE9DB),
    inversePrimary = Color(0xFF047857),
    secondary = Color(0xFFCFE9DB),
    onSecondary = Color(0xFF0B2A1D),
    secondaryContainer = Color(0xFF2F4A3C),
    onSecondaryContainer = Color(0xFFCFE9DB),
    tertiary = Color(0xFF8FD6A3),
    onTertiary = Color(0xFF0B2A1D),
    tertiaryContainer = Color(0xFF005227),
    onTertiaryContainer = Color(0xFFC4EFD0),
    background = Color(0xFF0C1513),
    onBackground = Color(0xFFDBE5E0),
    surface = Color(0xFF0C1513),
    onSurface = Color(0xFFDBE5E0),
    surfaceVariant = Color(0xFF3A4A45),
    onSurfaceVariant = Color(0xFFB8CBC4),
    surfaceTint = Color(0xFF34D399),
    inverseSurface = Color(0xFFDBE5E0),
    inverseOnSurface = Color(0xFF29322F),
    error = Color(0xFFFFB4AB),
    onError = Color(0xFF690005),
    errorContainer = Color(0xFF93000A),
    onErrorContainer = Color(0xFFFFDAD6),
    outline = Color(0xFF85968F),
    outlineVariant = Color(0xFF3A4A45),
    scrim = Color(0xFF000000),
    surfaceBright = Color(0xFF323B39),
    surfaceDim = Color(0xFF0C1513),
    surfaceContainerLowest = Color(0xFF08100E),
    surfaceContainerLow = Color(0xFF141D1B),
    surfaceContainer = Color(0xFF18211F),
    surfaceContainerHigh = Color(0xFF232E2B),
    surfaceContainerHighest = Color(0xFF2E3936),
    primaryFixed = PrimaryFixed,
    primaryFixedDim = PrimaryFixedDim,
    onPrimaryFixed = OnPrimaryFixed,
    onPrimaryFixedVariant = OnPrimaryFixedVariant,
    secondaryFixed = SecondaryFixed,
    secondaryFixedDim = SecondaryFixedDim,
    onSecondaryFixed = OnSecondaryFixed,
    onSecondaryFixedVariant = OnSecondaryFixedVariant,
    tertiaryFixed = TertiaryFixed,
    tertiaryFixedDim = TertiaryFixedDim,
    onTertiaryFixed = OnTertiaryFixed,
    onTertiaryFixedVariant = OnTertiaryFixedVariant,
)

@Composable
fun ClipsyncTheme(content: @Composable () -> Unit) {
    MaterialExpressiveTheme(
        colorScheme = if (isSystemInDarkTheme()) ClipsyncDarkColors else ClipsyncLightColors,
        motionScheme = MotionScheme.expressive(),
        content = content,
    )
}
