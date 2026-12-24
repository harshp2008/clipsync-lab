# 2026-12-24: easy setup (join with a code, approve, installer, device list, revoke)

Done by Claude Code, unattended, from Harsh's prompt `CC-clipsync-easy-setup`.
Design: [`../design/easy-setup.md`](../design/easy-setup.md).

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-24, 13:07 IST to (running) |
| Model | Claude Opus 5.6 from 13:07, **Opus 5.5 from 13:43** (Harsh's rule of 24 Dec: 5.6 only when really needed), usage-limit stop at about 14:00, Opus 5.6 again from 16:30 |
| Branch | `feat/easy-setup`, pushed. Not merged, no release |
| Base | `main` at `555e929` (the startup-failback run had merged). `132b448` (docs only) merged in at 16:30 |
| Revert point | tag `pre-easy-setup-2026-12-24` (= `555e929`), pushed |
| Laptop | Main laptop, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, kernel 7.0.0-56-generic, Wayland |
| Environments | `.venv-3.12`: Python 3.12.3, websockets 10.4, cryptography 51.0.1. `.venv-3.13`: Python 3.13.17, websockets 15.0.1, no Pillow. System Python: cryptography 41.0.7 |
| Not touched | the live daemons on both laptops, the box, `~/.config/clipsync`, group `family-a`, the A55 |

## Progress

| Part | State | Commit |
|---|---|---|
| 1. Research and design | done | `9f25ff3` |
| 2. Pairing exchange (`meshcore/pairing.py`, `crypto.py`) | done, tested | `3a9ac79` |
| 3. Hub broker `/pair`, `enroll.py`, `Node.approve_join` | done, tested | `a59b9a3` |
| 4. `clipsync join`, `approve`, `setup`, `doctor`, QR code | done, tested | `b0bcc8a` |
| 5. End-to-end script, two daemons on Xvfb | passes | `c4cd264`, `934cda2` |
| 6. `scripts/install.sh` | done, tested without apt and without the relay step | `e814e59` |
| 7. Device log, `clipsync devices`, `clipsync revoke` with key rotation | next | |
| 8. Android: "Join a group", approve, device list | to do | |
| 9. Tablet check, then back to `family-a` | to do | |
| 10. Full gate, docs, tracker | to do | |

## Bugs

| No. | What | State |
|---|---|---|
| B70 | On an X11 desktop with both xclip and wl-clipboard installed, the automatic backend chose wl-clipboard, which cannot work without Wayland. The new installer puts both on every laptop | FIXED `c4cd264`, `test_b70_x11_desktop_with_both_tools_uses_xclip` |

## Incidents

* 13:43: the command guard held one command (a long Python script inside a shell command). It was not run; the
  same change was made with the edit tools.
* 13:55: the first three runs of `scripts/e2e_join.sh` left their six test daemons running, because the script
  stopped the wrong process id. Only those six were stopped by hand, their two sandboxes removed after a
  `findmnt` check, and the script fixed (`934cda2`).
* 13:54: the first full 3.12 suite (790 passed) overlapped edits. It does not count as a gate run.

## Test counts

| When | 3.12 | 3.13 | Kotlin |
|---|---|---|---|
| Base (record of the run before) | 755 passed | 745 passed, 10 skipped | 204, 0 failed, 2 skipped |

## NEEDS_DECISION

None so far.
