# 2026-12-07: B48, why the helper dies

* Model: Sonnet, effort low. Base `48a4feb`, branch `main`, not pushed. Revert tag `pre-b48-2026-12-07`.
* Phone read only (logcat, app prefs history/errors, batterystats, dumpsys usb/activity). Nothing installed,
  stopped, rebooted or changed on it.

## Count

The error list holds 20 lines: **19 `helper died`** and 1 `helper did not attach` (12-06 22:55:35). The list is
capped at 20, so older entries are gone (including the 12-06 13:29 `pkill` test).

## Classification

**Explained by logs: 1. Unexplained: 18.**

* 12-07 10:21:46, explained. System log: keyguard dismissed 10:21:46.414, USB functions set to `rndis` (the
  phone's unlocked default is USB tethering), adbd auth socket refused 10:21:46.549, helper gone the same second.
  Reading: the USB change restarted adbd, which killed the helper it had started. No signal or exit status logged.
* The other 18: logcat no longer reaches back (system from 12-07 09:51, main from 10:32). No exit reason.
  None matches a recorded test, reboot (boot 12-06 15:53, before the first entry), app update or force-stop
  (`dumpsys activity exit-info` shows none between 12-06 13:33 and 12-07 10:28).

Times: 12-06 18:57:31, 18:57:54, 19:32:42, 19:36:34, 19:39:01, 19:45:09, 21:48:06, 22:06:58, 22:07:39, 22:55:06,
23:54:54; 12-07 00:05:42, 00:41:18, 00:55:32, 00:58:48, 02:04:52, 02:23:56, 03:24:48.

Just before them (batterystats): each has a screen-on, screen-off or unlock event within about 6 s. This fits the
same mechanism but does not prove it. From 12-06 18:57 to 12-07 03:25 there were 22 screen-on and 20 screen-off
events, so not every screen change killed the helper. Wi-Fi changes and Tailscale were not shown to line up.

## Change

The `helper died` line now records: exit reason unavailable, helper uptime, screen, locked, USB functions,
Wireless debugging. The store adds the time. The app is not the helper's parent, so it cannot get a signal or
exit status. No fix for the cause.

Android `clean assembleDebug testDebugUnitTest`: 113 tests, 111 passed, 2 skipped, 0 failed. Installed afterwards
at the user's request (see below); no death yet, so the new line has not been seen on a device.

## Done / to do / bugs

* Done: classification, diagnostics line, test.
* Done later: `adb install -r` at 11:00:19; helper Running 11:00:26, one `clipsync-helper`, pairing and mode kept.
* To do: after more deaths compare the `usb=` and `locked=` values. A check for the user:
  set Developer options "Default USB configuration" to no data transfer and see whether the deaths stop.
* Bugs: B48 open (likely cause shown for 1 of 19), B47 and B49 open.
