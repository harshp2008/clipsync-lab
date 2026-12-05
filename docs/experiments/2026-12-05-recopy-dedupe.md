# Run record: re-copy dedupe (2026-12-05)

| Field | Value |
|---|---|
| Date | 2026-12-05 (+05:30) |
| Time | Start not recorded; first timestamped action 16:43, tests finished 17:04, record written about 17:05; phone pass 19:11 to 19:21 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort high |
| Prompt | CC-clipsync-recopy-dedupe |
| Branch | `feat/recopy-dedupe` from `feat/phone-verify-b17` @ `75d9321`. Not merged, not pushed |
| Env A | Python 3.12.3, websockets 10.4, cryptography 41.0.7, Pillow 10.2.0, pytest 7.4.4 |
| Env B | Python 3.13.17, websockets 15.0.1, cryptography 43.0.0, pytest 9.2.0, **no Pillow**, `PYTHONPATH` unset (venv `/tmp/w11c-sandbox.yhLvNh/venv313`, still there) |
| Other | xclip 0.13, Nautilus 46.4, OpenJDK 21.0.13 |
| Phone | `RZCX809Y0FT` (SM-A556E). Not on USB in the first pass; **checks a to f PASSED in a second pass, 19:11 to 19:21** |

## Real phone check: PASS, a to f (second pass, 19:11 to 19:21)

Phone on USB, Shizuku and the clipsync helper running, phone connected to the hub over
Wi-Fi. Harsh's own daemon (old code, started 14:32) was still running; with his permission
it was stopped with SIGINT (the same signal as Ctrl+C). The new daemon ran from this branch
(code `01c5845`) with `phone-test.toml`, on the real GNOME Wayland session (`xclip` backend
through XWayland), control socket in a throwaway sandbox (mode `0600`). Copies for a to e
were made with `wl-copy`; f was Harsh's own Ctrl+C in the real Files app.

Evidence is content-free: phone logcat, daemon log, and the count of bytes the phone
**acknowledged on the TCP connection** (`ss -ti`). The count is needed because the phone
drops a value equal to the one it last held without logging anything
(`SyncState.onFrame`), so silence in its log alone proves nothing for c and e.

| Check | Observed | Result |
|---|---|---|
| a) copy A | phone: `hub clip received: text/plain, 13 bytes`, `clipboard set` | PASS |
| b) copy B, then A again | phone received 23 bytes, then 13 bytes again | PASS |
| c) same item twice | 3000-byte item: first copy 3440 bytes acknowledged and received; second copy 2 bytes (keepalive), daemon and phone logs empty | PASS |
| d) `ignore-next` then set | daemon `ignore-next armed`, `clipboard change not sent: ignore-next`; nothing on the phone; the next copy (41 bytes) arrived | PASS |
| e) `send` when equal | `send` exit 0, daemon `send requested: sent`, 3507 bytes acknowledged; the phone logged nothing, as `SyncState` drops an equal value | PASS (sent; no visible effect on the phone, B25) |
| e2) `send` of an ignored item | ignored 5000-byte item: 0 bytes; then `send`: 5551 bytes, `hub clip received: text/plain, 5000 bytes` | PASS |
| f) Ctrl+C on two files in Files | clipboard offered `x-special/gnome-copied-files`; 16 bytes in 235 s (keepalives), daemon and phone logs empty; `send` exit 3; no file name in the daemon log | PASS |

An idle 4 s gave 0 bytes. The daemon log had no warning or error and none of the test
strings. A correction to the first version of this record: it said to look for
`hub clip received` for check e; that line does not appear for an equal value.

State afterwards: test daemon stopped; **Harsh's daemon not restarted**; laptop clipboard
overwritten and then cleared; the phone clipboard holds the last test item (5000 `g`);
test items may be in clipboard histories; adb server stopped (it was not running before).
The APK was not reinstalled and the phone log was not cleared.

### First pass: NOT RUN

At 16:43 to 17:04 `adb devices` was empty and `lsusb` showed no Samsung device, so nothing
reached the phone.

### Laptop-side substitute (not a phone check)

The same six checks, with a real hub process and a real daemon process using real `xclip`,
a real Nautilus, and a Python mesh member in place of the phone, all inside a private
virtual X server (`xvfb-run`), private D-Bus and throwaway HOME. The real clipboard and
the running daemon were not involved.

| Check | Observed by the Python member | Result |
|---|---|---|
| a | `text-A` | PASS |
| b | `text-B`, then `text-A` | PASS |
| c | nothing | PASS |
| d | paste: nothing; next copy `text-C` arrived | PASS |
| d, window | set 3.6 s after `ignore-next`: arrived | PASS |
| e | the current item again | PASS |
| f | Ctrl+C on two files in Nautilus: nothing; `x-special/gnome-copied-files` was on offer; `send` exit 3; no file name and no backend error in the daemon log | PASS |

Also seen there: `send` on an empty clipboard exit 3; no daemon exit 2; socket mode
`0600`; socket removed on stop; none of the test strings, the token or the key in the
daemon log. Round trips: socket 4.8 to 9.6 ms; whole command 41 to 47 ms with
`python3 -m clipsync.cli`, 110 to 124 ms with `python3 -m clipsync.daemon`.

## What was done

* `repeat_suppression = "exact" | "memory" | "off"`, plus `ignore_next_window` (3.0) and
  `memory_size` (1000). The engine now keeps two hashes: what the local clipboard was last
  seen to hold (unchanged echo prevention) and the group's current value (rule 2).
* `clipsync/control.py`: unix socket (0600) and the `ignore-next` / `send` client.
  `clipsync/cli.py`: light entry point. `clipsync.daemon:main` takes the same commands.
* File-manager copies ignored in both real backends.
* Tests: `tests/test_recopy.py` (70). `tests/conftest.py` now redirects
  `XDG_RUNTIME_DIR` so tests never touch a real daemon's socket; the smoke script gives
  each daemon its own socket. Frozen acceptance tests unchanged. Wire format and Android
  unchanged. Echo prevention (hash, origin, seq, msg_id, hub no-echo) unchanged.
* The handbook `docs/project/` was untracked at the start; committed unchanged first
  (`7c91ed4`, with the two uncommitted one-line links in README and STATUS), then updated.

## Readings of ambiguous points (flagged for Harsh)

1. **File copy with text.** The prompt said "file-copy formats and no text or image".
   Nautilus 46.4 also offers the **full file paths as `UTF8_STRING` and `text/plain`**, so
   the literal rule would send them. Built: `x-special/gnome-copied-files` with no image is
   a file copy, text or not. A `text/uri-list` without that marker is ignored only when
   there is no text or image and every URI is a local file (a web link still syncs).
2. **`off` mode:** `ignore-next` returns 0 and does nothing; comparison with the group's
   current value is off too. An unchanged clipboard is still never resent.
3. **`ignore_next_window` and `memory_size`** are config fields, since `03` names them.
4. **"Sensitive"** on the laptop means the `x-kde-passwordManagerHint` target, and only
   `send` honours it (exit 3). Automatic sync still sent such clips at first; changed later the same day (see the follow-up below).
5. **`send` while not connected** returns 4 ("it will be sent after reconnecting").
6. `ignore-next` first sends any copy that was made but not yet polled, so that copy
   cannot use up the arm.
7. The console script stays `clipsync.daemon:main` because three frozen acceptance tests
   assert it; so `clipsync ignore-next` costs about 0.1 s of Python start-up. The socket
   answer is well under 100 ms either way.
8. The group's current value is "the last value this device sent or received". It counts a
   received value even if writing it to the local clipboard failed.

## Tests

Baseline first, on an export of `75d9321`:

| Env | Result |
|---|---|
| A | 486 passed, 91.53 s |
| B | 480 passed, 6 skipped, 111.53 s |

Gate, from the repo root, code as committed in `01c5845` (only `docs/*.md` edited while it
ran):

| Env | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| A (3.12) | 556 passed, 96.34 s | 556 passed, 93.90 s | 556 passed, 93.51 s |
| B (3.13) | 550 passed, 6 skipped, 110.17 s | 550 passed, 6 skipped, 114.57 s | 550 passed, 6 skipped, 109.28 s |

0 failures, 0 hangs, no flake handling needed. The 6 skips are B17's real-pixel tests (no
Pillow). B warnings: the known `ConnectionClosed.code` deprecation and one B13
`_SelectorTransport.__del__` notice.

Kotlin `testDebugUnitTest --rerun`: **38 tests, 37 passed, 1 skipped** (InteropTest), 0
failures. The prompt and `11` said 37; the previous record already had 38. Interop
(`scripts/android_interop_check.py`): Python received 4 of 4 on env A and env B. No APK
was built for installation or installed.

## Bugs

* **B22 (new, fixed):** a Nautilus file copy synced the full file paths as text. From the
  observed targets plus the old target order; every earlier branch, `main` included
  where it has these backends.
* **B23 (new, open):** the laptop polls content, so setting the clipboard to what it
  already holds is invisible. Consequences: pasting the item already on the clipboard
  leaves the `ignore-next` arm for the next real copy within 3 s (that copy is lost, which
  breaks rule 1); re-copying an item whose paste was just ignored is not sent (`send`
  covers it). Related: after a daemon restart the clipboard is sent once, even if it was
  an ignored paste.
* **B24 (new, fixed):** the `wayland` backend treated an empty clipboard as an error.
  Found by reading the code; not run against a real `wl-paste`.
* **B25 (new, open, Android):** the phone ignores a value equal to the one it last synced,
  even if its clipboard has since changed without syncing (Shizuku down, or a sensitive
  copy). Then `send` from the laptop does not restore it. The drop was seen in check e; the
  rest is read from `SyncState.kt`, not reproduced.

## Incidents and mistakes

* The command guard blocked one command (inline Python through a variable interpreter
  path). Replaced by `uv pip list`, which runs no inline code.
* My first change pointed the console script at `clipsync.cli`; frozen tests assert
  `clipsync.daemon:main`, so it was put back before any full run.
* My first log assertions would have passed for the wrong reason: the ROS pytest plugins
  here make loggers non-propagating, so `caplog` saw nothing. A positive assertion
  caught it; the tests now attach the handler to each logger.
* First Kotlin run failed (`ANDROID_HOME` unset) and the totals first printed came from
  old result files. Rerun with `ANDROID_HOME=~/Android/Sdk` for the command only; all 8
  result files checked as new.
* The Nautilus probes ran on a private D-Bus session that auto-started GNOME helper
  services. One used the inherited `GNOME_KEYRING_CONTROL` to contact the real keyring
  daemon and timed out. Afterwards the same keyring daemon (started 2 December) was
  running and no process from the sandboxes was left. Scrub that variable next time.
* The first two probes got no keystrokes (no window manager); the third clicked first.
* Read the real clipboard's **target list** once (type names only, no content). Nothing
  wrote to the real clipboard.
* Started the `adb` server, a Gradle daemon and a Kotlin compile daemon; all three were
  stopped. `gradlew --stop` stops every Gradle 8.11.1 daemon of this user.
* Sandboxes under `/tmp/w11c-sandbox.*` were removed by their traps; the old venv one was
  left. Scratch scripts are in the session scratchpad.
* Second pass: the command guard blocked a cleanup command that contained a process
  substitution used only to wait; the wait was removed instead.
* Second pass: the rig's safety timer left its `sleep 1800` behind after the daemon was
  stopped; it was killed by PID.

## Not verified

* Phone: copies made inside GUI apps on the laptop (a to e used `wl-copy`), images with the
  new rules, phone to laptop on this branch (Android is unchanged).
* The default socket path `$XDG_RUNTIME_DIR/clipsync/control.sock` on the real session (the
  phone pass used a sandbox path).
* Desktop-icon (DING) and non-GNOME file managers.
* `ignore-next` with a real clipboard manager (Win11Clip does not call it yet).
* The control socket under the systemd user unit.
* A real `wl-paste` backend; a real password manager's hint.
* `pip install --user -e .` and the `clipsync` console script on `PATH`.

## Follow-up: automatic sync skips secret clips (`05e5bfe`)

Asked for by Harsh after the phone pass. A clipboard change whose
`x-kde-passwordManagerHint` is `secret` is not sent automatically (rules in `06` section 3);
`send` is unchanged (exit 3 for any hint). 18 new test cases (574 total).

Real-clipboard check in a private Xvfb, Qt owner offering text plus the hint (made-up
strings; the real clipboard was not involved):

| Offered | Automatic sync | `send` |
|---|---|---|
| text only | sent | sent |
| hint `secret` | skipped, logged `marked secret` | sensitive (exit 3) |
| hint `public` | sent | sensitive (exit 3) |

| Env | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| A (3.12) | 574 passed, 94.55 s | 574 passed, 95.79 s | 574 passed, 95.21 s |
| B (3.13) | 568 passed, 6 skipped, 117.87 s | 568 passed, 6 skipped, 120.82 s | 568 passed, 6 skipped, 116.08 s |

B warnings: the known `ConnectionClosed.code` deprecation, and in runs 2 and 3 the B13
`_SelectorTransport.__del__` notice. Kotlin: 38 tests, 37 passed, 1 skipped, 0 failures.
Interop: Python received 4 of 4 on A and on B.

**The first gate run failed** and was not counted: A 2 failed, 572 passed, three times; B
8 failed, 560 passed, 6 skipped, three times. Causes: the after-read check added a third
`wl-paste` call, which a frozen acceptance test does not allow (the clean-shell test failed
with it); and a new log test counted one line twice on B. Fixed by keeping the after-read
check on `xclip` only and by fixing the test. The fix was folded into the unpushed commit
(`3396792` became `05e5bfe`). Only two test files had been run, on env A, before committing.

The command guard blocked more commands here (an inline recursive delete on a variable
path; a dynamically built interpreter call; a doc edit whose text named the delete
command). Earlier scripts of this run did their sandbox cleanup with a recursive delete
inside script files, which the guard does not inspect.

Not verified: a real password manager; the phone with this commit; the `wayland` backend
against a real `wl-paste`.

Revert this change alone (its docs are in the following commit):
```bash
git revert 05e5bfe
```

## Addendum 2026-12-05 (later): all secret/sensitive skipping removed

Prompt CC-clipsync-remove-secret-skip. **Why (Harsh's decision):** the laptop skip only
works for apps that mark their copies (KeePassXC and a few others); Google Password Manager
in Chrome does not, so its passwords synced anyway (Harsh's statement, not tested here).
The phone skip relied on `EXTRA_IS_SENSITIVE`, which only some apps set. A protection that
misses the common cases is misleading, so clipsync now syncs whatever is copied. The one
security claim kept: end-to-end encryption between the user's devices; the hub cannot read
clips. The follow-up section above and the "sensitive" notes earlier in this record
describe behaviour that no longer exists.

| Commit | What |
|---|---|
| `af88e8c` | `git revert 05e5bfe`, no conflicts |
| `d01c2bd` | `send` no longer refuses hinted clips; exit 3 means empty only |
| `33f5c7d` | Android helper and tile read no longer skip `EXTRA_IS_SENSITIVE` |

No Kotlin test covered the Android skip, so none was removed. Frozen tests unchanged.

| Env | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| A (3.12) | 556 passed, 91.68 s | 556 passed, 96.12 s | 556 passed, 100.42 s |
| B (3.13) | 550 passed, 6 skipped, 112.66 s | 550 passed, 6 skipped, 128.52 s | 550 passed, 6 skipped, 111.54 s |

B warnings: the known deprecation, and in runs 2 and 3 the B13 `_SelectorTransport.__del__`
notice. Kotlin `clean assembleDebug testDebugUnitTest`: 38 tests, 37 passed, 1 skipped, 0
failures. Interop: Python received 4 of 4 on A and B (the B call was first denied by a
command-guard timeout and run again unchanged).

APK: `android/app/build/outputs/apk/debug/app-debug.apk`, 4,084,550 bytes, SHA-256
`5b25c8b8...b4e930`, certificate SHA-256 `61c2d6f5...63fa` (the pinned key). **Not
installed**; the phone was not touched.

Not verified: any of this on a device; that a flagged clip now arrives from the phone.

## Revert

These commands date from before the follow-ups; `git revert 01c5845` may now conflict.

The feature (keeps the handbook):
```bash
git revert 01c5845
```
Everything on this branch:
```bash
git switch feat/phone-verify-b17
```
```bash
git branch -D feat/recopy-dedupe
```
The second block also discards the handbook commit `7c91ed4`, which holds the only copy of
`docs/project/`: copy that folder out first.
