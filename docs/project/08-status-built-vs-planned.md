# 08. Status: built, verified, designed, missing

**Current as of 2026-12-30**, branch `main` at `132b448` (checked by the cleanup run on `cleanup/2026-12`). Update
this file after every run: change the table, do not stack dated paragraphs (the per-run detail lives in
`docs/experiments/`; the running list is `docs/experiments/STATUS.md`).

## 1. Now

| What | State | Source |
|---|---|---|
| `main` | All feature branches up to 2026-12-24 are merged: images in native format, timing and network fixes (B52, B53, B58, B62 to B68), startup clipboard rule (B68), failback without the wait, delivery acks, built-in helper and Tailscale, status feed and routing | `2026-12-24-startup-failback-tablet.md` |
| Installed | Box hub and both laptop daemons on `555e929` (= `main` code); tablet on the 2026-12-24 build; A55 on the 2026-12-18 build | `2026-12-24-deploy-main.md`, `deploy/README.md` |
| Tests on `main` | 3.12: 755 passed; 3.13: 745 passed, 10 skipped (no Pillow); Kotlin: 204 tests, 0 failed, 2 skipped (JDK 21) | `2026-12-30-cleanup.md` (baseline) |
| Verified on devices | Text both ways laptop and tablet, image to the tablet, old laptop to main laptop and tablet (2026-12-24, through the box); echo test Always PNG / Always JPEG on the tablet; B53 on real Wi-Fi | `2026-12-24-*.md` |
| Not verified | The A55 on this build; the failback change between real machines on a real network drop; Harsh's two hand paste checks | same |
| Open draft PRs (not on `main`) | #1 UX audit (docs), #2 small bugs and removal of the legacy single relay, #3 M3 Expressive audit (docs), #4 incoming-feed design (docs), #5 build plan (docs), #6 incoming feed signal, #7 helper mode only changes when the user picks it (B71), and this cleanup | `gh pr list` |
| Open bugs | `09-known-issues-and-exceptions.md` | |

## 2. Test results

| Suite | Result | When |
|---|---|---|
| Python 3.12, websockets 10.4, Pillow | 755 passed, 3 of 3 clean runs | 2026-12-24 gate; again 2026-12-30 (cleanup run) |
| Python 3.13, websockets 15.0.1, no Pillow (box-like) | 745 passed + 10 skipped (no Pillow), 3 of 3 clean | 2026-12-24 gate; again 2026-12-30 |
| Kotlin unit tests (JDK 21) | 204 tests, 0 failed, 2 skipped | 2026-12-24; again 2026-12-30 |
| Go (`android/tsbridge`) | 5 passed | 2026-12-08 (no Go on the main laptop since) |
| Android to Python interop check | 4 of 4 in both environments | 2026-12-05 |
| Smoke (relay + two members, loopback) | PASS, `TEXT-RETRY 0`, `FAILOVER-RETRY 0`, 2.48 s | 2026-12-05 |
| Frozen acceptance suites | coordination, groups, hub, LAN (L1 to L11), state (S1 to S14), daemon, peer, resilience, deploy smoke, clipsync-on-meshcore | green in every run above |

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
| Native image format, one item with a PNG copy; Always PNG / JPEG | done (merged 2026-12-24) | Echo and timing checked on A55, tablet, laptop; echo test again on the 2026-12-24 build (tablet): PASS; real-app paste owed |
| Image shrink both sides (6,000,000 bytes; 16 MB on `fix/image-sync-and-ui`) | done | Laptop side checked on the real clipboard with a loopback peer; phone side on device |
| Hub election, failover, automatic failback to preferred relay | done | TESTED loopback; checked 2026-12-05 with the real phone and two hubs on one laptop (after B29, B30); **two real machines never** |
| Groups and mom's isolated group | done | TESTED; example config only, nothing installed |
| LAN discovery / hotspot | done | TESTED loopback; real hotspot test owed |
| State channel (no lost copy in handover) | done | TESTED (S1 to S14, smoke) |
| Deploy units | written | `systemd-analyze verify` only |
| TV box relay | **installed and running** on 100.102.147.28:48765 (2026-12-06, `box_check.py` PASS) | VERIFIED: 24/24 live checks with a probe member (text, PNG, rules, pause, failover and hand-back, colours stable). Phone not checked |
| Installer (`deploy/box/install.sh`) | done | VERIFIED 2026-12-06: dry run, `--apply` twice (first run failed its own check, B36), `INSTALL OK` |
| Status feed: roster with stable colours, flow events, `status` / `subscribe` | done (merged 2026-12-06) | TESTED; **VERIFIED live** against the box and the laptop daemon. The Android app does not use it yet. No UI |
| Routing: per-device `send_to` / `receive_from`, `to` list in the frame, pause | done (merged 2026-12-06) | TESTED; VERIFIED live on the laptop and the box hub. Legacy relay transport cannot address (B38) |
| `phone_configure.py --fallback-config` | done (merged 2026-12-06) | TESTED with a fake adb; **not run on the real phone** |
| Android Quick Settings tiles, boot receiver, Keystore | built | **never run** |
| Android: back to the preferred hub after a working link drops | done (B30) | VERIFIED 2026-12-05 |
| Android: probing for the preferred hub while connected, discovery | **not built** | |
| Panel (graph UI), naming service, hub view | **designed only** (`docs/design/status-protocol.md` has the spec) | |
| Challenge-response auth (B4) | **not built** | |
| Re-copy dedupe (`ignore-next`, `send`, exact/memory/off) | built (laptop daemon) | TESTED 2026-12-05; **VERIFIED 2026-12-05 on the real phone** (laptop to phone, checks a to f) |
| File-copy format ignore | built (B22) | **VERIFIED 2026-12-05** in the real Files app on the real session (check f) |
| Win11Clip: `ignore-next` before a paste | built on its branch `feat/clipsync-ignore-next` | TESTED, live daemon check 2026-12-05; **not installed**; a paste from the popup not verified |
| GIF stays GIF through the phone (B20) | done | VERIFIED 2026-12-05 (debug-tool clip) |
| Service restarts after an app update (B26) | done | VERIFIED 2026-12-05 |
| Files, contacts, Quick-Share-style transfer | **not built** | wire kind reserved |
| Windows / macOS / iOS | **not built** | experimental later |
| Age limit on hub's stored value | **not built** | on STATUS to-do |

## 4. Roadmap phases (from `docs/design/target-architecture-and-roadmap.md`) and where we are

| Phase | What | State |
|---|---|---|
| P0 | websockets API port, new ports, preflight | DONE on branch (B1, B2, B3); plus P0b (B7, B8), P0c (B9) |
| P1 | Android v0 laptop to phone | DONE and VERIFIED on phone (text and images) |
| P2 | Phone to laptop hands-free | text VERIFIED; reboot/re-arm and battery tests owed; images with debug clips |
| P3 | Installer + relay on the TV box | DONE and VERIFIED 2026-12-06 (box check, live probe). Laptop uses it; phone not yet moved |
| P4 | Images both ways | verified with generated clips; real apps owed |
| P5 | Offline/hotspot profile + challenge-response auth | NOT STARTED |
| P6 | Mom's group install | NOT STARTED (needs her laptop + phone; tiles path) |
| P7 | Delete legacy single-relay path and duplicate crypto, archive merged branches | In draft PR #2 (`fix/small-bugs-failure-tests`), not merged; branch clean-up waits for Harsh |
| P8 | Files, contacts, Windows backend | NOT STARTED |

## 5. Phone results of the 2026-12-05 overnight run (history; newer device checks are in section 1)

Phone Galaxy A55 (serial `RZCX809Y0FT`), Android 16. Passed on the real phone: text both ways;
copy B then re-copy A; same item twice; `ignore-next`; `send`; password-like dummy text both ways;
images (PNG both ways, GIF stays GIF, phone WebP arrives as PNG); hub kill, failover and failback.
**Not run:** a file copy in the Files app (it could not be driven; passed on 2026-12-05 earlier, check f
of the re-copy run). Details and the one unexplained miss: `docs/experiments/2026-12-05-overnight-run.md`.
Hub on the laptop, port 48765, throwaway token and key in `~/.config/clipsync/phone-test.*`.
The run left the laptop daemon running as the transient user unit `clipsync-daemon`
(`systemctl --user stop clipsync-daemon`; it does not survive logout or reboot). Superseded 2026-12-07:
it is now a persistent, enabled user unit (see `11`); a reboot test is pending.

## 6. What Harsh still owes (manual checks; list of 2026-12-07, not re-checked since)

1. Real-app image checks: Chrome "Copy image", Samsung Gallery copy, screenshot copy, paste
   into WhatsApp (see `docs/research/android-device-tests.md`, "Images").
2. Gboard history re-copy test ("Test B").
3. Rest of the device test plan (steps 10 to 13 and 15 to 17) and Android plan T0 to T8 (T2 first).
4. Approve the Gortex MCP server on next `claude` start in the repo.
5. Move the phone to the box (`phone_configure.py ... --fallback-config`; needs adb and the phone on the tailnet).
6. Delete the test entries CC left in his Win11Clip history.
7. Install the Win11Clip build, link `scripts/clipsync-cli`, then paste an older item from the popup
   and check that it does not reach the phone.
8. Decide the merge (`merge-candidate/2026-12-05`).
9. Built-in helper (`feat/embedded-helper`): the 6-step needs-Harsh list in
   `docs/experiments/2026-12-06-embedded-helper.md` (wizard + pairing, check Running, one reboot,
   "Always allow" on a new network, report or switch back to Shizuku). Then decide the merge.
   2026-12-06 launch-fix run (`2026-12-06-helper-launch-fix.md`): the app's own Wireless-debugging launch,
   auto-restart after a kill and force-stop resume are now **seen on the phone** (already paired); the
   wizard UI, a fresh pairing, reboot and a new network are still not.

**VERIFIED 2026-12-07 (merged build on the A55):** built-in helper, text both ways and PNG to the phone through the box, force-stop recovery; Shizuku fallback read path (dry run). See `docs/experiments/2026-12-07-tls-close-and-phone-check.md`.
