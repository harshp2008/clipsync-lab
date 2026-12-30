# 2026-12-30: incoming signal and Win11Clip end to end (build plan Part 0)

Unattended Claude Code run (work-queue item `clipsync-part0-incoming`, attempt 1). Builds Part 0 of
`docs/project/15-build-plan.md` (branch `docs/clipsync-plan`, draft PR #5) from the design
`docs/design/incoming-status-feed.md` (draft PR #4). Nothing live was touched: no live daemon, hub,
box, phone, tablet or installed Win11Clip.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-30, 08:56 IST to 10:59 IST |
| Laptop | Main: hostname `harsh`, HP Laptop 15-fd1xxx (`/sys/class/dmi/id/product_name`), Intel Core Ultra 7 155H, 22 threads, 22 GB RAM (`MemTotal` 24,008,112 kB), Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo, branch | `clipsync-lab`, `feat/incoming-signal` in its own worktree `../clipsync-lab-wq-incoming`, from `origin/main` `132b448`; draft PR #6 (Win11Clip: draft PR #23) |
| Head | code and docs `9d5331b` (final gate passed there); this record's own commit follows it. Win11Clip `bc170d5` |
| Tools | Python 3.12.3, pytest 7.4.4, websockets 10.4, OpenJDK 21 and 25, cargo 1.98.1, Node 24.24.0 |
| Load at start | load average 4.55 / 3.93 / 3.29, 11 `claude` processes (other runs busy); no timing was measured at start |

## Done / To do / Bugs (kept current through the run)

**Done**
1. Read the plan (PR #5), the design (PR #4), the vision brief, the 2026-12-25 record, the code on `origin/main`.
2. meshcore early signal: `meshcore/coming.py`, hub, link, node; tests M1 to M9 plus node cases (20 tests), `29f4648`.
3. clipsync `incoming` feed on the control socket (`clipsync/incoming.py`, engine hooks, daemon, snapshot keys,
   timers, `SO_PEERCRED`); tests F1 to F16 and more (32 tests), `8100267`; allowlist test `31b460c`.
4. `scripts/fake_incoming_feed.py` (scenarios one, three, big, failed, timeout, two, restart, old) and 2 tests.
5. Full Python suite after step 3: 806 passed, 1 failed (`test_g7_dependency_allowlist`: the new module was not in
   the stdlib-only list; fixed in `31b460c`, rerun passed), 294 s, under load (other runs busy).

6. B77 (F2) fixed: on plain X11 without the image helper an image over 1 MB is refused with a clear error instead of
   being left stuck in xclip; test `test_b77_...`, `1d13a57`.
7. Android announces its sends (PR #4 Q3, O19): `coming_sub` on every connection, `state_coming` before each state
   frame after `coming_ready`; the clear header carries the mime. `ComingTest` (4) and the interop check against the
   real Python hub, `21ef28c`. No UI change, so rule 14 (Material 3 Expressive) is not touched.
8. Win11Clip (branch `feat/incoming-signal` from `fix/ux-round2`, draft PR harshp2008/Win11Clip#23): the reader for
   the new `incoming` shape, the placeholder log, `--slow` made a real check (11 checks, 5.9 MB PNG), docs and its
   own record `docs/experiments/2026-12-30-incoming-tile.md` there.
9. PR #4's design merged into this branch (`6e21d64`, C10); docs brought up to date (`9d5331b`): design status,
   `status-protocol.md` part 5, `06`, `08`, `09` (B19 note, B77, B78), `10` (O19 done), `14`, STATUS, README.
10. Final gate at `9d5331b`: full Python suite 810 passed, 0 failed, 297 s.

**To do** (for later runs, none blocks this item)
* Harsh: review this PR and Win11Clip#23; answer O17 and O18 (`10`). Part P merges (conflicts below).
* Send the announce before the node encrypts (saves 50 to 115 ms for a 6 MB image; backlog `14`).
* Win11Clip: find the one unexplained `--slow` failure (1 of 16 runs; its results file was overwritten).

**Bugs found**: none in the code that was there before. B77 (from the plan) fixed, B78 (from the plan) fixed by the
feature. Two slips in this run's own new Win11Clip code were found by the live check and fixed before commit (listed
in the Win11Clip record).

## Tests (exact counts)

| Suite | Result | Time |
|---|---|---|
| `tests/test_meshcore_coming.py` (M1 to M9 and node cases) | 20 passed, 3 runs | about 6 s each |
| `tests/test_incoming_feed.py` (F1 to F16 and more, fake feed script) | 34 passed (with the 20 above: 52 passed, 3 runs) | |
| `tests/test_b19_xclip_large_write.py` and other clipboard suites | 88 passed | 0.75 s |
| Full Python suite, final gate at `9d5331b` | **810 passed**, 0 failed | 297 s |
| Android `testDebugUnitTest` (JDK 21) | 208 tests, 0 failures, 2 skipped (the interop and real-adb cases, which need their scripts) | 1 min 50 s |
| Android interop with the real Python hub and daemon | passed: 4 of 4 clips, last clip confirmed, the laptop feed showed the phone's image `sending -> forwarding -> writing -> arrived` | 5 s plus start |
| Win11Clip `cargo test` | 198 passed, 1 ignored (`clipsync_feed` 28, 7 new) | |
| Win11Clip live check, sandbox | live 20/20, fake feed 3/3, `--slow` 11/11 | 10 to 25 s |

PR #4's test plan: its 9 meshcore cases (M1 to M9) and 16 feed cases (F1 to F16) are all in the two new test files.

## Measurements (last, with the work-queue QUIET file set 10:43 to 10:48 IST)

Win11Clip `--slow`, ten runs: a 1400x1400 noisy PNG (5,883,426 bytes; 10.46 MB on the wire) copied on the test
phone's display, timed on the laptop side. Load average 3.4 to 5.6 (22 threads), 11 `claude` processes, a Windows
game under Wine using about 2.3 cores all through, another run's Gradle and Kotlin daemons compiling until 10:45.
Version measured: clipsync-lab `21ef28c` (code as at the final head), Win11Clip `12e9a89`.

| From the copy to | Median | Min | Max |
|---|---|---|---|
| the laptop's first `incoming` entry | 0.63 s | 0.43 s | 1.00 s |
| Win11Clip's loading tile | 0.64 s | 0.43 s | 1.01 s |
| the image taking the tile's place | 1.69 s | 1.31 s | 2.87 s |

Tile within 1 s: 9 of 10 timed runs (the miss 1.011 s); 14 of 16 counting six untimed runs after (one at 1.47 s).
Where the sender's time goes, measured apart: the test daemons' clipboard poll 0 to 0.2 s (default 0.5 s), xclip
read of 5.9 MB about 35 ms, JSON and base64 about 40 ms, the node's Fernet encryption 50 to 115 ms; the rest is
scheduling under load. Win11Clip draws the tile within 20 ms of the entry.

## Choices (each with its undo)

| # | Choice | Why | Undo |
|---|---|---|---|
| C1 | Worked in a new worktree from `origin/main`, not from PR #2 or `feat/easy-setup` | the item says so; Part P merges those | n/a |
| C2 | Code read and edited natively in the worktree, not through Gortex | Gortex's graph for `clipsync-lab` is the main checkout's branch (`fix/image-sync-and-ui`), so its line numbers and `edit` target the wrong tree | n/a |
| C3 | One opt-in for the whole early signal: `Node.enable_coming()` (also implied by registering a callback). An app that never calls it behaves as before | same pattern as `enable_acks()` | revert `29f4648` |
| C4 | The node also reports frames it drops itself through `on_state_dropped` (`superseded` when it already holds a newer value, `rejected` on clock skew, `undecryptable`), not only the hub's `state_dropped` | the feed must end an entry for every drop, not wait for its timer | same |
| C6 | Reasons beyond the design's list: `receive_off` and `paused` (an entry already shown whose clip is then dropped on purpose ends `failed` with them), and `arrived` carries `written` (false when the clipboard already held the clip: a resend, or the hub's replay after a restart, so a reader drops the tile without waiting for a clipboard change) | readers show unknown reasons as failures and ignore unknown fields, so this is compatible; without `written` a replay after every restart would leave a tile waiting for a clipboard change that never comes | remove the two reasons and the field in `clipsync/incoming.py` and the engine |
| C7 | `file_copy` is never sent by the daemon: the sender already skips file copies when it reads its clipboard, so no receiver ever gets one. A received `text/uri-list` of local files is reported with `kind: "file"` | matches the code | n/a |
| C8 | F8 is tested as a hub restart on the same address (the author resends on reconnect), not an election failover between two device hubs | the election path is tested elsewhere; the feed only needs the same id to continue | add a failover case in Part 1b's network lab |
| C5 | The hub does not pass on an announce it would not forward anyway (older than its value, over the frame limit, clock skew, wrong author) | nobody should wait for a frame that will not come | same |
| C9 | B77 is fixed by refusing the write (clear error naming python-xlib), not by starting the helper some other way | small and safe; the helper already serves big images when python-xlib is there | revert `1d13a57` |
| C10 | PR #4's design branch merged into this branch | the code implements it and the docs link to it; if PR #4 merges first this merge adds nothing | `git revert -m 1 6e21d64` |
| C11 | The Android state frame now carries `mime` in its clear header, as laptop frames do | the announce and the hub's flow events need it; old receivers ignore unknown header keys | the `mime` lines in `Wire.kt` and `SyncState.kt` |
| C12 | Copied the main checkout's git-ignored `android/app/libs/tsbridge.aar` (built 2026-12-08) into the worktree to build | it is not in git; only read from the main checkout | delete it from the worktree |
| C13 | Win11Clip's `--slow` uses the image helper in the test daemons (python-xlib copied into the sandbox) | without it the 5.9 MB image is refused (B77) | Win11Clip record, W4 |
| C14 | The 1 s goal is checked as is, not loosened, and the misses are reported | that is the goal in the item | n/a |

## Conflicts for Part P (found with `git merge-tree`, not resolved)

All from both sides adding code at the same place (new message names, new handlers, new README rows): keep both.

| Branch | Files with conflicts (hunks) |
|---|---|
| PR #2 `fix/small-bugs-failure-tests` | `README.md` (2), `clipsync/daemon.py` (1), `clipsync/engine.py` (1), `docs/experiments/STATUS.md` (1), `docs/project/10-roadmap-and-decisions.md` (1) |
| `feat/easy-setup` | `meshcore/hub.py` (5), `meshcore/link.py` (2), `meshcore/messages.py` (2: the `coming_*` names next to `pair_*` and `group_*`), `meshcore/node.py` (2), `tests/acceptance/test_meshcore_groups.py` (1: the stdlib allowlist), `README.md` (1), `docs/experiments/STATUS.md` (1) |

Auto-merged without conflict: `clipsync/clipboard.py`, `clipsync/control.py`, `clipsync/state_transport.py`,
`android/.../HubClient.kt`, handbook files `06`, `08`, `09`, `14`.

## NEEDS_HARSH

Nothing blocks. To decide when convenient: O17 (an older clip that loses to a newer one: keep it in history?) and
O18 (a hash on the local feed), both in `10`; and the review of this PR and Win11Clip#23.

## Revert

Nothing was installed or deployed. Do not merge `feat/incoming-signal` (here and in Win11Clip), or `git revert` its
commits. The live daemon, the box hub, the phones and the installed Win11Clip were never touched.
