# 08. Status: built, verified, designed, missing

Snapshot date: **2026-12-05**, repo `~/Documents/GITHUB PROJECTS/clipsync-lab`, branch
`feat/recopy-dedupe` (from `feat/phone-verify-b17` @ `75d9321`). **Update this file after every run.**
Run-by-run detail: `docs/experiments/STATUS.md` and the dated files in `docs/experiments/`.

## 1. Branches (none merged into `main` yet)

```
main (475b700 era; still has the election/link deadlock B8)
 -> diag/clipsync-audit-2026-12-04
 -> fix/p0-websockets-and-ports
 -> fix/p0b-flakes-and-preflight
 -> fix/p0c-restart-loop-and-sigterm
 -> feat/android-spike
 -> feat/images-and-b14
 -> feat/phone-verify-b17
 -> feat/recopy-dedupe        <- you are here
```

**Merging this chain brings the deadlock fix to `main`. Do it before the TV box runs
anything.** Older branches (`integration/*`, `agy/*`) are history; `integration/relay` is superseded
and can be archived. A merge-after-review run is queued (see `10`).

## 2. Test results

| Suite | Result | When |
|---|---|---|
| Python, 3.12 + websockets 10.4 | 574 passed, 3 of 3 clean runs | 2026-12-05 |
| Python, 3.13 + websockets 15.0.1 + cryptography 43 | 568 passed + 6 skipped (no Pillow), 3 of 3 clean | 2026-12-05 |
| Kotlin unit tests | 37 passed + 1 skipped | 2026-12-05 |
| Android to Python interop check | 4 of 4 in both environments | 2026-12-05 |
| Smoke (relay + two members, loopback) | PASS, `TEXT-RETRY 0`, `FAILOVER-RETRY 0`, failover 1.76 s | 2026-12-04 |
| Frozen acceptance suites | coordination, groups, hub, LAN (L1 to L11), state (S1 to S14), daemon, peer, resilience, deploy smoke, clipsync-on-meshcore | all green |

Rule: test flakes are timing flakes until proven otherwise; the flake rule bounds the fix
(prove timing, no product code, at most 3 tests, restart the 5-run count).

## 3. Feature matrix

Legend per `README.md`. "Real" = run on actual hardware.

| Capability | Code | Verified |
|---|---|---|
| Laptop text sync (xclip backend) | done | VERIFIED 2026-10-30 (real laptop) |
| Laptop to phone text | done | VERIFIED 2026-12-05 (A55) |
| Phone to laptop text, other app in front | done | VERIFIED 2026-12-05 (needs Shizuku running) |
| Images laptop to phone | done | VERIFIED 2026-12-05 (generated clips) |
| Images phone to laptop (content URI, JPEG, WebP, over 1 MB) | done | VERIFIED 2026-12-05 (debug-tool clips); **real apps not yet** |
| Image shrink both sides (6,000,000 bytes) | done | Laptop side checked on the real clipboard with a loopback peer; phone side on device |
| Hub election, failover, automatic failback to preferred relay | done | TESTED loopback only; real machines never |
| Groups and mom's isolated group | done | TESTED; example config only, nothing installed |
| LAN discovery / hotspot | done | TESTED loopback; real hotspot test owed |
| State channel (no lost copy in handover) | done | TESTED (S1 to S14, smoke) |
| Deploy units | written | `systemd-analyze verify` only |
| TV box relay | **not installed** | needs Harsh's yes (decision D3) |
| Installer (`install.sh`) | **not written** | |
| Android Quick Settings tiles, boot receiver, Keystore | built | **never run** |
| Android hub failback / discovery | **not built** | |
| Per-device routing, panel, naming service, events | **designed only** | |
| Challenge-response auth (B4) | **not built** | |
| Re-copy dedupe (`ignore-next`, `send`, exact/memory/off) | built (laptop daemon) | TESTED 2026-12-05; **VERIFIED 2026-12-05 on the real phone** (laptop to phone, checks a to f) |
| File-copy format ignore | built (B22) | **VERIFIED 2026-12-05** in the real Files app on the real session (check f) |
| Skip clips marked secret (laptop automatic sync) | built | TESTED 2026-12-05, also against a Qt clipboard owner in a virtual display. **Not run with a real password manager or the phone** |
| Win11Clip integration | clipsync side built (`06` section 5) | Win11Clip side **not built** |
| Files, contacts, Quick-Share-style transfer | **not built** | wire kind reserved |
| Windows / macOS / iOS | **not built** | experimental later |
| Age limit on hub's stored value | **not built** | on STATUS to-do |

## 4. Roadmap phases (from `docs/design/target-architecture-and-roadmap.md`) and where we are

| Phase | What | State |
|---|---|---|
| P0 | websockets API port, new ports, preflight | DONE on branch (B1, B2, B3); plus P0b (B7, B8), P0c (B9) |
| P1 | Android v0 laptop to phone | DONE and VERIFIED on phone (text and images) |
| P2 | Phone to laptop hands-free | text VERIFIED; reboot/re-arm and battery tests owed; images with debug clips |
| P3 | Installer + relay on the TV box | **NOT STARTED**, awaiting D3 |
| P4 | Images both ways | verified with generated clips; real apps owed |
| P5 | Offline/hotspot profile + challenge-response auth | NOT STARTED |
| P6 | Mom's group install | NOT STARTED (needs her laptop + phone; tiles path) |
| P7 | Delete legacy single-relay path and duplicate crypto, archive merged branches | NOT STARTED |
| P8 | Files, contacts, Windows backend | NOT STARTED |

## 5. Latest verified phone results (2026-12-05)

Phone Galaxy A55 (serial `RZCX809Y0FT`), Android 16. Helper runs as shell; text both ways;
images through the debug tool: URI image, JPEG, WebP, over 1 MB, phone-side shrinking, and the laptop-side
shrink. B17 and B19 fixed and checked. Hub on the laptop, bound 192.168.1.32, port 48765.
Tokens and key are throwaway in `~/.config/clipsync/phone-test.*`. A daemon must NOT be left
running before the next CC run (Ctrl+C it).

## 6. What Harsh still owes (manual checks)

1. Real-app image checks: Chrome "Copy image", Samsung Gallery copy, screenshot copy, paste
   into WhatsApp (see `docs/research/android-device-tests.md`, "Images").
2. Gboard history re-copy test ("Test B").
3. Rest of the device test plan (steps 10 to 13 and 15 to 17) and Android plan T0 to T8 (T2 first).
4. Approve the Gortex MCP server on next `claude` start in the repo.
5. Decide D3 (box packages and user).
6. Delete the test entries CC left in his Win11Clip history.
