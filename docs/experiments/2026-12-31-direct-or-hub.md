# 2026-12-31: direct or hub per clip (plan Part 1a, then 1b-d)

Done by Claude Code (Opus 5.5), unattended, work-queue item `clipsync-direct-or-hub-rule`, attempt 1.
Brief: build the direct-or-hub rule of [`../research/p2p-vs-hub.md`](../research/p2p-vs-hub.md) (research of the same
day, draft PR #10), behind a setting with "hub only" (today's behaviour) as the fallback. Harsh, 2026-12-31 06:03 IST:
"You don't need my permission for common sense things, man. Draft PR and all that." So the rule is decided as
recommended. Order: merge PR #10 into the plan branch, Part 1a (library cut), then 1b-d (peer links, the rule, fallback
to the hub) with the lab scenarios as tests. **No deploy in this run.**

## Run

| What | Value |
|---|---|
| Date | 2026-12-31 |
| Start / end | 07:14 IST / (running) |
| Laptop | Main, hostname `harsh`, HP Laptop 15-fd1xxx |
| CPU | Intel Core Ultra 7 155H, 16 cores, 22 threads |
| RAM | 22 GiB |
| OS | Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo | `clipsync-lab`, branch `clipsync-direct-or-hub-rule` (worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-direct-or-hub`; the main checkout was not switched) |
| Base commit | `9cd4bd5` = `origin/docs/clipsync-plan` after this run merged PR #10 (`58c42e9`) and `origin/main` (`e124d11`) into it |
| Head commit | the branch tip |
| Sandbox | `/tmp/w11c-sandbox.4WpEXG` (venvs, `wg` unpacked, logs) |
| Tools | Python 3.12.3 venv (websockets 15.0.1, cryptography, pytest 9, Pillow, python-xlib) for the suite; Python 3.13.17 venv (websockets 15.0.1) box-like; rootlesskit 3.4.0+dev; iproute2 6.1.0; wireguard-tools `wg` (Ubuntu package, unpacked, not installed); git 2.43.0; gh 2.45.0; Claude Code 2.1.358 |
| Not touched | the live clipsync daemon (`~/.local/share/clipsync-live-main`), the TV box hub, the tablet, the A55, `~/.config/clipsync`, other runs' worktrees, Harsh's rootless Docker |

## Done / To do / Bugs (kept from the start of the run)

**Done**
1. Read the plan (`15`, Part 1a, 1b, 1b-d), the research page and record, backlog 0 and 1, `coordination-v2.md` section
   2, the meshcore wire code.
2. PR #10 merged into `docs/clipsync-plan` (fast-forward, `58c42e9`), then `origin/main` (`e124d11`, B81 via PR #11)
   merged in, so the plan branch has today's code: `9cd4bd5`, pushed. Check before the push (PR #10 has no CI):
   Python 3.12 full suite 757 passed, 1 skipped (netlab module) in 281 s; `CLIPSYNC_NETLAB=1 tests/netlab` 3 passed
   in 3 of 4 runs (the first run failed; see N1).

**To do**
1. Part 1a: generic wire names, state and event channels, shared vectors; Kotlin `:meshcore` module.
2. Part 1b-d: peer links, the rule, fallback to the hub, a setting with "hub only".
3. Lab scenarios as tests; L1 reproduction; kill a peer mid-send; hub down.
4. Read-only box check (one try).
5. Docs (README, STATUS, plan, handbook), deploy plan with undo, draft PR, report.

**Bugs and findings**
* N1 (lab): the first `tests/netlab` run of the day failed with a Python traceback dump (timeout); the next three passed.
  Under investigation.
