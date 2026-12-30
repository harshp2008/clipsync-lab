package app.clipsync.android

import app.clipsync.android.wire.Announce
import java.util.Locale

/**
 * The quiet "Syncing image…" notice (2026-12-18), the phone's half of clipsync/notices.py:
 *
 *  * An announced image that is on the clipboard within [Announce.NOTICE_DELAY_MS] shows nothing.
 *  * Otherwise "Syncing image from Laptop…" shows until it is there, then "ready to paste" for
 *    [READY_SHOWN_MS], or "didn't arrive" after the timeout.
 *  * A failure (too large to send) shows at once.
 *
 * One notice at a time; a newer announce replaces an older one. No Android types: the caller
 * draws [show] as a low-importance notification. Text clips never get a notice.
 */
class ImageNotices(
    private val deviceId: String,
    private val schedule: (Long, () -> Unit) -> () -> Unit,
    private val show: (title: String, text: String, autoCancelMs: Long?) -> Unit,
    private val hide: () -> Unit,
) {
    private var pending: Announce? = null
    private var shown = false
    private var cancelTimer: (() -> Unit)? = null

    /** Another device announced an image for us: start the notice timer. */
    @Synchronized
    fun incoming(info: Announce, sender: String?) {
        if (sender == deviceId || !info.addressedTo(deviceId)) return
        clearTimer()
        if (shown) hide()
        shown = false
        pending = info
        cancelTimer = schedule(Announce.NOTICE_DELAY_MS) { stillWaiting(info.id) }
    }

    /** An image with this content hash is on the clipboard now (or was already). */
    @Synchronized
    fun arrived(contentHash: String) {
        val info = pending ?: return
        if (info.id != contentHash) return
        clearTimer()
        pending = null
        if (shown) show("Image from ${info.name} is ready to paste", sizeLine(info), READY_SHOWN_MS)
        shown = false
    }

    /** Show a failure notice for a while. */
    @Synchronized
    fun failed(title: String, text: String) {
        show(title, text, FAILED_SHOWN_MS)
    }

    @Synchronized
    private fun stillWaiting(id: String) {
        val info = pending?.takeIf { it.id == id } ?: return
        shown = true
        show("Syncing image from ${info.name}…", sizeLine(info), null)
        cancelTimer = schedule(timeoutMs(info.size)) { gaveUp(id) }
    }

    @Synchronized
    private fun gaveUp(id: String) {
        val info = pending?.takeIf { it.id == id } ?: return
        pending = null
        shown = false
        cancelTimer = null
        show("Image from ${info.name} didn't arrive", sizeLine(info), FAILED_SHOWN_MS)
    }

    private fun clearTimer() {
        cancelTimer?.invoke()
        cancelTimer = null
    }

    companion object {
        const val READY_SHOWN_MS = 2_500L
        const val FAILED_SHOWN_MS = 15_000L
        const val TIMEOUT_MIN_MS = 30_000L
        const val TIMEOUT_MAX_MS = 300_000L
        const val SLOW_BYTES_PER_S = 60_000L

        fun timeoutMs(size: Long): Long = (size * 1000 / SLOW_BYTES_PER_S).coerceIn(TIMEOUT_MIN_MS, TIMEOUT_MAX_MS)

        fun sizeLine(info: Announce): String = "${size(info.size)} ${info.mime.substringAfter('/').uppercase()}"

        fun size(bytes: Long): String =
            if (bytes >= 100_000) "%.1f MB".format(Locale.US, bytes / 1_000_000.0) else "${maxOf(bytes / 1000, 1)} KB"
    }
}
