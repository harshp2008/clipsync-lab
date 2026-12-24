# 2026-12-24: main (555e929) deployed to the box hub and both live laptops

Done by Claude in Claude Duet (not Claude Code: Claude Code was at its 5-hour usage limit), through the
MCP gateway, after Harsh's "Update clipsync" (2026-12-24 14:06 IST). No code change; deploy and checks only.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-24, 14:06 to 14:12 IST |
| Deployed | `main` at `555e929` (merges of fix/image-sync-and-ui, fix/timing-bugs-2026-12-23, fix/startup-failback-2026-12-23; record `2026-12-24-startup-failback-tablet.md`) |
| Ran from | Main laptop (HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H, 22 threads, 22 GiB RAM, Ubuntu 24.04.5, kernel 7.0.0-56) for the box and the main laptop; OLD-LAPTOP (ASUS VivoBook X521FL, i7-10510U, 7.1 GiB RAM, Ubuntu 26.04.1, kernel 7.0.0-56) for its own daemon |
| Tests | None re-run: main was gated (3.12 755 passed x3, 3.13 745 passed + 10 skipped x3, Kotlin, tablet echo test) |

## Per device

| Device | Before | After | How | Rollback |
|---|---|---|---|---|
| TV box hub (`clipsync-relay`) | 18 Dec build (`a69a2ce` line) | `555e929` | Backup `/root/clipsync-opt-backup-20261224-083655.tar.gz` (box clock UTC); bundle built with `scripts/box_bundle.sh` into `~/.config/clipsync/box/bundle-2026-12-24` (mode 700, holds the hub token), copied with `scp` as in `deploy/box/README.md`, extracted to `/root/clipsync-install-20261224`; dry run (`checks done`), `--apply`: 4 PASS + `INSTALL OK`; `scripts/box_check.py`: 2 PASS | `ssh root@100.102.147.28 'systemctl stop clipsync-relay && tar -C /opt -xzf /root/clipsync-opt-backup-20261224-083655.tar.gz && systemctl start clipsync-relay'` |
| Main laptop daemon (systemd --user `clipsync-daemon`) | ran from the repo folder `~/Documents/GITHUB PROJECTS/clipsync-lab` at `a69a2ce` | runs from a new detached worktree `~/.local/share/clipsync-live-main` at `555e929`, same `/usr/bin/python3` | unit's `WorkingDirectory` changed; old unit kept as `clipsync-daemon.service.bak-2026-12-24`; `daemon-reload`, restart | `cp ~/.config/systemd/user/clipsync-daemon.service.bak-2026-12-24 ~/.config/systemd/user/clipsync-daemon.service && systemctl --user daemon-reload && systemctl --user restart clipsync-daemon` |
| Old laptop daemon (device `old-laptop`) | worktree `~/.local/share/clipsync-live` at `a69a2ce` | same worktree at `555e929` (detached), same `.venv` | `git checkout --detach 555e929` in that worktree, restart | `git -C ~/.local/share/clipsync-live checkout --detach a69a2ce && systemctl --user restart clipsync-daemon` |

Why the main laptop's daemon moved to its own worktree: Claude Code runs switch branches in the repo folder,
and the live daemon must never change under them. The old laptop already worked this way (2026-12-24 02:00).

## Checks (14:07 to 14:12 IST)

| Check | Result |
|---|---|
| Both laptop daemons after restart | `active`; both logged `clipboard at the start not sent: the group already has a clip` (B68 fix live) |
| Main laptop -> tablet, text | PASS: tablet `hub clip received: text/plain, 35 bytes` at 14:08:31 |
| Tablet -> main laptop, text | PASS: main clipboard equals the tablet's test text |
| Main laptop -> tablet, image | PASS: 781-byte PNG, tablet `clipboard set: image/png` at 14:08:55 |
| Old laptop -> main laptop and tablet, text | PASS: main clipboard equals it; tablet received 32 bytes at 14:10:37 |
| B58 on the box | PASS: 0 `connection open` lines in the 60 s after both laptops ran the new code (was one every ~10 s; 26 in the 150 s that included the restarts and tests) |
| Box journal errors | 0 error/traceback lines in that window |

## Not verified

* Phone (A55) checks: the phone was not on any laptop's USB at 14:09, so old laptop <-> phone was not re-run
  on this build (it passed on 2026-12-24 02:01 on `a69a2ce`). The phone app was not changed.
* The failback change on a real network drop between real machines (tests and measurements only).
* Test clips `CLIPSYNC-TEST-*` are on the clipboards of the laptops and tablet (and may be in Win11Clip and
  Samsung Keyboard history).
