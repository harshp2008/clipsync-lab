package app.clipsync.android

/**
 * The line at the top of the setup screen (B27). The token and key fields are always empty,
 * so without it a configured app looks like a new one.
 */
fun setupStatus(saved: Boolean, syncOn: Boolean): String = when {
    !saved -> "Not set up: enter the hub address, group token and E2E key."
    syncOn -> "Settings are saved; token and key stay hidden. Background sync is on."
    else -> "Settings are saved; token and key stay hidden. Background sync is off."
}
