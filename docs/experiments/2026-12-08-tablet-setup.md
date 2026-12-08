# 2026-12-08: test device moves to the tablet

* Model: Sonnet 5.5. About 07:20 to 07:30 IST. Nothing pushed, nothing committed. Tablet not rebooted. A55 not touched.
* Base `main` `e5f2b7a`; revert tag `pre-tablet-setup-2026-12-08`. Undo on the tablet: `adb -s R52X708AEHK uninstall app.clipsync.android`.

## Do these on the tablet (needed before the hub checks)

1. Tailscale is **not installed**: install it from Play Store, open it, sign in with the same account, switch it on.
2. Open clipsync, tap **Set up the built-in helper**, follow the wizard (allow notifications).
3. At the pairing page tap **Start pairing**. In Developer options > Wireless debugging tap **Pair device with pairing
   code** and keep that window open. Pull down the notification shade and type the 6 digits into the
   **clipsync pairing** notification (field "6-digit pairing code").
4. Recommended: Developer options > turn on **Disable adb authorisation timeout** (now 7 days).
   Add clipsync to Battery > Background usage limits > Never sleeping apps.

## The tablet

| Item | Value |
|---|---|
| Serial / model | `R52X708AEHK`, SM-X616B |
| Android / One UI | 16 (API 36), One UI property `80500` (8.5), build `BP4A.251205.006.X616BXXSGEZI3` |
| ABI / RAM | arm64-v8a / 7,613,916 kB |
| Telephony | yes (`telephony.data` feature); SIM absent, so no mobile data now. Wi-Fi 192.168.1.6 |
| Before the run | Shizuku installed (server not running); no clipsync, no Tailscale |
| USB | current and persisted `sec_charging,adb`; no screen-unlocked function seen |
| Users | 0, a second user (10), Secure Folder (150). clipsync installed for user 0 only |
| Wireless debugging / auth timeout | on / 604800000 ms (7 days) |

## Setup

| Step | Result |
|---|---|
| `assembleDebug testDebugUnitTest` (clean) | 125 tests, 0 failures, 0 errors, 2 skipped; APK 27,022,575 bytes |
| `adb install --user 0` | Success |
| `phone_configure.py phone-box.toml --fallback-config member-laptop.toml --device-id tablet` | sent; box first, laptop second |
| `WRITE_SECURE_SETTINGS` | granted |
| `deviceidle whitelist +app.clipsync.android` | added; standby bucket then 5 (exempted). The A55's bucket is not recorded and the A55 was not read, so none was forced |
| Receivers | `BootReceiver` answers `BOOT_COMPLETED` and `MY_PACKAGE_REPLACED` |
| Helper mode | came up as **Shizuku** (config saved before first start looks like an existing install); switched to built-in |
| `POST_NOTIFICATIONS` | not granted (the wizard asks) |

## Checks without the hub

The helper was started **over USB adb**, not by the app's own pairing (not paired yet). Dry run on during the clips,
off afterwards.

| Check | Result |
|---|---|
| Helper | uid shell, PPID 1, pid 30319; state Running |
| Test copy (`DebugClipActivity`, not a real app) | read by the helper; "dry run, not sent", 24 bytes. Logged twice per copy |
| Force-stop and reopen (once) | same single helper reattached; Running; copy afterwards read |
| Box hub from the tablet | **unreachable** (ping 0/2, TCP 48765 timeout) |

**Not run (blocked on Tailscale):** text tablet to laptop, text laptop to tablet, PNG laptop to tablet, recovery with
hub traffic. **Not tested:** pairing, app-launched helper, adbd restart on unlock / plug / tethering, Wi-Fi switch, boot.

## Differences from the A55

| | A55 | Tablet |
|---|---|---|
| Android / One UI | 17 (API 37), `90000` | 16 (API 36), `80500` |
| adb authorisation timeout | disabled | 7 days |
| Mobile data | yes | modem present, no SIM |
| Tailscale | installed | missing |

Do not assume these A55 results hold here: adbd restart and relaunch times (B48), cable replug and tethering,
Wireless-debugging-without-Wi-Fi and the clipboard permission research (seen on Android 17), image and real-app copy
checks, anything with mobile data.

## Left on the tablet

* Helper running (started over USB; it will not relaunch itself until paired). Home screen shown.
* Clipboard and its history: `CLIPSYNC-TEST-tab-local1`, `CLIPSYNC-TEST-tab-local2`. Shell cannot delete them:
  remove them in the keyboard's clipboard panel.
* The tablet's main logcat buffer was cleared once before the helper checks.

## Done / to do / bugs

* Done: identify, install, configure, grant, whitelist, receivers, local helper checks.
* To do: the steps at the top, then the three hub checks and force-stop recovery.
* Bugs: no new ID. Observation: the debug config path leaves a fresh install in Shizuku mode. B47, B49 open.

## Second pass, about 07:42 IST: hub checks (supersedes "blocked", "not run" and "to do" above)

Tailscale installed and signed in (tablet 100.69.17.117; box TCP 48765 reachable). Paired in the wizard at 07:41:45
(`Success`), state Running, no warnings. Laptop daemon's send to `phone` (the A55) was off for the run, then on again.

| Check | Result |
|---|---|
| Tablet to laptop, text (27 bytes, debug clip, not a real app) | laptop clipboard matched |
| Laptop to tablet, text (27 bytes) | received, clipboard set |
| Laptop to tablet, PNG (9332 bytes) | received, set as `image/png`; helper read back 9332 bytes |
| Force-stop and reopen | same helper (pid 30319) reattached; Running |
| `pkill` of the helper | `HELPER_DIED`, relaunched by the app over Wireless debugging, attached about 3 s later; one helper (pid 12231) |
| After recovery, text both ways | passed |

* The A55 was online in the group, so the two tablet-sent strings reached its clipboard.
* Delete: `CLIPSYNC-TEST-tab-to-laptop`, `-laptop-to-tab`, `-after-recovery-l2t`, `-after-recovery-t2l`, `-tab-local1`,
  `-tab-local2` and the noise PNG, in the tablet, laptop and (the two tablet-sent) A55 clipboard histories.
* The roster shows the tablet's name and kind as "Phone" (id `tablet`).
* Still untested: adbd restart on unlock / plug / tethering, Wi-Fi switch, reboot, real-app copy.
