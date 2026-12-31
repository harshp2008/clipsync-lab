package app.clipsync.android

/**
 * The line at the top of the setup screen (B27). The token and key fields are always empty,
 * so without it a configured app looks like a new one.
 */
fun setupStatus(saved: Boolean, syncOn: Boolean, removed: Boolean = false): String = when {
    !saved -> "Not set up: tap \"Join a group\"."
    removed -> "This device was removed from its group. Tap \"Join a group\" to come back."
    syncOn -> "Settings are saved; token and key stay hidden. Background sync is on."
    else -> "Settings are saved; token and key stay hidden. Background sync is off."
}
