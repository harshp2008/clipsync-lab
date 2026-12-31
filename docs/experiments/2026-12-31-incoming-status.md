# 2026-12-31: incoming-transfer status feed, the clipsync half for Win11Clip's placeholder tiles

Unattended Claude Code run (work-queue item `clipsync-incoming-status`, attempt 1). The item asks for a
local status feed of clips on their way (design, build with tests, a tiny test client, a record). The
feed was already designed (2026-12-25, draft PR #4) and built (2026-12-30, draft PR #6, branch
`feat/incoming-signal`), but PR #6 no longer merged with `main` after the easy-setup merge (PR #14).
This run brings it onto today's `main` and adds what the item asks for that PR #6 did not have.
Nothing live was touched: no live daemon, hub, box, phone, tablet or installed Win11Clip.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-31, 16:08 IST to (running) |
| Laptop | Main: hostname `harsh`, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (16 cores, 22 threads), 22 GB RAM (`MemTotal` 24,008,112 kB), Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo, branch | `clipsync-lab`, branch `clipsync-incoming-status` in its own worktree `../clipsync-lab-wq-incoming-status`, from `origin/main` `c5a07a4` |
| Head | (filled at the end) |
| Tools | Python 3.12.3, pytest 7.4.4, websockets 10.4 |
| Load at start | load average 8.26 / 5.89 / 4.68, 14 `claude` processes (other runs busy) |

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
   cases (`13ee2bd`). B86 found and logged (open).

**To do**
* Docs: design status, reader guide, README, STATUS, handbook, backlog; final gate; PR.

**Bugs found**: B86 (open): a copy on a laptop made while a clip from another device is being written there
is lost (details in Bugs below).
