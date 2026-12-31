# 2026-12-31: easy setup merged into main and deployed (box, then both laptops)

Work-queue item `clipsync-easy-setup-merge` (unattended, attempt 1), asked for by Harsh 2026-12-30 20:10 IST
("Clip saying yes to merge one step and update the sure, update whatever you want to update").
The branch was built by the run in [`2026-12-24-easy-setup.md`](2026-12-24-easy-setup.md); the plan's Part P
(`docs/project/15-build-plan.md` on PR #5 and #13) asks for this merge.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-31, 13:57 IST to (running) |
| Model | Claude Opus 5.5 (Claude Code, unattended) |
| Repo | `harshp2008/clipsync-lab` |
| Work branch | `clipsync-easy-setup-merge`, worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-easy-merge` |
| Base | `main` at `e124d11` (B81 merged, PR #11) |
| Merged | `feat/easy-setup` at `20d5db6` |
| Revert tag | `pre-easy-setup-merge-2026-12-31` (= `e124d11`), pushed |
| Tools | git 2.43.0, gh 2.45.0, uv 0.13.5, OpenJDK 21 for Gradle |

## Laptop (Main)

Collected with `hostname`, `lscpu`, `free -h`, `lsb_release`, `gnome-shell --version`, `uname -r`.

| What | Value |
|---|---|
| Host | `harsh`, HP Laptop 15-fd1xxx |
| CPU | Intel Core Ultra 7 155H, 16 cores, 22 threads |
| RAM | 22 GiB |
| OS, desktop, kernel | Ubuntu 24.04.5 LTS, GNOME Shell 46.0, 7.0.0-56-generic |
| Test environments | `venv312`: Python 3.12.3, websockets 10.4, cryptography 51.0.1, Pillow 13.0.0, pytest 9.2.0. `venv313`: Python 3.13.17, websockets 15.0.1, cryptography 51.0.1, no Pillow, pytest 9.2.0. Both made fresh with `uv` in `/tmp/w11c-sandbox.UdcWOn` |

## Done / To do / Bugs (kept from the start of the run)

**Done**

* Read the records, the plan's Part P, the agent rules and the git log.
* Worktree from `origin/main`; tag `pre-easy-setup-merge-2026-12-31` pushed.
* Merge of `feat/easy-setup`: no conflicts (see "Merge").
* Box backup made and copied to the Main laptop; checksums equal (see "Box backup").
* Gate: three clean runs on 3.12 and 3.13, Kotlin tests, join check (see "Gate").

**To do**

* README and handbook to the merged state; PR; merge to `main`.
* Deploy: box, Main laptop, OLD-LAPTOP, with a test clip after each.
* Conflict check of the open branches against the new `main`.

**Bugs**

* None yet.

## Merge

`git merge --no-ff origin/feat/easy-setup` on top of `e124d11` merged without a conflict. The conflicts named by the
easy-setup record and Part P (`README.md`, `config.py`, `daemon.py`, two docs) are with PR #2
(`fix/small-bugs-failure-tests`), which this item does not merge. Since the branch left `main`, `main` gained only
B81 (`meshcore/link.py`, `tests/test_b81_link_inbox.py`). `link.py` merged by itself: B81 changes the frame loop
(a frame given to `on_payload` is not queued), easy-setup adds the `/pair` helpers and new message names at the top
of the file; neither touches the other's lines. The only test file of the frozen set the branch touches is
`tests/acceptance/test_meshcore_groups.py`: five new modules added to the G7 dependency allowlist (not S1 to S14).

## Gate (on the merge commit `2dbb42a`)

Each run is the whole suite once (`python -m pytest -q`, `PYTHONPATH` unset), one process, one run at a time: 3.12 run 1,
3.13 run 1, 3.12 run 2 and so on, 13:59 to 14:29 IST. Nothing else of this run was going on meanwhile. Load at the start
5.1 (another run's Go test suite), 14 `claude` processes.

| Run | 3.12 | 3.13 |
|---|---|---|
| 1 | 829 passed, 1 skipped, 295 s | 819 passed, 11 skipped, 307 s |
| 2 | 829 passed, 1 skipped, 283 s | 819 passed, 11 skipped, 310 s |
| 3 | 829 passed, 1 skipped, 278 s | 819 passed, 11 skipped, 298 s |

Skips as on the branch: the QR read-back test (needs OpenCV) on both, and 10 Pillow tests on 3.13. The counts are the
branch's (827 / 817) plus the two B81 tests from `main`. 3.13 has one warning, the same one in all three runs.

| Other check | Result |
|---|---|
| Kotlin `testDebugUnitTest` under `scripts/android_interop_check.py` (JDK 21, `tsbridge.aar` copied from `~/.local/share/clipsync-build-main`, it is not in git) | 215 tests, 0 failed, 2 skipped, 1 min 42 s; Python received 4 of 4, last clip confirmed |
| `scripts/android_join_check.py` (the app's join, two key changes and its removal against real Python nodes) | passed |
| The easy-setup and B81 test files with the live laptop's `/usr/bin/python3` (3.12.3, cryptography 41.0.7, websockets 10.4, pytest 7.4.4) | 73 passed |
| The same files in a box-like venv (3.13.17, cryptography 43.0.0, websockets 15.0.1) | 70 passed, 1 skipped (OpenCV) |

## Box backup

Made on the box before anything changed (box clock UTC, 08:31), then copied with `scp`:

| File | On the box | On the Main laptop | SHA-256 |
|---|---|---|---|
| Code, config, state, unit, drop-in, `nftables.conf` (53 entries) | `/root/clipsync-full-backup-20261231-pre-easy-setup.tar.gz` | `~/.config/clipsync/box/backup-2026-12-31-pre-easy-setup/` (dir 0700, files 0600; holds the hub token) | `a5725695…a92e4` both ends |
| Code only (`/opt/clipsync`, for the rollback one-liner) | `/root/clipsync-opt-backup-20261231-pre-easy-setup.tar.gz` | same folder | `4199f573…ad27c` both ends |

The copy was listed with `tar -tzf` and unpacked: all 35 `.py` files of the box's `/opt/clipsync` are byte for byte
the ones of `e124d11` (`wait_for_address.py` against `deploy/box/`). So the box ran `main` at `e124d11` before this run.
