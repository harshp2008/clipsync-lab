package app.clipsync.android

/** The name this device shows in the group's device list. */
object DeviceName {
    /** Android's own line between phone and tablet layouts: 600 dp smallest width. */
    fun forWidth(smallestScreenWidthDp: Int): String = if (smallestScreenWidthDp >= 600) "Tablet" else "Phone"

    /** The device kind of the roster protocol, by the same line. */
    fun kindForWidth(smallestScreenWidthDp: Int): String = forWidth(smallestScreenWidthDp).lowercase()
}
