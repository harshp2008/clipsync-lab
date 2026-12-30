package app.clipsync.android.embedded

import android.content.SharedPreferences

/**
 * Which phone-to-laptop helper the app uses: the built-in one, or the old Shizuku app. It is decided
 * once and stored; after that only the user changes it. (B71: it used to be worked out on every read
 * from "are there hub addresses", so a new install moved to Shizuku the first time it saved.)
 *
 * [helper] and [config] are the "helper" and "clipsync" preference files.
 */
class HelperMode(
    private val helper: SharedPreferences,
    private val config: SharedPreferences,
    private val shizukuInstalled: () -> Boolean,
) {
    var useShizuku: Boolean
        get() {
            decide()
            return helper.getBoolean(KEY, false)
        }
        set(value) = helper.edit().putBoolean(KEY, value).apply()

    /**
     * Stores the first answer. Run it at process start, before anything can save settings.
     * A new install gets the built-in helper. An install that already has settings and no stored
     * answer was either set up with the Shizuku app before the built-in helper existed (keep it, so
     * phone to laptop does not stop) or moved there by B71: then there is no Shizuku app for it to
     * use, or it has set up the built-in helper.
     */
    fun decide() {
        if (helper.contains(KEY)) return
        useShizuku = config.contains("urls") &&
            !helper.getBoolean("paired", false) &&
            !helper.getBoolean("setup_done", false) &&
            shizukuInstalled()
    }

    private companion object {
        const val KEY = "use_shizuku"
    }
}
