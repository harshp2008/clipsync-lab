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

**To do**

* Gate: three clean runs on 3.12 and 3.13, Kotlin tests.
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

## Box backup

Made on the box before anything changed (box clock UTC, 08:31), then copied with `scp`:

| File | On the box | On the Main laptop | SHA-256 |
|---|---|---|---|
| Code, config, state, unit, drop-in, `nftables.conf` (53 entries) | `/root/clipsync-full-backup-20261231-pre-easy-setup.tar.gz` | `~/.config/clipsync/box/backup-2026-12-31-pre-easy-setup/` (dir 0700, files 0600; holds the hub token) | `a5725695…a92e4` both ends |
| Code only (`/opt/clipsync`, for the rollback one-liner) | `/root/clipsync-opt-backup-20261231-pre-easy-setup.tar.gz` | same folder | `4199f573…ad27c` both ends |

The copy was listed with `tar -tzf` and unpacked: all 35 `.py` files of the box's `/opt/clipsync` are byte for byte
the ones of `e124d11` (`wait_for_address.py` against `deploy/box/`). So the box ran `main` at `e124d11` before this run.
