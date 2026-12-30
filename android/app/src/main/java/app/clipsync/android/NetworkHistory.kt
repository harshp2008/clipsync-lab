package app.clipsync.android

/** Tells a changed or returned default network from the first one we hear about (B53). */
class NetworkHistory {
    private var last: Any? = null
    private var gone = false

    /** True when connections made before now belong to a network that went away or was replaced. */
    @Synchronized
    fun available(network: Any): Boolean {
        val changed = gone || (last != null && last != network)
        last = network
        gone = false
        return changed
    }

    /** The default network went away. */
    @Synchronized
    fun lost() {
        gone = true
    }
}
