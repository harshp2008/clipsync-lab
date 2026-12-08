# 2026-12-08: background clipboard reads without the helper; relaunch without Wi-Fi

* Model: Sonnet 5.5, effort medium. About 00:45 to 01:05 IST. Research only, no app change. Nothing pushed.
* Revert tag `pre-clipboard-access-research-2026-12-08` (on `e5f2b7a`).
* Phone: A55 `RZCX809Y0FT`, Android 17 (API 37), One UI property `90000`, over USB. Not rebooted. `dumpsys adb` not run.
* Test code: a throwaway debug APK, `app.clipsync.android.probe`, built in a `/tmp/w11c-sandbox` copy and installed
  beside the app. Reinstalling the real app would have made the helper exit. Probe and sandbox removed afterwards.
  The helper kept pid 32364 for the whole run.

## Result

* **No grant gives the app background reads.** The helper stays the only no-tap path tried here that needs no overlay.
* **Wireless debugging cannot be turned on without a Wi-Fi connection**, also with the phone's own hotspot on.
  So the app cannot relaunch the helper off Wi-Fi this way.
* **A focused window reads fine with no helper:** activity, Quick Settings tile, notification action, 1x1 overlay.

## Already considered before this run (not repeated)

`docs/research/android-seamless-clipboard.md`: shell helper (a1, chosen), `READ_LOGS` + overlay (a2, kept as
fallback, untested), app-op (a3, inferred no), `pm grant` (a4, expected to fail), Shizuku (b), custom keyboard (c),
accessibility (d1), transparent activity (d2), Phone Link (e), other apps (f). `docs/design/embedded-helper.md`: own
adb client over Wireless debugging; Wi-Fi needed for relaunch (read from AOSP, now seen on the phone).
`2026-12-07-helper-survives-adbd.md`: no launch method survives an adbd restart. This run settles a3 and a4.

## Who may read (Android's rule)

From AOSP `ClipboardService.java` on `refs/heads/main` (**not** an Android 17 tag; Samsung's build was not read):
a read passes if the package holds `READ_CLIPBOARD_IN_BACKGROUND`, **or** is the default keyboard, **or** the uid has
focus (also: content-capture, augmented-autofill, virtual-device owner, which are system roles). Then the
`READ_CLIPBOARD` app-op must be exactly "allowed". A locked device returns null. Change listeners get the same check.

On the phone (verified):

| Check | Result |
|---|---|
| `READ_CLIPBOARD_IN_BACKGROUND` protection level | `signature\|role` |
| Shell package holds it | yes |
| `pm grant` to the probe (declares it) and to the real app | refused: `SecurityException ... is managed by role` |
| background read, no grants | null; log `Denying clipboard access ... not in focus` |
| background read, `READ_CLIPBOARD` allow (package and uid) | null, same log line |
| 1x1 overlay, no `SYSTEM_ALERT_WINDOW` | `BadTokenException` |
| 1x1 overlay, `SYSTEM_ALERT_WINDOW` allowed, WhatsApp in front | **read the test string** on window focus |
| same, `READ_CLIPBOARD` ignore | null |
| activity: `onCreate` / on window focus | null / **read** |
| tile: inside `TileService.onClick` / trampoline activity on focus | null / **read** |
| notification action -> activity | **read** on focus |

Trap: `appops set <pkg> READ_CLIPBOARD default` stores the mode "default", which this service treats as **denied**
(silently). Undo with `appops reset <pkg>`, not with `default`.

Not tested: adding a role holder; reading while locked; images through the focus path.

## Relaunch without Wi-Fi

Mobile data on, cellular network up, probe holding `WRITE_SECURE_SETTINGS`.

| State | App writes `adb_wifi_enabled=1` | adbd | Loopback |
|---|---|---|---|
| Wi-Fi on (baseline) | ok | TLS port open | probe got `STLS` on 43355 |
| Wi-Fi off after it was on | n/a | `adb wifi stopped`; setting still reads 1 | old port: `ECONNREFUSED` |
| Wi-Fi off, write 0 -> 1 (3 runs) | ok | `Not connected to any wireless network. Not enabling adbwifi.` (3/3) | no new listening port |
| Own hotspot on (`swlan0` up, Wi-Fi disabled) | ok | same message | no new listening port |

* The setting reading 1 does **not** mean the server is running. The app is not misled today: it checks Wi-Fi first.
* Wireless debugging was already off or stopped in each blocked case. The full TLS login was not attempted: there
  was no port to log in to.
* **Odd:** after `svc wifi disable`, `package=android uid=1000` turned Wi-Fi back on after about 1 to 7 s, every
  time the log was checked. Cause not found (a Samsung "Wi-Fi strength" routine reacts to it; it was not shown to
  cause it). `wifi_wakeup_enabled=0`. Runs 2 and 3 above had `wifi_on=0` when checked; in run 1 Wi-Fi was already
  enabling but had no address. The first "write succeeded, port opened" attempt was this and is discarded.

**One-time user action that would change this: none found.** It needs a Wi-Fi connection each time.

## Options, not built

| Option | No tap? | Off Wi-Fi? | After adbd restart / reboot | One-time setup | Real cost |
|---|---|---|---|---|---|
| Send tile (exists: `SendTileService`) | one tap | yes | unaffected (no adb involved) | add the tile | manual, unlocked only |
| "Send clipboard now" notification action | one tap | yes | unaffected | none beyond notifications | `PendingIntent.getActivity` to `TrampolineActivity` SEND; it holds focus until the hub answers |
| Overlay read + `READ_LOGS` trigger (a2) | mostly | yes | grants should persist (assumed) | two adb grants | trigger **untested**; Android 13+ log-access dialog (assumed); steals focus for a moment on each copy |
| Overlay read + accessibility trigger | mostly | yes | persists (assumed) | enable accessibility (restricted setting for sideloaded apps) | **untested**; guessing "a copy happened" from UI events is fragile |
| Default keyboard | yes | yes | persists (assumed) | switch keyboard | a whole keyboard to write or fork; lose Gboard |
| `adb tcpip 5555`, connect over loopback | yes | maybe | restart: kept (assumed); reboot: lost | per boot | **untested**; restarts adbd once; adb port open on every network; our client only does the TLS login |

The real app's tile was not tapped in this run; the probe used the same mechanism.

What it means for the design: the helper cannot become optional without giving up no-tap sync. The Wi-Fi
dependency for relaunch stays. The cheap improvement is a manual send on the notification while the helper is down.

## Phone: changed and restored

* Wi-Fi: disabled several times, now on, connected to the home network.
* Wireless debugging: set 0/1 several times, now 1, server listening.
* Hotspot: on for about 1 minute through Settings, now off.
* Quick Settings: probe tile added and removed; the tile list is identical to before.
* Probe uninstalled (its grants, app-ops and notification went with it). Real app not reinstalled or changed.
* Clipboard now holds `CLIPSYNC-TEST-research-B`; `-A` and `-B` are in the histories and were synced.
* A screenshot used to read a dialog caught part of the hotspot password. The image files were deleted; the
  password is not recorded here.

## Done / to do / bugs

* Done: rule from source, grant and app-op checks, focus reads, Wi-Fi-off and hotspot checks.
* To do (decide): notification "send now" action; whether to test `adb tcpip` loopback.
* Bugs: no new product bug. B47, B49 open.
