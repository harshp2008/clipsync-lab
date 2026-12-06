# Helper launch fix (B45), wizard resume, B44 (CC-clipsync-helper-launch-fix)

* Date: 2026-12-06, about 13:10 to 13:50 IST. Phone checks 13:28 to 13:35 IST.
* Model: Sonnet 5.5 (`claude-sonnet-5-5`), effort medium, as asked.
* Branch: `feat/embedded-helper` (continued), base `9418488`. **Nothing pushed, nothing merged.**
* Commits: `1010021` (launch fix, wizard resume, B44), `1e87359` (B46), plus the records commit.
* Laptop: JDK 21, `ANDROID_HOME=~/Android/Sdk`. Phone: Galaxy A55, serial `RZCX809Y0FT`, Android 16,
  USB adb for observing only; the launch itself ran over the app's own Wireless debugging.
* Python: no Python file changed, so the Python suites were **not** re-run (last counts: embedded-helper record).

## Root cause (B45)

The launch command started with the slow `pm grant`, and the app closed the adb connection about
0.3 s after adbd accepted the command (logcat "WIFI TLS disconnect" 0.27 s after "adbd service
requested"). adbd kills the shell when the connection closes, so `app_process` never started:
state Starting -> Died every about 11 s. Evidence is chat Claude's USB repro (hang up at 0.05 s or
0.12 s = no helper; wait for the end = helper starts); this run did not repeat it.
Note: the shell reader in the code already read until CLSE; I did not find in the code *why* the
connection closed at 0.27 s and could not reproduce the old build (not reinstalled, as asked). The
fix therefore removes the dependence on it in three ways (order, explicit wait with a deadline and a
`launched=1` check, no pkill of a launching helper). If the hang-up still happens, Diagnostics now
records the redacted output and the reason.

## What changed

| Item | Change |
|---|---|
| Launch client | `AdbConnection.shellWithin(cmd, timeoutMs)` keeps the link open until EOF or 15 s; `HelperLauncher.launch` fails with a clear message and redacted output if `launched=1` is missing (new `LaunchError.LAUNCH_NOT_CONFIRMED`) |
| Order | Launch, `echo launched=1`, then `pm grant`, `grant=`, `authtime=`, `tlsport=` (markers kept) |
| Retry loop | `pkill` only when no helper attached for more than 10 s (`HelperManager`, `killOld`); never for a helper still starting or attached or just launched. Back-off kept |
| State machine | Dead or failed helper of a paired phone: `Starting` + failure + retry (state `Died` is no longer produced). `NeedsPairing` only for an unpaired phone or `NOT_AUTHORIZED` |
| B44 | Shizuku mode: state reset to `NotSetUp`, diagnostics say "not used (old Shizuku app mode)" |
| Wizard | `WizardStep`/`WizardResume` (pure): opens at the first step not actually done, live checks for notifications, developer options, USB debugging, Wi-Fi, paired, helper running; saved step only for pages without a requirement; "Re-run setup" starts at the welcome page |
| Main screen | Plain text "Helper running"; no set-up button when running; "Re-run setup", "Restart helper", "Diagnostics" under a Settings label. No colour or layout work |
| B46 (found live) | After force-stop and reopen a second helper was launched before the surviving one re-attached. `step()` now waits out the 3 s first look when paired and unattached |

## Tests

| Run | Result |
|---|---|
| Before (embedded-helper record) | 94 tests: 92 passed, 2 skipped |
| After, `clean assembleDebug assembleRelease testDebugUnitTest` (final, at `1e87359`) | **107 tests: 105 passed, 0 failed, 2 skipped** (same 2 skips as before) |
| New | `LaunchShellTest` 3 (slow output with no early hang-up; no `launched=1` fails with redacted output; never-ending shell times out in under 2.5 s), `WizardResumeTest` 8 (kill at each of the 9 steps resumes at the first step not done, fresh install, requirement no longer met, skipped battery, main-screen text), `HelperMachineTest` +1, `LauncherAndDiagnosticsTest` +1 (order, markers, pkill only when asked). Existing machine and launcher tests updated for `Starting` and the new order |
| Sizes | debug 27,006,191 bytes, release unsigned 21,657,104 bytes (was 26,989,807 / 21,640,720) |

Limit of the "early hang-up" test: a fake adbd cannot kill a shell, so (a) proves the client never
hangs up before the stream ends (each `WRTE` is acknowledged, the client link is still open at the
end), not that adbd would have killed it. The USB repro is a documented manual check (design 3.7).

## Live on the phone (app installed over the existing one, same key, data kept)

| Check | Result |
|---|---|
| Install over the old build | The replaced helper exited, the app started a new one itself (state Running, 13:28:56) |
| `pkill -f '^clipsync-helper'`, no USB shell help | 13:29:10 "helper gone" -> Starting (HELPER_DIED) -> 13:29:12 attached -> Running: **back in about 3 s over Wireless debugging** |
| No Died loop | No state change for the following 2 min 20 s; one helper (PPID 1, uid shell) |
| Main screen | Texts: "Helper running", then "Settings", "Re-run setup", "Restart helper", "Diagnostics". No set-up or start button; wizard did not appear |
| `am force-stop`, reopen | Surviving helper re-attached, Running, wizard not shown. First try showed **two helpers** (B46); fixed, re-tested after kill-all: one helper after the kill and after a second force-stop |
| Phone to laptop (phone unlocked, awake) | Typed a short probe string in an unsaved field of the app and copied it: log "phone clip taken: text/plain, 12 bytes"; the laptop clipboard held the string seconds later |

Not changed on the phone: no setting, no `logcat -c`, Shizuku switch untouched. The laptop daemon and
the box were not touched. The probe string is still in the laptop clipboard (harmless).

## Bugs

B45 fixed (code, phone), B44 fixed, B46 found and fixed. Open unchanged: B41.

## Not verified

* The old build was not re-run, so "the connection closed at 0.27 s" is taken from chat Claude's logcat; the USB hang-up repro was not repeated.
* Wizard on screen and resume after a real kill at each step: logic tested (pure), screens not driven on the phone. A fresh pairing, reboot, new Wi-Fi network, "Never sleeping apps": not run.
* A TLS close right after the handshake still counts as NOT_AUTHORIZED (sends the phone to NeedsPairing); a transient close from adbd would do the same. Not changed because the existing test treats it as a refusal; worth a decision.
* `pm grant` result on this phone was not read (permission was already held); `grant=` parsing is tested only on text.
* Python suites not re-run (no Python change).

## Revert

`git revert 1e87359 1010021` (or `git reset --hard 9418488` on this unpushed branch). Phone: install the previous APK with `adb install -r`; no phone setting was changed.

## Done / to do

Done: B45, B44, B46 fixes, wizard resume logic, main-screen text, tests, live checks above, records.
To do: Harsh's needs-list (wizard on screen, fresh pairing, reboot, new network); decide the NOT_AUTHORIZED-on-close mapping; R8; UI work (later prompt); B41.
