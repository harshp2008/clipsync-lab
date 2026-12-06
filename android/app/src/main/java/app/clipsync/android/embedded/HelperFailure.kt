package app.clipsync.android.embedded

/** The one button a failure card shows. */
enum class FixAction(val label: String) {
    OPEN_ABOUT_PHONE("Open About phone"),
    OPEN_DEVELOPER_OPTIONS("Open Developer options"),
    OPEN_WIRELESS_DEBUGGING("Open Wireless debugging"),
    OPEN_WIFI_SETTINGS("Open Wi-Fi settings"),
    PAIR_AGAIN("Pair again"),
    RETRY("Try again"),
    OPEN_BATTERY_SETTINGS("Open battery settings"),
    OPEN_NOTIFICATION_SETTINGS("Open notification settings"),
    COPY_DIAGNOSTICS("Copy diagnostics"),
}

/**
 * Every failure the user can meet, in plain words: what happened, why it matters, one action.
 * Wording uses the names on the Galaxy A55 (en-GB One UI 8). Tested: every entry has all three.
 */
enum class HelperFailure(val sentence: String, val why: String, val action: FixAction) {
    UNSUPPORTED(
        "This phone runs Android 10 or older, which has no Wireless debugging.",
        "The built-in helper needs Wireless debugging. Use the Shizuku app or the Send/Get clip tiles instead.",
        FixAction.COPY_DIAGNOSTICS,
    ),
    DEVELOPER_OPTIONS_OFF(
        "Developer options or USB debugging is off.",
        "Android only runs adb (and so the helper) while both are on. Turning either off stops the helper.",
        FixAction.OPEN_DEVELOPER_OPTIONS,
    ),
    WIFI_OFF(
        "Wi-Fi is off or not connected.",
        "Wireless debugging only works on Wi-Fi. Mobile data or a hotspot from this phone does not count.",
        FixAction.OPEN_WIFI_SETTINGS,
    ),
    NO_WIFI(
        "No Wi-Fi yet, so the helper cannot start. It starts by itself when Wi-Fi connects.",
        "After a reboot without Wi-Fi, phone to laptop stays paused until Wi-Fi is back. Laptop to phone still works.",
        FixAction.OPEN_WIFI_SETTINGS,
    ),
    WIRELESS_DEBUGGING_OFF(
        "Wireless debugging is off.",
        "clipsync starts its helper through Wireless debugging. Turn it on in Developer options.",
        FixAction.OPEN_WIRELESS_DEBUGGING,
    ),
    NETWORK_NOT_TRUSTED(
        "Android wants you to allow Wireless debugging on this Wi-Fi network.",
        "Android asks once per network. Tap Allow and tick \"Always allow on this network\", or clipsync cannot switch it on by itself here.",
        FixAction.OPEN_WIRELESS_DEBUGGING,
    ),
    WIRELESS_DEBUGGING_UNREACHABLE(
        "Wireless debugging is on but clipsync cannot find it yet.",
        "The port changes every time it is switched on. clipsync keeps looking; if this stays, switch Wireless debugging off and on.",
        FixAction.RETRY,
    ),
    WRONG_CODE(
        "That pairing code was wrong or has expired.",
        "Each code works once, only while the \"Pair device with pairing code\" window is open. Open it again and type the new code.",
        FixAction.PAIR_AGAIN,
    ),
    PAIRING_TIMEOUT(
        "Pairing took too long and was stopped.",
        "No code arrived within 5 minutes. Start pairing again and keep the pairing window open while you type the code.",
        FixAction.PAIR_AGAIN,
    ),
    PAIRING_NOT_FOUND(
        "clipsync cannot see the pairing window.",
        "Open Wireless debugging, tap \"Pair device with pairing code\" and leave that window open, then type the code in clipsync's notification.",
        FixAction.OPEN_WIRELESS_DEBUGGING,
    ),
    ADBD_REFUSED(
        "Android's adb refused the connection.",
        "clipsync tries again by itself. If it keeps failing, switch Wireless debugging off and on, or copy the diagnostics.",
        FixAction.RETRY,
    ),
    AUTH_REVOKED(
        "This phone no longer trusts clipsync's adb key.",
        "Android forgets paired devices that were not used for 7 days, or when you revoke debugging authorisations. Pair once more.",
        FixAction.PAIR_AGAIN,
    ),
    HELPER_DIED(
        "The clipsync helper stopped.",
        "Phone to laptop is paused until it runs again. clipsync restarts it by itself, waiting a little longer each time.",
        FixAction.RETRY,
    ),
    SECURE_SETTINGS_MISSING(
        "clipsync is not allowed to switch Wireless debugging on by itself.",
        "Without this, you must switch Wireless debugging on by hand after every reboot or Wi-Fi change. Pairing again grants it.",
        FixAction.PAIR_AGAIN,
    ),
    BATTERY_OPTIMIZED(
        "Battery optimisation may stop clipsync in the background.",
        "A stopped app cannot restart the helper or receive clips. Set clipsync's battery use to Unrestricted and add it to Never sleeping apps.",
        FixAction.OPEN_BATTERY_SETTINGS,
    ),
    NOTIFICATIONS_DENIED(
        "Notifications for clipsync are off.",
        "The pairing code is typed into a clipsync notification, and the status notification tells you when sync is paused.",
        FixAction.OPEN_NOTIFICATION_SETTINGS,
    ),
    AUTH_TIMEOUT_ON(
        "Android will forget clipsync's pairing after 7 days without use.",
        "Turn on \"Disable adb authorisation timeout\" in Developer options so you never have to pair again. clipsync also reconnects daily to keep it fresh.",
        FixAction.OPEN_DEVELOPER_OPTIONS,
    ),
}
