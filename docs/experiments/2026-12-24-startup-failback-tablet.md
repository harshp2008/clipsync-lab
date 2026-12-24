# 2026-12-24: startup clipboard (B68), failback without the wait, tablet build and echo test

Done by Claude Code, unattended, from Harsh's prompt `CC-clipsync-startup-failback-tablet`.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-24, 10:20 IST to (end time at the bottom) |
| Model | Claude Opus 5.5 (`claude-opus-5-5`), effort high. The prompt asked for Opus 5.6; the start script launched this session with `--model claude-opus-5-5` |
| Branch | `fix/startup-failback-2026-12-23` (worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-tablet-run`) |
| Base | `e3f967b` (= `origin/fix/timing-bugs-2026-12-23`) |
| Revert point | tag `pre-startup-failback-2026-12-23` (= `e3f967b`), made and pushed by the first start at 02:18 |
| Laptop | Main laptop, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, kernel 7.0.0-56-generic, Wayland |
| `.venv-3.12` | Python 3.12.3, websockets 10.4, cryptography 51.0.1, Pillow 13.0.0, pytest 9.2.0 |
| `.venv-3.13` | Python 3.13.17, websockets 15.0.1, cryptography 51.0.1, no Pillow, pytest 9.2.0 |
| Android | see Part B |
| Not touched | This laptop's real clipboard, its live daemon (`clipsync-daemon`, pid 8621 at `a69a2ce`), the old laptop, the box hub, group `family-a` (apart from restoring the tablet to it), the A55, GNOME settings, the MCP gateway, the tablet's Tailscale setup |

### Earlier starts of this run

| Start | What happened |
|---|---|
| 02:18 IST | Made and pushed the tag and the branch at `e3f967b`, then was stopped after a minute for a reboot test. No commits |
| 10:10 IST | Ran 10 minutes, then its tmux session was replaced by this one (10:20, the start script fired again). It left one untracked file, `tests/test_b68_startup_clipboard.py`, and had drafted a B68 fix that never reached the disk. No commits, nothing pushed |
| 10:20 IST | This run. It reviewed the left-over test file and the draft (read back from that session's log), applied the draft with one correction (below), and checked every test against the old code |

The four `/tmp/w11c-sandbox.*` folders present at the start (`ghBiRT`, `tGdqsL`, `WPt2OT`, `yG0k7Z`) hold a GNOME
shell sandbox with a `win11clip-bin`, changed minutes before this run began: another project's live sandboxes, not
this run's. They were left alone.

## Part A: two behaviour changes (approved by Harsh, 2026-12-23)

### 1. B68: a starting laptop daemon no longer puts its old clipboard over the group's clip

Commit `4e3e1bc` (`clipsync/engine.py`, `clipsync/state_transport.py`; nothing in `meshcore/`).

* What was on the clipboard at the start is held, not sent. `MeshStateTransport.group_has_clip()` answers
  `None` until the hub has answered, then `True` (a clip came) or `False`.
* "The hub has answered" = its first roster. On attach the node sends `state_sync` and then `status_sub`; the
  hub queues its stored clip for the first and the roster for the second, on the same connection, so the
  roster always comes after the clip. No wire change.
* If the group has a clip, the hub's clip wins and the laptop sends its own clipboard only after it changes.
  If it has none (the box restarted), the old clipboard is sent as before.
* A copy made while it waits is sent at once (it is a real copy); pausing forgets the held clipboard;
  `clipsync send` sends it anyway.
* Correction to the draft of the 10:10 start: a roster that names no hub, or this device as the hub, does not
  count as an answer (this device's own hub server reports rosters too).

Known costs (written down, not changed):

* Something copied on the laptop while clipsync was off is not sent (accepted by Harsh).
* A hub without the status feed (older than `feat/status-routing`) never sends a roster, so the old clipboard
  is never sent there either. The box runs a build with the feed.
* A laptop that is its own hub with nobody attached keeps holding its clipboard until another device brings a
  clip or it joins a hub; a device that attaches to it later does not get the laptop's old clipboard.
* A stored clip addressed only to other devices is not sent to this device at all, so the laptop then counts
  the group as empty and sends its old clipboard (routing rules are rarely used; not changed).

Tests: `tests/test_b68_startup_clipboard.py`, 15 tests. The old 18-of-20 local test is now
`test_b68_the_groups_newest_clip_survives_every_start_of_a_laptop`: 20 starts of a laptop daemon with old text
on its clipboard, against a hub that delays every message to a device by 30 ms (as over a tailnet), so the first
look at the laptop's clipboard always comes before the hub's clip. On the old code (`e3f967b`, exported into a
sandbox) **12 of the 15 fail**, the 20-start test among them; the 3 that pass describe behaviour that must stay
(a hub with no clip still gets the laptop's; a copy made offline after the start is sent; the first copy after an
empty clipboard is sent). All 15 pass on the new code on both environments.

### 2. Failback without the 30 s wait when a device is alone on its own hub

Commits `b96835d` and `f9378f7` (`meshcore/` only: `election.py`, `coordination.py`, `node.py`, `hub.py`).

* `Election` takes an optional `alone()` callback; `Node` passes "this device is the hub and its `HubServer`
  lists no other device of the group" (`HubServer.online_ids`).
* `b96835d`: when the current hub is this device, another hub answers and `alone()` is true, the switch happens
  at once (`HubTracker.observe(candidate, immediate=True)`). Any attached device keeps the full 30 s wait;
  falling over to one's own hub keeps it too; an error in `alone()` counts as "not alone".
* `f9378f7` (this run's own pick, see Choices): with only the wait skipped, a clip still came 8 to 9 s after the
  drop, because the next check was up to a heartbeat (10 s) away. While alone on its own hub a device now checks
  every 2 s (`ALONE_CHECK_S`); otherwise it keeps the heartbeat.

Tests: `tests/test_failback_alone.py`, 16 tests (tracker, election with a fake clock, real nodes with a
`can_reach` switch, and the default 10 s heartbeat). The real-node "alone" test fails on the old code; the
default-heartbeat test fails with the 2 s check switched off.

### Re-measured: clip delay after a long network drop

`tests/measure_netdrop_clip.py` (new; run by hand, not collected by pytest): a box hub and two members on
loopback with default timings (heartbeat 10 s, 3 missed pongs, probe 2 s, debounce 30 s); the laptop's
connection and the box's listening socket are dropped with `tests/netdrop.py`; the phone copies 1 s before the
drop ends; the time is from the end of the drop to the clip on the laptop. In every run the laptop was its own
hub during the drop and back on the box after it. 3.12, one process at a time, Kairos tests running on the
laptop meanwhile (load 5.5 to 9.6).

| Drop | 2026-12-23 record (old laptop) | Old code `e3f967b`, this laptop | After `b96835d` (no wait) | After `f9378f7` (no wait, 2 s checks), two runs |
|---|---|---|---|---|
| 75 s | 38.03 s | 39.08 s | 8.88 s | 0.99 s, 0.99 s |
| 100 s | 37.03 s | 37.96 s | 7.97 s | 1.00 s, 1.00 s |

The rows for shorter drops (5 to 40 s) are not affected: the laptop does not make itself the hub then.

### Part A tests

One full run per environment after Part A, code at `f9378f7`, before moving on (the three-run gate is under
"Full suites"). Both runs waited for Kairos's test shards first (540 s and 120 s); Kairos started again during the
3.12 run (load 13.9 at its end).

| Env | Start to end (IST) | Result | Duration |
|---|---|---|---|
| 3.12 | 11:02:42 to 11:07:55 | 755 passed, 0 failed | 312.94 s |
| 3.13 | 11:09:55 to 11:14:46 | 745 passed, 10 skipped, 1 warning, 0 failed | 290.60 s |

755 = 724 of the last record + 15 (B68) + 16 (failback). The 10 skips need Pillow; the warning is the known
`DeprecationWarning`.

## Part B: build and update the tablet

| What | Value |
|---|---|
| Toolchain | Gradle 8.11.1, Kotlin 2.0.20, Android SDK platforms 34 and 36, build-tools 35.0.0. **JDK 25 (the system default) fails**: the build stops with "What went wrong: 25.0.5.1" (this Kotlin cannot parse that Java version). Built with `JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64` (OpenJDK 21) |
| Waits | 360 s for Kairos's tests before the Kotlin run |
| Kotlin unit tests (`./gradlew --offline testDebugUnitTest`, 11:23 to 11:24) | **204 tests, 0 failed, 2 skipped** (199 before + 5 new for B53 and B67). The B53 (`a3ae59c`) and B67 (`5bee6c0`) code compiled and passed unchanged |
| Debug APK (`assembleDebug`) | 46,516,846 bytes, sha256 `64cec27c5ccadb1b…` (full: `64cec27c5ccadb1b696983e3f2c67748aa425508e8d845d5196001aa513b35be`). Includes a debug-only `DebugClipActivity --es variant clear` (empties the clipboard; for the end of Part C) |
| Signing check | Installed APK pulled into a sandbox: sha256 prefix `97a15b772c0025ce` (the 18 Dec B61 build), cert SHA-256 `61c2d6f5…2b63fa`. New APK: the same cert (`apksigner verify --print-certs`, v2 scheme, 1 signer), = `~/.android/debug.keystore`. `dumpsys` signatures `c3c9c0d1` before and after |
| Install | `adb -s R52X708AEHK install -r` at 11:26:08 to 11:26:28 IST: Success. `lastUpdateTime=2026-12-24 11:26:27` |
| After the install | App process up; settings unchanged (hub urls box then this laptop, group `family-a`, device id `tablet`, service on, image setting not set = Original, built-in Tailscale enabled and joined); log: "embedded helper attached", "catch-up: nothing new", "helper state Running" |

## Stopped here (usage limit reached at about 11:27 IST)

Not done yet: **Part C** (echo test with Always PNG / Always JPEG against the test hub, the B53 Wi-Fi drop check),
**the three-run gate** on both Python environments, and **the merge**. Nothing was merged. The tablet is still on
family-a, settings unchanged, Samsung `mcf_continuity` not touched. A test-group sandbox with configs (no daemon
running) is `/tmp/w11c-sandbox.zDzJXy`; the old-code export is `/tmp/w11c-sandbox.oEeQ3M`. Both still exist.

Plan for Part C (already worked out): bind the test hub on `192.168.1.32:48785` and the laptop test daemon on Xvfb
`:99`; switch Samsung's `mcf_continuity` to 0 for the test window (otherwise Samsung's own clipboard sharing copies
tablet test clips to the A55, B54) and back to 1 afterwards; before restoring family-a, empty the tablet's clipboard
with `variant clear`, because the catch-up read after the restore would send a test text into family-a.
