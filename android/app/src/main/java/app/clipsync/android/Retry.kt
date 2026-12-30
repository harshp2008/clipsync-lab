package app.clipsync.android

/**
 * Delays between further attempts at something that gives no failure signal, such as
 * binding the Shizuku helper (B29). The last delay repeats.
 */
class Retry(private val delaysSeconds: List<Int> = listOf(2, 4, 8, 15, 30, 60)) {
    private var attempt = 0

    /** The next wait in milliseconds; stays at the last step once it is reached. */
    fun nextDelayMs(): Long = delaysSeconds[minOf(attempt++, delaysSeconds.lastIndex)] * 1000L

    /** It worked, or something changed: start with the short delays again. */
    fun reset() {
        attempt = 0
    }
}
