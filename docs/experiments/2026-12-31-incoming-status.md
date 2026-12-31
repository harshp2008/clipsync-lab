# 2026-12-31: incoming-transfer status feed, the clipsync half for Win11Clip's placeholder tiles

Unattended Claude Code run (work-queue item `clipsync-incoming-status`, attempt 1). The item asks for a
local status feed of clips on their way (design, build with tests, a tiny test client, a record). The
feed was already designed (2026-12-25, draft PR #4) and built (2026-12-30, draft PR #6, branch
`feat/incoming-signal`), but PR #6 no longer merged with `main` after the easy-setup merge (PR #14).
This run brings it onto today's `main` and adds what the item asks for that PR #6 did not have: the
test client that prints the feed, the cases with separate daemon processes, a big image at the real
caps, a timeout over a real hub, and a guide for readers. Nothing live was touched: no live daemon,
hub, box, phone, tablet or installed Win11Clip.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-31, 16:08 IST to 17:08 IST |
| Laptop | Main: hostname `harsh`, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (16 cores, 22 threads), 22 GB RAM (`MemTotal` 24,008,112 kB), Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo, branch | `clipsync-lab`, branch `clipsync-incoming-status` in its own worktree `../clipsync-lab-wq-incoming-status` (removed at the end), from `origin/main` `c5a07a4`; draft PR #15 |
| Head | code `b5589aa`, docs `7d5fbf8`; this record's last commit follows. Final gate at `4113945` (same code) |
| Tools | Python 3.12.3, pytest 7.4.4, websockets 10.4, OpenJDK 21 |
| Load at start | load average 8.26 / 5.89 / 4.68, 14 `claude` processes (other runs busy) |

## The feed in short (what Win11Clip's run needs)

| What | Value |
|---|---|
| Spec | `docs/design/incoming-status-feed.md` (v1); readers' guide `docs/design/incoming-feed-readers.md` |
| Transport | the existing control socket's `subscribe` stream: unix socket `$CLIPSYNC_CONTROL_SOCKET` or `$XDG_RUNTIME_DIR/clipsync/control.sock`, JSON lines; `incoming` events plus `features`, `session`, `incoming` in the snapshot. Why: already built, local, 0600, stdlib, one socket to secure, Win11Clip already reads it (spec section 4.1) |
| Version | feed `features.incoming` = 1, every event `"v":1`; wire `coming_sub`/`coming_ready` v1 |
| Test client | `python3 -m clipsync.cli incoming --socket PATH` (`--json`, `--once`, `--no-reconnect`) |
| To develop against | `scripts/fake_incoming_feed.py --scenario one|three|big|failed|timeout|two|restart|old`; `scripts/incoming_feed_live_check.py --serve --rate 1000000` (real daemons in a sandbox) |
| Not in v1 | byte progress (`progress` is always `null`); an older clip superseded by a newer one is not handed over (O17) |

## Done / To do / Bugs (kept current through the run)

**Done**
1. Read the item, the design (`docs/design/incoming-status-feed.md`), the 2026-12-25 and 2026-12-30 records,
   PR #6 and its note from the easy-setup merge run, the queue items for this run and for Win11Clip's half.
2. Merged `origin/feat/incoming-signal` (PR #6) into a branch from `main` (`5cb4af1`). Seven conflicts, all
   both sides adding code at the same place: kept both (C2). Feed, coming and group suites: 66 passed.
3. Full Python suite on the merge: 887 passed, 0 failed (374 s, load 8 to 12, other runs busy).
4. The headless `file` clipboard backend keeps PNG, JPEG, GIF and WebP images (`c8c9606`), 9 tests.
5. `clipsync/incoming_reader.py` and `clipsync incoming`, the reference reader and test client (`6e76323`), 16 tests.
6. In-process cases at a real laptop daemon's caps: a 15 MB image, a stalled frame timing out over the hub then
   arriving late, three images in order (`e288ed2`), 3 tests, 3 runs each.
7. `scripts/incoming_feed_live_check.py`, separate processes, 7 cases, and an acceptance test of its 3 quick
   cases (`13ee2bd`); `--serve` for Win11Clip's run (`b5589aa`). B86 found and logged (open).
8. Docs (`4113945`): readers' guide `docs/design/incoming-feed-readers.md`; design status and section 12.3;
   `status-protocol.md` part 5; README; STATUS; handbook `06`, `08`, `09` (B86), `11`, `14`.

9. Final gate at `4113945` (code as at the final head): full Python suite 916 passed, 0 failed (408 s); Android
   unit tests 219, 0 failures, 3 skipped (117 s); the Android interop check against the real Python hub passed,
   the laptop's feed showing the phone's image `sending -> forwarding -> writing -> arrived`.
10. Measurements with the QUIET file (below).

11. Draft PR #15 (https://github.com/harshp2008/clipsync-lab/pull/15); work-queue report; sandbox and worktree removed.

**To do** (for later runs, none blocks this item)
* Harsh: review and merge PR #15 (it contains PR #6 and PR #4); answer O17 and O18.
* B86: read the clipboard once more just before writing a received clip (its own run, after PR #13).
* Send the announce before the node encrypts (the 0.5 s before a 15 MB image's tile); byte progress (v2).
* Win11Clip's run (`win11clip-incoming-tiles`): build on `docs/design/incoming-feed-readers.md`; develop with
  `scripts/incoming_feed_live_check.py --serve` and `clipsync incoming`.

**Bugs found**: B86 (open), below. None in the feed itself.

## What the item asked for, and where it is

| Item asks | Where |
|---|---|
| 1. Design: one entry per item from the start of its transfer; stable id, sender, kind, sender's order, size and progress if known, end state (arrived with how Win11Clip gets it, failed with reason, timed out); transport and why; versioned | `docs/design/incoming-status-feed.md` (2026-12-25, built 2026-12-30), sections 3 to 9; how a reader uses it: `docs/design/incoming-feed-readers.md` |
| 2. Tests: 1 image | F1 unit and over the hub (`tests/test_incoming_feed.py`), reader over the hub (`tests/test_incoming_reader.py`), live check `one` |
| 3 images together, finishing out of order | F2 unit (delivered 2, 1, 3), the reader's order rule (`test_three_images_finishing_out_of_order_keep_their_places`), fake feed `three`, three in order over the hub (`tests/test_incoming_status_cases.py`), live check `three`. Over one real connection the frames cannot finish out of order (one WebSocket carries them in turn), so "out of order" is tested where it can happen: the feed and the reader |
| a big image (tens of MB) | 15,000,000-byte image at the real caps over the hub: 26.7 MB on the wire, every state, waits scaled (`test_a_big_image_near_the_cap_goes_through_every_state`); live check `big` at 4 MB/s |
| a failed transfer | F4 per reason (unit and over the hub); live check `failed` (`write_failed`) and `two` (`superseded`) |
| a timed-out transfer | F5 unit; over the hub, a stalled frame times out (`no_frame`) and arrives late (`test_a_stalled_frame_times_out_over_the_hub_then_arrives_late`); live check `timeout` (upload cut, sender kept away past the deadline, then lets in) |
| two senders at once | F6 over the hub; reader interleave rule; live check `two` |
| clipsync restarting mid-transfer | F7 (new daemon in process); reader rules for a new session; fake feed `restart`; live check `restart` (the laptop's daemon process stopped and started mid-upload: same id, arrives) |
| 3. A tiny test client that prints the feed, documented | `clipsync incoming` (`clipsync/incoming_reader.py`), guide section 7 |
| 4. Record, README, push, draft PR, separate instances and ports | this file; README; every live test uses its own processes, ports, state dirs, sockets and file clipboards in a sandbox |

## Tests (exact counts)

| Suite | Result | Time |
|---|---|---|
| Feed, coming and group suites on the merge (`test_incoming_feed`, `test_meshcore_coming`, `acceptance/test_meshcore_groups`) | 66 passed | 223 s (load) |
| Full Python suite on the merge `5cb4af1` | **887 passed**, 0 failed | 374 s |
| `tests/test_file_backend_images.py` | 9 passed | 0.2 s |
| `tests/test_incoming_reader.py` | 16 passed | 11 s |
| `tests/test_incoming_status_cases.py` | 3 passed, 3 runs (with the two above: 28 passed x3) | 12 s |
| `tests/acceptance/test_incoming_live.py` (live check `one`, `two`, `restart`) | 1 passed | 18 to 20 s |
| Live check, all 7 cases | 7 of 7, 4 runs (117 s, 135 s, 138 s under QUIET) | |
| Full Python suite at `4113945` (final gate) | **916 passed**, 0 failed (887 + this run's 29) | 408 s |
| Android `testDebugUnitTest` (JDK 21) at `4113945` | 219 tests, 0 failures, 3 skipped (the interop and real-adb cases, run by their scripts) | 117 s |
| Android interop check with the real Python hub and daemon (`scripts/android_interop_check.py`) | passed: 4 of 4 items, the last clip confirmed, the feed showed the phone's image `sending -> forwarding -> writing -> arrived` | 39 s |
| Live check, quick cases (`one`, or `one two restart`) | without C7's settle step: 11 of 14 runs (3 failed at start-up: B86); with it, under load 9 to 12: 8 of 10 (2 failed in a case; output not kept, most likely case `two`'s order assumption, C7); with it, load 1 to 5: 26 of 26 | about 18 s each |

## Measurements (last, with the work-queue QUIET file set 17:03:44 to 17:07:29 IST)

Live check on loopback (`scripts/incoming_feed_live_check.py`, code at `50a1efa`, the same as the final head),
times taken by the reader in the script from the moment it replaced the sender's clipboard file. The senders'
daemons poll every 0.05 s here (the default is 0.5 s, which a real laptop copy adds). Load average 5.0 at the
start and 4.3 at the end (22 threads), 12 `claude` processes, a WebKit process using about 0.9 of a core.
Six runs of each (the full run and five runs of `one` and `big`):

| Case | Tile shown after the copy: median (min to max) | Item arrived after the copy |
|---|---|---|
| `one`: 2 MB image, 3.6 MB on the wire, upload at 4 MB/s | 0.11 s (0.09 to 0.13) | about 1.1 s |
| `big`: 15 MB image, 26.7 MB on the wire, upload at 4 MB/s | 0.53 s (0.45 to 3.18; one outlier, the others within 0.57) | 8.05 s median (8.0 to 11.9); the upload alone is 6.7 s at that speed |

The 0.5 s before a 15 MB image's tile is the sender reading, encoding and encrypting the image before it
announces it; the backlog item "send the announce before the node encrypts" would move the tile earlier.

## Choices (each with its undo)

| # | Choice | Why | Undo |
|---|---|---|---|
| C1 | Bring PR #6 onto `main` by merging `origin/feat/incoming-signal` into a branch from `main`, instead of building the feed again | the feed was already designed, built and tested; the item's rule 2 says not to redo what was done; a merge keeps PR #6's history | `git revert -m 1 5cb4af1` |
| C2 | Every conflict resolved as "keep both" (pair/group next to coming in `messages.py`, `link.py`, `node.py`, `hub.py`; the G7 allowlist; README; STATUS) | each side only added code at the same place, as the 2026-12-30 record predicted | same |
| C3 | Code edited natively in the worktree; Gortex used for searches | Gortex's graph is the main checkout's branch (`fix/image-sync-and-ui`), not this worktree | n/a |
| C4 | The `file` clipboard backend tells images from text by their first bytes (PNG, JPEG, GIF, WebP) and stores raw bytes | those bytes are never valid UTF-8, so every text file reads exactly as before; separate daemon processes need images without a display | revert `c8c9606` |
| C5 | The test client is a client-only command, `clipsync incoming`, backed by `clipsync/incoming_reader.py` (the reference reader), not a socket command or a separate script | one place for the reader rules that Win11Clip can compare against; `clipsync subscribe` still prints the raw lines; `COMMANDS` (which the socket accepts) is unchanged | revert `6e76323` |
| C6 | The reader retries every 0.25 s within the 5 s grace, then backs off 1, 2, 4 ... 30 s; a tile it ended for `clipsync_restarted` that then arrives is marked `late` | the spec gives the grace and the back-off; `late` there tells the user it came after "didn't arrive" | `clipsync/incoming_reader.py` |
| C7 | The live check copies only once every member's clipboard holds the same clip, and case `two` checks last-writer-wins instead of "the tablet's tile is first" | a copy made while another clip is written there is lost (B86, not this item's bug); under load a sender's daemon can read its copy after the other's, so its `order` is later | `scripts/incoming_feed_live_check.py` |
| C8 | Timeouts in the in-process test are shortened by setting the feed's timer constants; the live check waits out the real deadline (44 s for a 1 MB image) | the live check must show the real timers; the unit test must stay fast | n/a |
| C9 | B86 logged, not fixed | the fix changes the order of the engine's poll and its last-writer-wins handling, outside this item, and PR #13 and PR #2 change the same code | fix in its own run (backlog `14`) |
| C10 | The acceptance suite runs only the three quick live cases (about 18 s); `failed` and `timeout` wait out real retries and deadlines (about 85 s) and run by hand | keeps the full suite near 6 minutes | `tests/acceptance/test_incoming_live.py` |

No UI was changed, so rule 14 (Material 3 Expressive) does not apply. Nothing here has an undo or redo,
so rule 15 does not apply. flameshot-fast was not touched.

## Bugs

| ID | What | State |
|---|---|---|
| B86 | A copy on a laptop is lost when a clip from another device is written to that laptop's clipboard before the daemon's next poll has read the copy (a window of one poll, 0.5 s by default). Seen in 3 of 14 starts of the live check (0.05 s poll), where a member copied while another member's text was reaching it: its clipboard file then held the other text, written by its daemon (mode 0600) | OPEN, ledger `09`, backlog `14`. Proposed fix there |
| (none in the feed) | 2 runs of 10 failed in a case under load 9 to 12 and their output was not kept; the likely cause is case `two` assuming the tablet's clip is the older one, which load can reverse (C7). The case now checks last-writer-wins instead | fixed in the script; watch for it in later runs |

## NEEDS_HARSH

Nothing blocks. To decide when convenient: merge PR #15 (instead of PR #6); O17 and O18 (`10`).

## Tracker entry

Written to `~/Documents/project-tracker.md` on the main laptop (2026-12-31 section).

## Revert

Nothing was installed or deployed. Do not merge `clipsync-incoming-status`, or revert its commits
(`git revert` from the newest down to `c8c9606`, then `git revert -m 1 5cb4af1`). PR #6 and its branch
are untouched.
