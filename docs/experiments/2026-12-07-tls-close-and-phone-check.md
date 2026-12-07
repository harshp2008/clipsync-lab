# 2026-12-07: bare TLS close is transient; phone check of the merged build

* Time: about 10:20 to 10:45 IST. Model: Sonnet, effort medium. Branch `main`, base `d1d8f23`, not pushed.
* Phone: Galaxy A55 `RZCX809Y0FT`, not rebooted. Revert tag `pre-tls-close-2026-12-07`
  (phone: build that tag and `adb install -r`).

## Fix

Before: any `SSLException` or EOF around TLS was `NOT_AUTHORIZED`, which unpaired the phone at once.
Now: only a TLS **alert** is `NOT_AUTHORIZED` (pair again at once). Anything else is `CLOSED_AFTER_TLS`: retry
after 15 s, then 45 s. The third close in a row, at least 60 s after the first, asks to pair again. A successful
connect, a new pairing or a different error resets the count. The count is in memory only.

Assumption, not verified on a device: real adbd rejects a revoked key with an alert. If it only closes, the
phone still reaches "pair again", about a minute later.

## Tests

Android `clean assembleDebug testDebugUnitTest`: **112 tests, 110 passed, 0 failed, 2 skipped** (was 107/105/2).
New: bare close is not an auth failure; TLS alert is; one close then success; three over a minute; quick repeats
wait for the minute; auth failure still asks at once (one old test replaced by the first two).
Python was not re-run (no Python change).

## Phone

| Check | Result |
|---|---|
| `adb install -r` | Success; pairing and settings kept; old helper exited, new one Running in about 5 s |
| Built-in helper | Running, one `clipsync-helper` |
| Phone to laptop, text (28 bytes) | Laptop clipboard matched. The phone clip was set by `DebugClipActivity`, not by a real app |
| Laptop to phone, text (28 bytes) | Received, clipboard set |
| Laptop to phone, PNG (1862 bytes) | Received, clipboard set as `image/png`; the helper read back the same size |
| Force-stop and reopen, three times | Same single helper each time; state Running |
| Shizuku fallback | Server was stopped; started over adb, permission already granted. Helper ran and read a test copy (dry run, nothing sent). On-screen switch: built-in, Shizuku, built-in, each read a test copy. Hub delivery in Shizuku mode not tested |

Tailscale was offline on the phone at first (the phone's only hub address is the box); Harsh connected it.
Left as: built-in helper, dry run off, Shizuku server stopped. The phone clipboard holds test content.

## Found

* B48: the diagnostics history has about 20 "helper died" entries since 2026-12-06 18:57. Each one seen recovered
  by itself. Cause not investigated.
* B49: on the first fallback try (Shizuku server started while the app was already running, mode switched by the
  debug activity) no Shizuku helper started until the app was restarted, and the facts still said `Running`.
  The on-screen switch with the server already up worked.
* B47 (g7 flake): not looked at; no Python run.

## Done / to do / bugs

* Done: fix, tests, install, checks above.
* To do: real-app copy on the phone; phone reboot; laptop reboot test.
* Bugs: B47 open, B48 open, B49 open (low).
