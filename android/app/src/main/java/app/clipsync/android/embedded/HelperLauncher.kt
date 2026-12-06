package app.clipsync.android.embedded

/**
 * The one shell command the app sends through adb, and the parser for its output. Every value
 * in the command is ours (package name, APK path); nothing the user typed, and no secret: adbd
 * writes `shell:` commands to the phone log (B32).
 */
object HelperLauncher {
    const val PROCESS_NAME = "clipsync-helper" // 15 characters: fits the kernel's process name
    const val MAIN_CLASS = "app.clipsync.android.helper.HelperMain"
    private const val PERMISSION = "android.permission.WRITE_SECURE_SETTINGS"

    /**
     * The launch comes FIRST and the slow `pm grant` after it, so a hang-up in the middle can never
     * skip the launch (B45). [killOld] adds `pkill` for a helper the app has not seen attach for
     * longer than the attach timeout; never for one that is still starting or attached.
     */
    fun command(packageName: String, apkPath: String, killOld: Boolean = false): String {
        require(apkPath.startsWith("/") && apkPath.none { it == '\'' || it == '\n' }) { "unexpected APK path" }
        require(packageName.all { it.isLetterOrDigit() || it == '.' || it == '_' })
        return listOfNotNull(
            // The kernel name (comm) of an app_process child stays "main", so -x never matches;
            // match the command line instead, anchored so this shell (whose own command line
            // contains the name) is not killed.
            if (killOld) "pkill -f '^$PROCESS_NAME'" else null,
            "(CLASSPATH='$apkPath' setsid /system/bin/app_process /system/bin --nice-name=$PROCESS_NAME $MAIN_CLASS </dev/null >/dev/null 2>&1 &)",
            "echo launched=1",
            "pm grant $packageName $PERMISSION >/dev/null 2>&1; echo grant=$?",
            "echo authtime=$(settings get global adb_allowed_connection_time)",
            "echo tlsport=$(getprop service.adb.tls.port)",
        ).joinToString("; ")
    }

    /** The launch did not report `launched=1`. [output] is already redacted. */
    class LaunchFailed(message: String, val output: String) : Exception(message)

    /** How long we wait for the command to finish before giving up. */
    const val SHELL_TIMEOUT_MS = 15_000L

    /**
     * Run the launch command and keep the connection open until the shell ends or the timeout
     * passes. A missing `launched=1` is a failure with the (redacted) output attached.
     */
    fun launch(adb: app.clipsync.android.adb.AdbConnection, command: String, timeoutMs: Long = SHELL_TIMEOUT_MS): Report {
        val result = adb.shellWithin(command, timeoutMs)
        val report = parse(result.output)
        if (!report.launched) {
            val why = if (result.closed) "the shell ended without launched=1" else "no launched=1 within ${timeoutMs / 1000} s"
            throw LaunchFailed(why, Redactor.redact(result.output).take(500))
        }
        return report
    }

    /** A daily no-op through adb, so Android's 7-day authorisation timeout sees the key used. */
    const val KEEPALIVE = "echo ok=1"

    data class Report(
        /** true if `pm grant` worked (WRITE_SECURE_SETTINGS), null if not reported. */
        val granted: Boolean?,
        /** adb_allowed_connection_time in ms; 0 means the timeout is disabled; null means default (7 days). */
        val authTimeoutMs: Long?,
        val launched: Boolean,
    ) {
        /** The developer option "Disable adb authorisation timeout" is on. */
        val authTimeoutDisabled: Boolean get() = authTimeoutMs == 0L
    }

    fun parse(output: String): Report {
        val values = output.lineSequence()
            .map { it.trim() }
            .filter { '=' in it }
            .associate { it.substringBefore('=') to it.substringAfter('=') }
        return Report(
            granted = values["grant"]?.let { it == "0" },
            authTimeoutMs = values["authtime"]?.toLongOrNull(),
            launched = values["launched"] == "1",
        )
    }

    const val DEFAULT_AUTH_TIMEOUT_MS = 7L * 24 * 60 * 60 * 1000
}
