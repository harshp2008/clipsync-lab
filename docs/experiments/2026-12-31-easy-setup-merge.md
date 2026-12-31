# 2026-12-31: easy setup merged into main and deployed (box, then both laptops)

Work-queue item `clipsync-easy-setup-merge` (unattended, attempt 1), asked for by Harsh 2026-12-30 20:10 IST
("Clip saying yes to merge one step and update the sure, update whatever you want to update").
The branch was built by the run in [`2026-12-24-easy-setup.md`](2026-12-24-easy-setup.md); the plan's Part P
(`docs/project/15-build-plan.md` on PR #5 and #13) asks for this merge.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-31, 13:57 to 15:20 IST (usage-limit stop from about 14:30 to 14:53, nothing running) |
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

The other machines (OLD-LAPTOP read with the same commands through the gateway; the box from the B81 deploy record of
the same morning, PR #12, and `uname -r` today):

| | OLD-LAPTOP | TV box |
|---|---|---|
| Host | `harsh-patel-asus-vivobook`, ASUS VivoBook X521FL_S533FL | `rk3188-box` |
| CPU, RAM | Intel i7-10510U, 7.1 GiB | 4 x ARMv7, 2.0 GiB |
| OS, desktop, kernel | Ubuntu 26.04.1 LTS, GNOME Shell 50.1 (Wayland), 7.0.0-56-generic | Debian 13.8, none, 6.18.66-kiui-test21 |
| Python of the service | venv in the live worktree: 3.12.15, websockets 15.0.1, cryptography 51.0.1 | 3.13.5, websockets 15.0.1, cryptography 43.0.0 |

## Done / To do / Bugs (kept from the start of the run)

**Done**

* Read the records, the plan's Part P, the agent rules and the git log.
* Worktree from `origin/main`; tag `pre-easy-setup-merge-2026-12-31` pushed.
* Merge of `feat/easy-setup`: no conflicts (see "Merge").
* Box backup made and copied to the Main laptop; checksums equal (see "Box backup").
* Gate: three clean runs on 3.12 and 3.13, Kotlin tests, join check (see "Gate").
* Deploy: box 15:00, Main laptop 15:01, OLD-LAPTOP 15:03; a test clip after each (see "Deploy").
* Conflict check of the open branches against the new `main` (see "Open branches").
* README, STATUS, `08`, `09`, `10`, `11` to the merged and deployed state; the doc tests passed again (205).
* PR #14 opened ready and merged by a fast-forward of `main` to this branch (`e124d11..b12cc79`), 15:15. Note on PR #6.
* Tracker section appended to `~/Documents/project-tracker.md` ("2026-12-31 15:15 IST: clipsync one-step setup merged").

**To do**

* Later runs: a real join and a removal through the box; the A55's app; B82, B85.

**Bugs**

* B82 (open, from the B81 deploy) seen again after the box restart.
* B85 new, open: a manual-config laptop is listed as kind "other".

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

## Deploy

| Device | Before | After | How | Time (IST) |
|---|---|---|---|---|
| Box hub, unit `clipsync-relay` | `e124d11` (35 `.py` files compared) | `2dbb42a` (42 `.py` files compared by SHA-256 with the commit, 0 differ) | `scripts/box_bundle.sh ~/.config/clipsync/box/bundle-2026-12-31-easy-setup` (`relay.toml` checked equal to the box's first), tar file over `scp` (deleted with `shred` here and `rm` there), extracted to `/root/clipsync-install-20261231-easy-setup`; dry run `checks done`, no `WOULD REFUSE`; `--apply`: 4 PASS, `INSTALL OK`; `scripts/box_check.py`: 2 PASS | 15:00:13 to 15:00:38 |
| Main laptop, user unit `clipsync-daemon` | `e124d11` in `~/.local/share/clipsync-live-main` | `2dbb42a` there | backup to `~/.config/clipsync/backup-2026-12-31-pre-easy-setup/` (config, unit, `state/`), `git checkout --detach 2dbb42a`, restart | 15:01:41 |
| OLD-LAPTOP, user unit `clipsync-daemon` | `e124d11` in `~/.local/share/clipsync-live` | `2dbb42a` there | the same backup path on OLD-LAPTOP, `git fetch origin clipsync-easy-setup-merge`, `checkout --detach 2dbb42a`, restart | 15:03:16 |

The hub config, the unit, the drop-in and the firewall rule did not change (the installer rewrote the same unit and
found the rule). Not touched: the gateway's own service on the box (`mcpproxyd`), Tailscale, the phone, the tablet.

After its first start each new build wrote `identity.json` and `members.family-a.json` (0600) in its state directory
(`~/.local/state/meshcore/` on the laptops, `/var/lib/clipsync/` on the box): the group's signed device list began.

## Checks

The test clips are texts `CLIPSYNC-TEST easy-setup-merge <step> <unix time>` and one 64 x 64 noise PNG, put on a
laptop's clipboard with `wl-copy`; `clipsync subscribe` on the Main laptop showed who confirmed. No real clip was read
or sent.

| When | Clip | Result |
|---|---|---|
| Before (14:58:58), everything on `e124d11` | text from Main | `arrived` from OLD-LAPTOP (0.26 s), tablet (0.96 s), phone (2.04 s); OLD-LAPTOP's clipboard (`wl-paste` and `xclip`) equal to it |
| Box updated (15:01:10) | text from Main | `arrived` from phone and OLD-LAPTOP. The tablet was offline: B82 (below) |
| Main updated (15:02:23) | text from Main | `arrived` from phone, tablet, OLD-LAPTOP (all within 0.24 s) |
| OLD-LAPTOP updated (15:03:33) | text from OLD-LAPTOP | Main's clipboard equal to it |
| Same (15:04:35) | text from Main | `arrived` from phone, tablet, OLD-LAPTOP; OLD-LAPTOP's clipboard equal to it |
| Same (15:05) | PNG from Main (22,520 bytes on the wire) | `arrived` from tablet, phone, OLD-LAPTOP; OLD-LAPTOP's `image/png` has the same SHA-256 as the file (`3d136ead…02a5`) |

Times are from one try each, under the load of the other runs, not measurements.

| Other check | Result |
|---|---|
| `clipsync devices` on Main and on OLD-LAPTOP | `laptop`, `old-laptop` and `tablet` are in the signed list; `phone`, `box-check`, `claude-probe` show "manual config: not in the signed list" (as designed: the A55 runs an old app) |
| Box journal from the restart to 15:06 | 0 lines with error, warning or traceback; one `403` at 09:30:46 UTC, the wrong-token half of `box_check.py` |
| OLD-LAPTOP journal from its restart | no warning or error |
| Both laptop daemons at start | `clipboard at the start not sent: the group already has a clip` (B68 rule), `Hub changed from None to relay` |

## Bugs

| ID | What | State |
|---|---|---|
| B82 | After the box hub restart the tablet stayed on the Main laptop's standby hub (offline for the group at 15:01:10) until the Main daemon restarted at 15:01:41; then it was back on the box | OPEN (from the B81 deploy; seen again) |
| B85 | A laptop with a manual config (no `kind`) lists itself in the signed device list as kind "other" (`clipsync devices`: "Laptop (other)", "Old laptop (other)"), while `clipsync status` says "laptop". `meshcore/membership.py` writes `cfg.kind or "other"` | NEW, OPEN, display only. Not fixed here: this item ships the merged code as gated |

No other bug was found. B84 did not fail in the six gate runs.

## Open branches against the new `main`

Checked with `git merge-tree --write-tree` against this branch (= the new `main`); nothing was merged.
**`feat/incoming-signal` (PR #6, the `clipsync-part0-incoming` run's branch) conflicts** in `meshcore/hub.py`,
`meshcore/link.py`, `meshcore/messages.py`, `meshcore/node.py`, `tests/acceptance/test_meshcore_groups.py` (G7
allowlist), `README.md` and `docs/experiments/STATUS.md`. Noted on PR #6. The full table for every open PR is in
`STATUS.md` ("Open pull requests"); only PR #7 (`clipsync-shizuku-mode`) merges cleanly.

## Choices and how to undo them

| Choice | Why | Undo |
|---|---|---|
| Only `feat/easy-setup` merged, not PR #2 | The item names this branch; the conflicts that its record and Part P name are with PR #2, so there were none to resolve here | Merge PR #2 in its own run |
| Deployed the gated merge commit `2dbb42a` before it was on `main`, then fast-forwarded `main` to this branch | One push puts code and true docs on `main` together; the code on the devices is the commit that `main` holds | none needed |
| Fast-forward push of `main` (no merge commit of a PR) | `2dbb42a` already is the merge commit; a second one would add nothing | `git revert -m 1 2dbb42a` |
| PR opened ready, not draft | The item asks for the merge; a draft cannot be merged. Harsh's CLAUDE.md asks for ready PRs | none |
| B81 to B84 rows copied into `09` on `main` from PR #12 | `main`'s ledger stopped at B70 while B82 was seen again today | PR #12 takes `main`'s rows when it is merged |
| No commit trailers, no session links | Harsh's CLAUDE.md and `13-agent-rules.md` | none |
| B85 recorded, not fixed | The item ships the merge as gated to three live machines | Fix in its own run |

## Undo

Box (needs the desktop's SSH agent: `export SSH_AUTH_SOCK=/run/user/1000/keyring/ssh`):

```bash
ssh root@100.102.147.28 'systemctl stop clipsync-relay && tar -C /opt -xzf /root/clipsync-opt-backup-20261231-pre-easy-setup.tar.gz && systemctl start clipsync-relay'
```

The full backup (code, config, state, unit, drop-in, `nftables.conf`) is next to it on the box and in
`~/.config/clipsync/box/backup-2026-12-31-pre-easy-setup/` on the Main laptop. The new modules the old code does not
have stay in `/opt/clipsync` after that `tar`; they are never imported by it. `members.family-a.json` in
`/var/lib/clipsync` is ignored by the old code.

Main laptop:

```bash
git -C ~/.local/share/clipsync-live-main checkout --detach pre-easy-setup-merge-2026-12-31 && systemctl --user restart clipsync-daemon
```

OLD-LAPTOP:

```bash
git -C ~/.local/share/clipsync-live checkout --detach pre-easy-setup-merge-2026-12-31 && systemctl --user restart clipsync-daemon
```

(OLD-LAPTOP has the tag once it runs `git fetch --tags`; `e124d11` works without it.) The old code ignores the new
`identity.json` and `members.family-a.json`; to undo them too, move them aside. In the repo: `git revert -m 1 2dbb42a`.
After undoing the box, check B82 (restart the Main laptop's daemon if a phone or tablet stays away).

## Incidents

* The command guard refused three commands: a clean-up `rm -rf` of a sandbox subfolder held in a variable (left for the
  end-of-run clean-up instead), a script written with a redirect to a variable path (written with the edit tool
  instead), and an `eval` on OLD-LAPTOP (the values were read and typed out instead).
* One gateway command on OLD-LAPTOP stopped at a pager prompt (`git log` without `GIT_PAGER=cat`); it was stopped by its
  id and run again with the pager off.
* The session hit the usage limit after the gate (about 14:30 to 14:53); nothing was running then.

## Not verified

* A join, an approval or a removal through the box, or between the two real laptops.
* The A55 on the new hub with its old app beyond receiving texts and the image (it confirmed them).
* Phone or tablet to laptop on this build (not driven: the phone and tablet are not on this laptop's USB).
* `scripts/install.sh` on a fresh machine.

## Left behind

* The last clip on every device is the test text `CLIPSYNC-TEST easy-setup-merge final 1798710133` (15:12, confirmed
  by phone, tablet and OLD-LAPTOP). Its `wl-copy` process on the Main laptop stays as the clipboard owner until the next copy, as `wl-copy` always does. Test texts and one noise PNG went to the group;
  the phone's and tablet's keyboard clipboard history may hold them.
* Kept for undo: the box backups and `~/.config/clipsync/box/bundle-2026-12-31-easy-setup` (mode 700, holds the hub
  token), `~/.config/clipsync/backup-2026-12-31-pre-easy-setup/` on both laptops, `/root/clipsync-install-20261231-easy-setup` on the box.

## Tracker entry

Appended to `~/Documents/project-tracker.md` on the Main laptop (section "2026-12-31 15:15 IST: clipsync one-step
setup merged into main and deployed").
