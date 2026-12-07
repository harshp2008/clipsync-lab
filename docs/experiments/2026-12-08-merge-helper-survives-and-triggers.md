# 2026-12-08: merge `fix/helper-survives-adbd`; the remaining triggers

* Model: Sonnet 5.5, effort medium. About 00:15 to 00:40 IST. Nothing pushed.
* `main` `8fa2f08` + `fix/helper-survives-adbd` `e3464b7` = merge commit `2740fa3`.
  Revert tag `pre-merge-helper-survives-2026-12-08`; to undo: `git revert -m 1 2740fa3`.

## Unlock receiver

It is exported and did **not** check the action; it relied on the registration filter. Fixed (`e3464b7`):
`CatchUpGate.onBroadcast` acts only on `android.intent.action.USER_PRESENT`; any other action does nothing and
leaves the pending read in place. New test with five other actions (including none). On the A55,
`am broadcast -a android.intent.action.USER_PRESENT` from shell is refused (`SecurityException`).
The real unlock was not repeated with this build (the check passes the same action as before; unit tested).

## Tests on the merged tree (laptop daemon running)

| Suite | Result |
|---|---|
| Python 3.12.3, three runs | 636 passed each |
| Python 3.13.17 (websockets 15.0.1, no Pillow), three runs | 630 passed, 6 skipped each |
| Android `clean assembleDebug testDebugUnitTest` | 125 tests, 123 passed, 2 skipped, 0 failed |

The 3.13 venv is left in `/tmp/w11c-sandbox.mjclnf`: the command guard refused both removing and moving it.

## Triggers (A55, built-in helper, merged build, unlocked)

| trigger | adbd restarted | helper died | back after | Wireless debugging | catch-up / sync |
|---|---|---|---|---|---|
| cable unplugged 57 s, replugged | no (same pid) | no (same pid) | n/a | stayed on | no catch-up needed; a copy afterwards reached the laptop |
| USB tethering on (`svc usb setFunctions rndis`) | yes | yes | 3.1 s | stayed on | copy made in the gap read on reattach, reached the laptop |
| USB tethering off (`svc usb setFunctions`) | yes | yes | 2.9 s | stayed on | same |
| switching Wi-Fi network | **untested** | | | | |

* One run each. Nothing was copied while the cable was out.
* With tethering on, the laptop's default route moved to the phone's USB link until it was turned off.

## Wi-Fi network switch: why untested, and how to test

No other saved network was in range, and a hotspot on the laptop would drop the laptop's own Wi-Fi.
To test: turn on a hotspot on **another** device; join it on the A55 (Settings, Wi-Fi), open Developer options,
Wireless debugging, and choose "Always allow on this network" if asked; go back to the home network. Then, phone
on USB, switch to the hotspot and back while noting adbd's and the helper's pids and the Wireless debugging value.
To test recovery there, kill the helper while on the hotspot (`adb shell 'pkill -f "^clipsync-helper"'`).

## Test strings

Shell cannot delete clipboard history (`cmd clipboard` is not implemented; Samsung's `semclipboard` has no shell
command; Gboard's history is private to Gboard). **Harsh:** delete `CLIPSYNC-TEST-*` in the keyboard's clipboard
panel and in the laptop's clipboard history.

`dumpsys adb` was not run.

## Done / to do / bugs

* Done: receiver check, merge, suites, cable and tethering, B48 closed.
* To do: Wi-Fi switch test; hint for Default USB configuration "Charging phone only"; real-app copy, phone reboot,
  laptop reboot.
* Bugs: **B48 closed** (cause known, mitigated, not preventable). B47, B49 open.
