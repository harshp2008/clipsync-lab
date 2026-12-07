# 2026-12-07/08: can the helper survive an adbd restart? (B48 follow-up)

* Model: Sonnet 5.5, effort high (no switch to Opus). Branch `fix/helper-survives-adbd` from `main` `8fa2f08`.
  Revert tag `pre-helper-survives-adbd-2026-12-07`. Nothing pushed.
* Phone: Galaxy A55 `RZCX809Y0FT`, **Android 17 (API 37)** (earlier records say 16), user build, over USB adb.
  Not rebooted. About 23:37 to 00:05.
* Tool: `scripts/probe_adbd_survival.sh`.

## Result

**No launch method survives an adbd restart.** The launch in the app is unchanged. The app now reads the
clipboard once when the helper comes back, so a copy made in the gap is synced.

## 1. The processes (read on the phone)

| | adbd | clipsync-helper | shizuku_server |
|---|---|---|---|
| pid / ppid | 6744 / 1 | 6853 / 1 | 28132 / 1 |
| process group / session | 6744 / 0 | 6853 / 6853 | 28132 / 28132 |
| cgroup (v2) | `/system/uid_0/pid_6744` | `/system/uid_0/pid_6744` | `/system/uid_0/pid_6744` |
| SELinux | `u:r:adbd:s0` | `u:r:shell:s0` | `u:r:shell:s0` |
| uid | 2000 | 2000 | 2000 |

The helper is launched over the app's own Wireless-debugging adb session, legacy `shell:` service:
`(CLASSPATH=<apk> setsid app_process /system/bin --nice-name=clipsync-helper …HelperMain </dev/null >/dev/null 2>&1 &)`.
So it was already detached by parent, session and process group. Only the cgroup is shared.

## What kills it

**Verified on the phone:**

* At each restart every process in adbd's cgroup died, all with ppid 1 and their own session and process group.
  That rules out parent death and a process-group kill of adbd.
* Android's Shell app (also uid 2000, cgroup `/system/uid_2000/pid_7723`) survived three restarts (PTP, `tcpip`,
  `usb`). So it is not a kill by uid.
* As shell: writing to `cgroup.procs` in `/sys/fs/cgroup`, `…/system`, `…/system/uid_2000`, `…/apps` and `mkdir`
  there all give `Permission denied`.
* `/system/etc/init/hw/init.usb.configfs.rc`: `sys.usb.config=none` runs `stop adbd`.

**Not verified:** `init`'s own log line for the kill (kernel log, not readable by shell). That `init` kills the
service's cgroup when adbd stops or exits is Android's documented design; everything observed fits it.

## 2. Triggers

"Dummies" = the 7 detached methods below, which behaved the same in every row. One run per row.

| trigger | adbd restarts | helper | dummies | Shizuku server |
|---|---|---|---|---|
| USB charging → MTP | yes | died | all died | died |
| USB MTP → charging | yes | died | all died | died |
| USB charging → PTP | yes | died | all died | died |
| USB PTP → charging | yes | died | not running | not running |
| `adb tcpip 5555` | yes | died | all died | died |
| `adb usb` | yes | died | all died | died |
| Wireless debugging off | no | alive | alive | alive |
| Wireless debugging on | no | alive | alive | alive |
| Wi-Fi off | no | alive | alive | alive |
| Wi-Fi on | no | alive | alive | alive |
| screen off (locks) | no | alive | alive | alive |
| wake keypress (stayed dozing) | no | alive | alive | alive |

* adbd's own log: Wireless debugging off and Wi-Fi off stop only its TLS server ("adb wifi stopped"); the process
  stays. With Wi-Fi off the setting still read 1.
* Unlock: you unlocked twice (default USB = charging only) and the helper was not killed. adbd's pid was not compared.
* The helper died on **10 of 10** USB/adb restarts in the run (6 above, 4 in the catch-up tests). Shizuku died on
  **5 of 5** restarts it was running for, and did not come back by itself.
* **Not tested:** switching to another Wi-Fi network (needs its password), USB tethering `rndis` (same USB-change
  path; it would have moved the laptop onto the phone's connection; it is the one death explained in the earlier
  record), unplug/replug, USB debugging off, reboot.

## 3. Launch methods (dummy: shell `sleep` loop, uid shell)

Launched with `adb shell -x` (the legacy `shell:` service, as the app uses), the shell staying 1 s.

| method | after the launch shell ends | on adbd restart | cgroup before → after |
|---|---|---|---|
| plain `&` | **dead** | n/a | n/a |
| double fork, no `setsid` | **dead** | n/a | n/a |
| `nohup` (held the stream past 15 s) | alive | died 5/5 | adbd's → gone |
| `setsid` | alive | died 5/5 | adbd's → gone |
| double fork + `setsid` (the app's form) | alive | died 5/5 | adbd's → gone |
| `setsid` + `nohup` + ignore HUP/INT/TERM | alive | died 5/5 | adbd's → gone |
| try to move cgroup first | alive | died 5/5 | adbd's (move refused) → gone |
| `exec:` service (`adb exec-out`) | alive | died 5/5 | adbd's → gone |
| pty shell (`adb shell -tt`) | alive | died 5/5 | adbd's → gone |

* A first attempt without the 1 s pause lost nearly every dummy at launch: the shell must outlive the detach.
* `app_process` options do not choose a cgroup; the real helper is an `app_process` and dies like the rest.
* The dummies went over USB adb, not the app's TLS session. Both are children of adbd; the real helper, launched
  over TLS, was in the same cgroup.

## 4. Catch-up read

* `IClipHelper.readCurrent` (helper version 4), `SyncState.onCatchUp`, used by both helper paths.
* Sends only if the clip differs from the last value seen or written. With nothing known (app start) it only notes
  the value, so an old clip never overwrites the other devices.
* While locked, Android returns an empty clipboard even to the helper (a known limit, handbook 09; seen again
  here). So an attach while locked reads at the next unlock (`CatchUpGate`). The first build of that listener was
  "not exported" and never got the unlock broadcast (SystemUI sends it under its own uid); fixed and re-tested.

On the phone with the new build (test strings, compared on the laptop's clipboard):

| case | result |
|---|---|
| copy while the helper was down about 16 s (Wi-Fi off + USB restart) | reached the laptop on reattach |
| two restarts, nothing copied | "nothing new" both times |
| live copy, then its echo | sent once |
| copy while locked with the helper restarting, then unlock | reached the laptop at the unlock |
| Shizuku mode: attach, then a copy | "nothing new", then sent |

Recovery (died → attached/Running), Wi-Fi on: about 3 s in 7 of 8 restarts, 7 s in one. Android re-registers
Wireless debugging about 2 s after adbd starts, so a shorter first retry would gain little.

Kotlin `clean assembleDebug testDebugUnitTest`: **124 tests, 122 passed, 2 skipped, 0 failed** (11 new: 8
`SyncStateTest`, 3 `CatchUpGateTest`). No Python change; the Python suite was not run.

## What the app should do instead

* **Recover and catch up** (done).
* **Warn per trigger** (not built):
  * USB mode switches on unlock: in setup and diagnostics, ask for Default USB configuration = "Charging phone only".
  * Wi-Fi off or untrusted network: a running helper survives, but after a death it cannot restart. The
    notification already says "waiting for Wi-Fi".
  * `adb tcpip` / `adb usb` from a computer: developer actions; recovery is enough.
  * Screen lock, Wireless debugging toggles: nothing to warn about.

## Limits of the catch-up

* Only the last copy of a gap is synced.
* A clip arriving from another device during the gap is written to the phone and replaces the gap copy.
* A copy made while the **app** process was dead is not caught up (nothing known after a restart).
* A caught-up clip is stamped when it is read, not when it was copied.

## Done / to do / bugs

* Done: process map, triggers, 9 launch methods, catch-up read with tests, Shizuku comparison.
* To do: the USB-setting hint; Wi-Fi network switch; real-app copy, phone reboot, laptop reboot (from before).
* Bugs: **B48** cause confirmed (adbd restart kills adbd's cgroup), cannot be prevented from shell with the methods
  tried, mitigated by recovery + catch-up. The 18 older unexplained deaths fit this but cannot be proven. B47, B49 open.
* Phone left: this branch's debug build, built-in helper Running, Shizuku server stopped (one was already running
  at the start), USB charging only, Wi-Fi and Wireless debugging on. Test strings `CLIPSYNC-TEST-*` are in the
  clipboard histories.
