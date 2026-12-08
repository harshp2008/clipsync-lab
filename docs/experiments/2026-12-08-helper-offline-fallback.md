# 2026-12-08: offline fallback when there is no helper

* Model: Sonnet 5.5. About 07:55 to 08:25 IST. Branch `feat/helper-offline-fallback` off `7a2aea4`. Nothing pushed.
* Revert tag `pre-helper-offline-fallback-2026-12-08`. Tablet: build that tag and `adb install -r`.
* Device: tablet `R52X708AEHK`, Android 16, no SIM (treated as Wi-Fi only). Not rebooted. A55 not used.

## Changes

* Notification action **Send clipboard now** (activity, reads on window focus); toast "Sent" or "Hub unreachable".
* After 15 s without a helper: "Paused: <reason>" + "Tap Send now to send the current clipboard." Same notification,
  alerts once, back to "clipsync running" when the helper returns. App status line shows the same reason.
  Reasons: restarting (adb restarted), restarting the helper, waiting for Wi-Fi, setup needed.
* Default device name is "Tablet" from 600 dp smallest width. The kind stays "phone" (B51).
* B50 fix: try every announced adb port, not only the first.

## Tests

Android `assembleDebug testDebugUnitTest`: **133 tests, 0 failures, 0 errors, 2 skipped** (was 125). New: 6 status,
delay, clearing, Wi-Fi return and name tests; 2 port tests. Python not run (no Python change).

## Tablet

Send and catch-up were checked against a temporary hub on the laptop (own group, throwaway secrets, file
clipboard), so test text did not reach the real group. Real config restored afterwards; temp folder removed.

| Check | Result |
|---|---|
| Send action, helper running but its sending off (debug dry run) | arrived; "Sent" |
| Send action, no helper (Shizuku mode, server not running) | "Paused: start Shizuku" at 15 s; arrived; "Sent" |
| Wi-Fi off, helper killed | stayed off; NeedsWifi after 2 s; "Paused: waiting for Wi-Fi" 15 s after the kill; status line matched |
| Send action offline | "Hub unreachable" |
| Wi-Fi on, before the fix | **no relaunch** in over 3 min (`NOT_LISTENING`) |
| Wi-Fi on, after the fix | ports `[39239, 45187]`; Running about 5 s after "Wi-Fi available"; notification cleared; catch-up delivered the offline copy |
| Roster | name "Tablet", kind "phone" |

* Android did not switch Wi-Fi back on by itself here (it did on the A55).
* **Untested:** send over mobile data; the Quick Settings tile (unchanged); images through Send; a locked tablet;
  "restarting (adb restarted)" on screen (unit tested; normal restarts take under 15 s).
* A log search during diagnosis printed a truncated adb public key of the app into the session output.

## Left behind

Tablet runs this branch's debug build, real config, helper Running, Wi-Fi on. Clipboard history on the tablet
(shell cannot delete): `CLIPSYNC-TEST-off-sendnow`, `-off-nohelper`, `-off-catchup`, `-off-catchup2`.

## Done / to do / bugs

* Done: the items above. To do: merge decision; mobile-data send. Bugs: B50 fixed; B47, B49, B51 open.
