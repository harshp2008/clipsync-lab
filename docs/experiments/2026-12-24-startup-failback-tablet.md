# 2026-12-24: startup clipboard (B68), failback without the wait, tablet build and echo test

Done by Claude Code, unattended, from Harsh's prompt `CC-clipsync-startup-failback-tablet`.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-24, 10:20 IST to about 13:20 IST (usage-limit stop 11:27 to 11:31) |
| Model | Claude Opus 5.5 (`claude-opus-5-5`), effort high. The prompt asked for Opus 5.6; the start script launched this session with `--model claude-opus-5-5` |
| Branch | `fix/startup-failback-2026-12-23` (worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-tablet-run`) |
| Base | `e3f967b` (= `origin/fix/timing-bugs-2026-12-23`) |
| Revert point | tag `pre-startup-failback-2026-12-23` (= `e3f967b`), made and pushed by the first start at 02:18 |
| Merged / pushed / installed | **Merged into `main`** (see "Merge"); branch, `main` and tag `pre-merge-2026-12-23` pushed; installed on the tablet only |
| Android toolchain | Gradle 8.11.1, Kotlin 2.0.20, SDK platforms 34 and 36, build-tools 35.0.0, **OpenJDK 21** (`/usr/lib/jvm/java-21-openjdk-amd64`); the system JDK 25.0.5.1 fails |
| Laptop | Main laptop, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, kernel 7.0.0-56-generic, Wayland |
| `.venv-3.12` | Python 3.12.3, websockets 10.4, cryptography 51.0.1, Pillow 13.0.0, pytest 9.2.0 |
| `.venv-3.13` | Python 3.13.17, websockets 15.0.1, cryptography 51.0.1, no Pillow, pytest 9.2.0 |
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

The run hit the usage limit at about 11:27 IST, right after this part, and went on at 11:31 IST.

## Part C: echo test on the tablet, isolated

### Rig

| What | Value |
|---|---|
| Test group | `test-20261224`, token and key from `scripts/gen_secrets.py`'s `generate()`, written only to 0600 files in `/tmp/w11c-sandbox.zDzJXy` (mode 700); never printed |
| Test hub | `clipsync.daemon` relay, first on `192.168.1.32:48785` (Wi-Fi LAN), later on `100.78.225.111:48785` (this laptop's tailnet address, see B69) |
| Test laptop | `clipsync.daemon` member `testlaptop`, xclip backend on **Xvfb `:99`**, without `WAYLAND_DISPLAY` and the session D-Bus, own state dir and control socket in the sandbox, `notify_images = false`; its paste setting set the same as the tablet's in each round |
| Watching | `clipsync subscribe` on the test laptop (every `in` / `out` / `arrived` flow), the tablet's content-free log lines (`logcat -d`, never `-c`) |
| Samsung clipboard sharing | `settings put system mcf_continuity 0` for the test window (11:32 to 11:50), back to `1` at 11:50. Reason: with it on, Samsung shares the tablet's clips with the A55 on the same account (B54), and the A55's clipsync would then send them into family-a |
| Tablet before | hub `ws://100.102.147.28:48765/` then `ws://100.78.225.111:48765/`, group `family-a`, device id `tablet`, background sync on, image setting not set (Original), built-in Tailscale enabled and joined, built-in helper (not Shizuku) |
| Pointed at the test group | `scripts/phone_configure.py <sandbox>/tablet.toml --device-id tablet` at 11:32:24; "hub connected (direct)" at 11:32:26 |
| Image setting | Set with the app's own button (Original → Always PNG → Always JPEG), found with `uiautomator dump`, checked in the app's prefs each time; the Shizuku switch below it was checked unchanged |

### Echo tests (each watched for 60 s)

| # | Setting (tablet and laptop) | Direction, clip | Result |
|---|---|---|---|
| E1 | Always PNG | laptop → tablet, 364,294-byte JPEG (generated noise) | **PASS.** Tablet: "hub clip received: image/jpeg", "clipboard set: image/jpeg … (image/png)", "not sent (own clip): image/png". Laptop: one `out`, `arrived` from the tablet 0.26 s later, no `in` |
| E2 | Always PNG | tablet → laptop, 362,189-byte debug JPEG | **PASS.** Laptop: one `in` from the tablet (about 0.5 s), its clipboard offers `image/png` (+ `x-clipsync-own`, `x-clipsync-original`), no `out`; tablet received nothing back |
| E3 | Always JPEG | laptop → tablet, 601,264-byte PNG | **PASS.** Tablet stored JPEG (167,632 bytes), "not sent (own clip)". Laptop: one `out`, `arrived` 0.18 s later, no `in` |
| E4 | Always JPEG | tablet → laptop, 700,632-byte debug PNG | **PASS.** Laptop: one `in`, clipboard `image/jpeg` (bytes start `ff d8 ff`), no `out`; nothing back to the tablet |

B68 seen live: when the test laptop daemon was restarted for the JPEG round, with the tablet's image on its clipboard and that
clip on the hub, it logged "clipboard at the start not sent: the group already has a clip".

### B53 on the real tablet (Wi-Fi off with `svc wifi disable`, test laptop copies 1 s before `enable`)

| Drop | Path | `svc wifi enable` | Wi-Fi connected again | Clip on the tablet | After the network was back |
|---|---|---|---|---|---|
| none | built-in Tailscale | | | | 0.08 s copy to received (two clocks) |
| 15 s | LAN (`192.168.1.32`) | 11:39:21.44 | | never (B69) | not measurable |
| 15 s | built-in Tailscale | 11:46:09.24 | 11:46:12.34 | 11:46:13.43 | **1.09 s** |
| 40 s | built-in Tailscale | 11:47:52.61 | 11:47:55.58 | 11:47:56.71 | **1.13 s** |

The 2026-12-08 record saw about 10 s on the built-in path. In the 40 s run OkHttp gave the old socket up after 31 s
(its 30 s ping) and the tablet reconnected 1.1 s after the network was back; in the 15 s run it reconnected without a
"disconnected" line. Wi-Fi was on at the end ("Wi-Fi is enabled").

### B69 (new, not clipsync): laptop and tablet on one access-point radio cannot reach each other

After the first Wi-Fi drop the tablet joined BSSID `C0:D7:AA:D4:F2:73` (5 GHz, channel 161), which is the
radio this laptop is on (a mesh node at `192.168.1.2`, not the main router `6c:22:f7:…`). From then on the laptop and
the tablet could not reach each other (ping both ways 0 of N, TCP connect timeout), while each reached the router,
the mesh node and other hosts (`.1`, `.2`, `.3`, `.5`). A second Wi-Fi off/on joined the same radio again. Before the drop
the LAN path worked (E1 to E4 at 11:33 to 11:38). This looks like client isolation on that radio; it is the home
network, not clipsync, and it was not changed. Effect: a phone and the laptop on that radio cannot use a LAN hub;
the tailnet path still works. The rest of the test ran on the tailnet address.

### Clean-up and restore

| Step | Result |
|---|---|
| Tablet clipboard | Emptied with `DebugClipActivity --es variant clear` (11:50:03, "debug clip cleared") while still on the test group; nothing was sent. Reason: after a restore the app's catch-up read sends the clipboard, and a text written by clipsync has no "own" mark |
| Hidden display | Xvfb `:99` stopped (its clipboard ends with it); the test daemons and the subscriber stopped; ports 48785/48786 free |
| Image setting | Back to Original (stored as `image_paste_format = native`; before, the key was absent, which means the same) |
| Restore | `scripts/phone_configure.py ~/.config/clipsync/phone-box.toml --fallback-config ~/.config/clipsync/member-laptop.toml --device-id tablet` (`--check` first, non-secret output only) at 11:50:31: "hub connected (built-in Tailscale)" at 11:50:33, then family-a's current clip arrived and was written; nothing sent |
| Tablet after | hub `ws://100.102.147.28:48765/` then `ws://100.78.225.111:48765/`, group `family-a`, device id `tablet`, background sync on, Original, built-in Tailscale enabled and joined, Wi-Fi on, `mcf_continuity = 1` |
| Live daemon | No log line at all between 11:31 and 11:51 |
| Not cleared | Samsung Keyboard's clipboard history on the tablet may hold the four test images and the test texts (`CLIPSYNC-TEST-baseline`, `-wifi-15`, `-wifi-40`); it is only reachable through the keyboard UI. Left for Harsh |

## Full suites (the gate)

Code at `316ff03` (only docs changed after `f9378f7`, apart from the debug-only `DebugClipActivity` change, which the
Kotlin run covers). One run at a time, alternating, each after waiting for Kairos's test shards (`suite.sh` polls
every 60 s for another project's `pytest` or Gradle build). Waits before runs 2 to 6: 480, 420, 540, 300, 480 s.

| Run | Env | Start to end (IST) | Result | Duration | Load (1 min) start / end |
|---|---|---|---|---|---|
| 1 | 3.12 | 11:51:44 to 11:56:30 | 755 passed, 0 failed | 286.10 s | 12.88 / 4.67 |
| 1 | 3.13 | 12:04:31 to 12:09:13 | 745 passed, 10 skipped, 1 warning, 0 failed | 280.00 s | 9.39 / 2.37 |
| 2 | 3.12 | 12:16:13 to 12:20:27 | 755 passed, 0 failed | 253.59 s | 1.47 / 5.52 |
| 2 | 3.13 | 12:29:27 to 12:34:15 | 745 passed, 10 skipped, 1 warning, 0 failed | 287.03 s | 6.43 / 6.00 |
| 3 | 3.12 | 12:39:15 to 12:43:45 | 755 passed, 0 failed | 267.65 s | 8.11 / 3.78 |
| 3 | 3.13 | 12:51:45 to 12:56:14 | 745 passed, 10 skipped, 1 warning, 0 failed | 268.17 s | 2.03 / 1.24 |

Three consecutive clean runs on each environment, none repeated or left out. Kotlin: 204 tests, 0 failed, 2 skipped
(Part B). Frozen acceptance tests (S1 to S14 and the rest) were not changed.

## Choices made, and how to undo them

| Choice | Undo |
|---|---|
| B68: the hub's answer is its first roster after `state_sync` (no wire change); a hub without the status feed never answers, so the old clipboard is not sent there | `git revert 4e3e1bc` |
| Failback: no debounce when leaving one's own hub with nobody attached | `git revert f9378f7 b96835d` |
| Own pick: 2 s checks while alone on one's own hub (`ALONE_CHECK_S`), because skipping the wait alone left 8 to 9 s | `git revert f9378f7` |
| Reused the left-over B68 test file and the drafted fix of the 10:10 start (reviewed, one correction) | part of `4e3e1bc` |
| Built with JDK 21, not the system JDK 25 (25 fails) | none needed |
| Debug-only `DebugClipActivity --es variant clear` | `git revert 445083c` (this also reverts the Part B record) |
| Samsung `mcf_continuity` 0 during the device test, back to 1 at the end | restored |
| Device test moved to the laptop's tailnet address after B69 | none (test rig only) |
| Test laptop daemon's paste setting set the same as the tablet's in each round (both sides convert) | none (test rig only) |

## Incidents and mistakes

* My first "wait for other jobs" script matched my own `claude` process (its arguments hold the prompt, with the words
  pytest and gradle), so it would have waited forever; caught after a few minutes and fixed to look at `python` and
  `java` processes only. None of my suites ran in parallel with each other; Kairos's tests did run during some of them
  (load up to 16).
* The command guard blocked several of my commands (overwriting a file from `git show`, heredocs with command
  substitution, redirects to a path held in a variable, a record text that contained a delete command); each was
  redone the safe way (old code exported into a sandbox, script files, literal paths, the Edit tool). No guard rule was
  worked around.
* The usage limit stopped the run at about 11:27 IST, after Part B; it went on at 11:31.
* The first Wi-Fi drop test (LAN path) could not be measured: B69.
* The measuring scripts used `mktemp -d /tmp/w11c-sandbox.XXXXXX` with a trap and a `findmnt` check before deleting;
  the long-lived rig sandbox (`zDzJXy`) and the old-code export (`oEeQ3M`) had no trap and are deleted by hand at the end.

## NEEDS_DECISION

None new. Still open from the last record: O15 (the stored clip is sent again after a reconnect; a wire change) and
O16 (the flake rule against `2be5dab`).

## Not verified

* The live laptop daemon, the box hub and the A55 still run the old code; nothing was deployed (as asked).
* B68 and the failback change on real machines over a real network drop (loopback and the test rig only); the
  failback change cannot show on the tablet (the app is never a hub).
* Samsung Keyboard clipboard history on the tablet may still hold the test clips (needs the keyboard UI).
* B69's cause (likely client isolation on that mesh radio) is a guess from the symptoms.

## Merge

Everything was green (3x3 suites, Kotlin, tablet install, echo test), so:

| Step | Result |
|---|---|
| Revert tag | `pre-merge-2026-12-23` on the old `main` (`9150d03`) |
| Merges (in this worktree, `--no-ff`) | `4da3fb5` `fix/image-sync-and-ui`, `2385224` `fix/timing-bugs-2026-12-23`, `3030f4c` `fix/startup-failback-2026-12-23`; no conflicts; the tree of `main` equals the branch's |
| Suites on `main` | 3.12 12:57:30 to 13:01:37: **755 passed** (247.06 s); 3.13 13:01:37 to 13:06:10: **745 passed, 10 skipped, 1 warning** (272.42 s) |
| Pushed | `main`, the tag, all three branches |

Undo the merge without rewriting history: `git revert -m 1 3030f4c 2385224 4da3fb5` on `main`. Moving `main` back to
the tag `pre-merge-2026-12-23` is the other way, but it rewrites the remote `main`, so only with Harsh's word.

This section and the last docs commit are on `main` only (the branch ends at `a39b30c`).
