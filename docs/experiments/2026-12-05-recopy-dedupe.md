# Run record: re-copy dedupe (2026-12-05)

| Field | Value |
|---|---|
| Date | 2026-12-05 (+05:30) |
| Time | Start not recorded; first timestamped action 16:43, tests finished 17:04, record written about 17:05 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort high |
| Prompt | CC-clipsync-recopy-dedupe |
| Branch | `feat/recopy-dedupe` from `feat/phone-verify-b17` @ `75d9321`. Not merged, not pushed |
| Env A | Python 3.12.3, websockets 10.4, cryptography 41.0.7, Pillow 10.2.0, pytest 7.4.4 |
| Env B | Python 3.13.17, websockets 15.0.1, cryptography 43.0.0, pytest 9.2.0, **no Pillow**, `PYTHONPATH` unset (venv `/tmp/w11c-sandbox.yhLvNh/venv313`, still there) |
| Other | xclip 0.13, Nautilus 46.4, OpenJDK 21.0.13 |
| Phone | **not reached: checks a to f NOT RUN** |

## Real phone check: NOT RUN

**The phone was not connected.** `adb devices` was empty at every check (16:43 to 17:04)
and `lsusb` showed no Samsung device (vendor `04e8`). Shizuku could not be checked.
Nothing was sent to, installed on or configured on the phone.

Also, **a clipsync daemon was already running** (the prompt said it had been stopped):
`python3 -m clipsync.daemon --config ~/.config/clipsync/phone-test.toml`, started 14:32 on
`pts/4`, listening on `192.168.1.32:48765`. It was left alone. It runs the code it loaded
at 14:32, so the old behaviour, until restarted.

| Check | On the real phone |
|---|---|
| a) copy A on the laptop, arrives on the phone | **NOT RUN** |
| b) copy B, re-copy A: A syncs again | **NOT RUN** |
| c) copy A twice: second not synced | **NOT RUN** |
| d) `ignore-next` then set: not synced | **NOT RUN** |
| e) `send` pushes even when equal | **NOT RUN** |
| f) file copy in the file manager does nothing | **NOT RUN** |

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

For e on the phone: the phone will probably not rewrite a clip equal to what it already
holds (inferred from the echo rules, not checked), so look for `hub clip received` in
`adb logcat -d`, not for a change on screen.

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
   `send` honours it (exit 3). Automatic sync still sends such clips, as before.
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

## Not verified

* Anything on the real phone (a to f).
* The real GNOME Wayland session: the new daemon with the XWayland bridge, a file copy in
  the real Files app, and desktop-icon (DING) or non-GNOME file managers.
* `ignore-next` with a real clipboard manager (Win11Clip does not call it yet).
* The control socket under the systemd user unit.
* A real `wl-paste` backend; a real password manager's hint.
* `pip install --user -e .` and the `clipsync` console script on `PATH`.

## Revert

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
