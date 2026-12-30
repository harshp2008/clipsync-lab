# 2026-12-30: incoming signal and Win11Clip end to end (build plan Part 0)

Unattended Claude Code run (work-queue item `clipsync-part0-incoming`, attempt 1). Builds Part 0 of
`docs/project/15-build-plan.md` (branch `docs/clipsync-plan`, draft PR #5) from the design
`docs/design/incoming-status-feed.md` (draft PR #4). Nothing live was touched: no live daemon, hub,
box, phone, tablet or installed Win11Clip.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-30, 08:56 IST to (running) |
| Laptop | Main: hostname `harsh`, HP Laptop 15-fd1xxx (`/sys/class/dmi/id/product_name`), Intel Core Ultra 7 155H, 22 threads, 22 GB RAM (`MemTotal` 24,008,112 kB), Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo, branch | `clipsync-lab`, `feat/incoming-signal` in its own worktree `../clipsync-lab-wq-incoming`, from `origin/main` `132b448` |
| Head | (running) |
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

**To do**
6. Android: announce sends after `coming_ready` (PR #4 Q3), Kotlin tests.
7. Win11Clip: read the new `incoming` event; `--slow` check made a real check; live harness with a 5.9 MB image.
8. F2 (B77) if small.
9. Docs: design status, status-protocol, handbook files (`08`, `09`, `10`, `06`), README, STATUS, experiments index,
   tracker. Final gate.

**Bugs found**: none yet.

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

## Conflicts for Part P

(filled in at the end of the run)
