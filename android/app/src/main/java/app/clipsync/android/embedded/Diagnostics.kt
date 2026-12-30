package app.clipsync.android.embedded

/**
 * The copyable diagnostics report. Built only from our own fields, then passed through
 * [Redactor] as a safety net. Never contains the token, the E2E key, the adb key, a pairing code
 * or clip text.
 */
object Diagnostics {
    data class Event(val time: String, val text: String)

    /**
     * The error line for a dead helper. The app is not its parent, so Android gives it no exit
     * status or signal; record what the phone was doing instead. The time is added by the store.
     */
    fun helperDeath(upSeconds: Long?, screenOn: Boolean, locked: Boolean, usb: String, wirelessDebugging: Boolean?): String =
        "helper died: exit reason unavailable; up=${upSeconds?.let { "${it}s" } ?: "?"} screen=${if (screenOn) "on" else "off"} " +
            "locked=$locked usb=$usb wdbg=${wirelessDebugging ?: "?"}"

    /** The diagnostics text: the sections, then the history and the errors. */
    fun report(sections: List<Pair<String, List<Pair<String, String>>>>, history: List<Event>, errors: List<Event>): String {
        val out = StringBuilder()
        out.append("clipsync diagnostics (no tokens, keys, codes or clip text)\n")
        for ((title, rows) in sections) {
            out.append("\n[").append(title).append("]\n")
            for ((k, v) in rows) out.append(k).append(": ").append(v).append('\n')
        }
        out.append("\n[state history, newest last]\n")
        if (history.isEmpty()) out.append("(none)\n")
        history.forEach { out.append(it.time).append("  ").append(it.text).append('\n') }
        out.append("\n[last errors]\n")
        if (errors.isEmpty()) out.append("(none)\n")
        errors.forEach { out.append(it.time).append("  ").append(it.text).append('\n') }
        return Redactor.redact(out.toString())
    }
}

/**
 * Removes anything that looks like a secret or like clip content. Deliberately greedy: a
 * diagnostics report loses nothing useful when a long random-looking string becomes [redacted].
 */
object Redactor {
    private const val R = "[redacted]"

    private val pem = Regex("-----BEGIN [A-Z ]+-----[\\s\\S]*?-----END [A-Z ]+-----")
    /** key = value / key: value where the key names a secret or content. */
    private val namedSecret = Regex(
        "(?i)\\b(token|e2e[_ ]?key|secret|password|passwd|private[_ ]?key|pairing[_ ]?code|code|clip(?:board)?[_ ]?(?:text|content)|text)\\s*[:=]\\s*\\S+",
    )
    /** Bearer tokens, Fernet keys, base64 blobs: 20+ characters of a base64/base64url alphabet with letters and digits mixed. */
    private val longToken = Regex("[A-Za-z0-9+/_\\-]{20,}={0,2}")
    /** A pairing code typed alone: exactly six digits. */
    private val sixDigits = Regex("(?<![\\d.:-])\\d{6}(?![\\d.:-])")
    private val wsUserInfo = Regex("(wss?://)[^/@\\s]+@")

    /** [text] with keys, named secrets, URL user info, random-looking tokens and six-digit codes replaced. */
    fun redact(text: String): String {
        var s = pem.replace(text, R)
        s = namedSecret.replace(s) { m -> m.value.substringBefore(m.value.firstOrNull { it == ':' || it == '=' }?.toString() ?: "") + "=" + R }
        s = wsUserInfo.replace(s) { m -> m.groupValues[1] + R + "@" }
        s = longToken.replace(s) { m -> if (looksRandom(m.value)) R else m.value }
        s = sixDigits.replace(s, R)
        return s
    }

    /** Mixed letters and digits (or base64 symbols): not a plain word, a path segment or a class name. */
    private fun looksRandom(v: String): Boolean {
        val hasDigit = v.any { it.isDigit() }
        val hasUpper = v.any { it.isUpperCase() }
        val hasLower = v.any { it.isLowerCase() }
        val hasSymbol = v.any { it == '+' || it == '/' || it == '=' }
        return (hasDigit && (hasUpper || hasLower) && (hasUpper && hasLower || hasSymbol || v.length >= 32)) || (hasSymbol && hasUpper && hasLower)
    }
}
