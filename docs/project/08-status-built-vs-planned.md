# 08. Status: built, verified, designed, missing

Snapshot date: **2026-12-06** (box rows and note; the rest 2026-12-05), repo `~/Documents/GITHUB PROJECTS/clipsync-lab`, branch
`feat/overnight-fixes` (from `feat/recopy-dedupe` @ `6094ae6`). **Update this file after every run.**
Run-by-run detail: `docs/experiments/STATUS.md` and the dated files in `docs/experiments/`.

**2026-12-06:** the chain below is merged into local `main`, not pushed. The TV box install (`feat/tvbox-install`) is merged too (`37d972f`) and **installed and checked on the box** (B36 found and fixed on the way). `feat/status-routing` (`3393f11`: status feed, routing rules, pause, `--fallback-config`) is **not merged**. Python 3.12: 635 passed, three runs; 3.13 venv: 629 passed, 6 skipped, three runs. Records: `docs/experiments/2026-12-06-status-routing.md`, `2026-12-06-tvbox-install-prep.md`.

**2026-12-08:** `feat/helper-offline-fallback` is merged into local `main` (`815f4b7`). `feat/ordering-and-acks` (not
merged) is **built and checked on the tablet**: read before overwrite, delivery acks v1 (hub, laptop, app), kind
`tablet`. Box hub and laptop daemon run it. Python 3.12: 659 passed x3; 3.13: 653 passed, 6 skipped x3; Kotlin 146
passed, 2 skipped. Not verified: acks on a flaky real network, tablet to laptop through the box. Record:
`docs/experiments/2026-12-08-ordering-and-delivery-acks.md`.

**2026-12-18:** `fix/image-sync-and-ui` (off `feat/embedded-tailscale`, revert tag `pre-images-and-ui-2026-12-18`,
not merged) is **built and checked on the A55, the tablet, the laptop and the box hub**: images keep their native
format and land as one clipboard item that also offers PNG (Original / Always PNG / Always JPEG), 16 MB limit,
"Syncing image" notice after 1 s, own writes never sent back (echo test passed with Always PNG and JPEG). Python 3.12:
689 passed x3; Kotlin 192 passed, 2 skipped. Not verified: paste in real apps (Brave, a PNG-only phone app), Samsung
Keyboard history showing one entry, laptop desktop notice. Record: `docs/experiments/2026-12-18-images-and-ui.md`.

**2026-12-18 (fix run, later):** the review's must-fix and should-fix 1 to 6 are done, the hub no longer deflates
frames per receiver (D9), and B60 and B61 are fixed (not merged). 8 MB images now take about 13 to 14 s both ways
(were 36.5 s and 26.7 s), 2 MB about 3.4 s (was 6.3). The phone still sends at most 9 MB (OkHttp's 16 MiB queue).
Laptop desktop notice, one item with JPEG + PNG, and one Win11Clip entry are now verified. Python 3.12: 705 passed x3;
3.13: 695 passed, 10 skipped (no Pillow) x3; Kotlin 199 tests, 0 failed, 2 skipped. Not verified: Brave and a PNG-only phone app (need Harsh), echo test on this build
(reaches the A55). Record: `docs/experiments/2026-12-18-fix-run.md`.

**2026-12-23:** `fix/timing-bugs-2026-12-23` (off `fix/image-sync-and-ui`, revert tag `pre-timing-bugs-2026-12-23`, not
pushed, not merged, installed nowhere) is **TESTED** in Python on loopback only: B52, B53, B58 and B62 to B66 fixed, B47 and B11
likely fixed. Python 3.12: 724 passed x3; 3.13: 714 passed, 10 skipped (no Pillow) x3. The Android fixes for B53 and
B67 are written but **not built**. Not verified: the real box, real Wi-Fi, the phones. B68 needs a decision.
Record: `docs/experiments/2026-12-23-timing-bugs.md`.

**2026-12-24:** `fix/startup-failback-2026-12-23` (off `fix/timing-bugs-2026-12-23`, revert tag
`pre-startup-failback-2026-12-23`): B68 fixed (decision 27) and failback without the wait when alone on one's own hub
(decision 28), both **TESTED** on loopback; a clip after a 75 or 100 s network drop now about 1 s (was 37 to 39 s).
Python 3.12: 755 passed x3; 3.13: 745 passed, 10 skipped x3; Kotlin 204 tests, 0 failed, 2 skipped. Android B53 and
B67 built; the tablet runs the new build: echo test with Always PNG and Always JPEG **VERIFIED** on the tablet (isolated
test group), B53 **VERIFIED** on real Wi-Fi (clip about 1.1 s after the network returns). **Merged into `main`** with
`fix/image-sync-and-ui` and `fix/timing-bugs-2026-12-23` (revert tag `pre-merge-2026-12-23`). The live laptop daemon,
the box and the A55 still run older code. Record: `docs/experiments/2026-12-24-startup-failback-tablet.md`.

**2026-12-24 (easy setup):** `feat/easy-setup` (off `main` at `555e929`, revert tag `pre-easy-setup-2026-12-24`, pushed,
not merged): join with a code, installer, signed device list, revoke with a new key. **TESTED** on loopback with real
daemons; the app's join, new key and removal **VERIFIED** on the tablet in a throwaway group. Python 3.12: 827 passed,
1 skipped x3; 3.13: 817 passed, 11 skipped x3; Kotlin 215 tests, 0 failed, 3 skipped. Not verified: a real `apt` install,
the box, two real laptops, the A55. The box and both laptops run `main` (`555e929`), the tablet this branch, the A55 the
2026-12-18 code. Record: `docs/experiments/2026-12-24-easy-setup.md`.

**2026-12-31 (merged and deployed):** `feat/easy-setup` is **merged into `main`** (`2dbb42a`, on top of the B81 fix
`e124d11`; revert tag `pre-easy-setup-merge-2026-12-31`). Gate: 3.12 829 passed, 1 skipped x3; 3.13 819 passed,
11 skipped x3; Kotlin 215 tests, 0 failed, 2 skipped. **Deployed** to the box hub, the Main laptop and OLD-LAPTOP;
test texts and a test image arrived on every device. Both laptops and the tablet listed themselves in the signed device
list (**VERIFIED** on the real group). Still not verified: a join or a removal through the box, two real laptops joining
each other, a real `apt` install, the A55. Record: `docs/experiments/2026-12-31-easy-setup-merge.md`.

## 1. Branches (state on 2026-12-05, before the merge)

```
main (475b700 era; still has the election/link deadlock B8)
 -> diag/clipsync-audit-2026-12-04
 -> fix/p0-websockets-and-ports
 -> fix/p0b-flakes-and-preflight
 -> fix/p0c-restart-loop-and-sigterm
 -> feat/android-spike
 -> feat/images-and-b14
 -> feat/phone-verify-b17
 -> feat/recopy-dedupe
 -> feat/overnight-fixes      <- you are here
merge-candidate/2026-12-05    = main with feat/overnight-fixes merged (--no-ff); main is untouched
```

**Merging this chain brings the deadlock fix to `main`. Do it before the TV box runs
anything.** Older branches (`integration/*`, `agy/*`) are history; `integration/relay` is superseded
and can be archived. The chain was reviewed on 2026-12-05 and the merge candidate is ready; Harsh decides (commands in
`docs/experiments/2026-12-05-overnight-run.md`).

## 2. Test results

| Suite | Result | When |
|---|---|---|
| Python, 3.12 + websockets 10.4 | 563 passed, 3 of 3 clean runs | 2026-12-05 |
| Python, 3.13 + websockets 15.0.1 + cryptography 43 | 557 passed + 6 skipped (no Pillow), 3 of 3 clean | 2026-12-05 |
| Kotlin unit tests | 51 passed + 1 skipped | 2026-12-05 |
| Android to Python interop check | 4 of 4 in both environments | 2026-12-05 |
| Smoke (relay + two members, loopback) | PASS, `TEXT-RETRY 0`, `FAILOVER-RETRY 0`, 2.48 s | 2026-12-05 |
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
| Native image format, one item with a PNG copy; Always PNG / JPEG | done (merged 2026-12-24) | Echo and timing checked on A55, tablet, laptop; echo test again on the 2026-12-24 build (tablet): PASS; real-app paste owed |
| Image shrink both sides (6,000,000 bytes; 16 MB on `fix/image-sync-and-ui`) | done | Laptop side checked on the real clipboard with a loopback peer; phone side on device |
| Hub election, failover, automatic failback to preferred relay | done | TESTED loopback; checked 2026-12-05 with the real phone and two hubs on one laptop (after B29, B30); **two real machines never** |
| Groups and mom's isolated group | done | TESTED; example config only, nothing installed |
| Join with a code, `clipsync approve` | done, in `main` 2026-12-31 | TESTED (three daemons on one laptop); VERIFIED 2026-12-24 tablet to laptop. Box and two real laptops: not yet |
| Device list, revoke with a new key, join again | done, in `main` 2026-12-31 | TESTED; VERIFIED 2026-12-24 with the tablet; the list VERIFIED on the real group 2026-12-31 (both laptops, tablet) |
| `scripts/install.sh` | done, in `main` 2026-12-31 | TESTED without `apt`; `--relay` only as a dry run |
| Approve, revoke, QR scanner in the app; a setup window on the laptop | **not built** | |
| LAN discovery / hotspot | done | TESTED loopback; real hotspot test owed |
| State channel (no lost copy in handover) | done | TESTED (S1 to S14, smoke) |
| Deploy units | written | `systemd-analyze verify` only |
| TV box relay | **installed and running** on 100.102.147.28:48765 (2026-12-06, `box_check.py` PASS) | VERIFIED: 24/24 live checks with a probe member (text, PNG, rules, pause, failover and hand-back, colours stable). Phone not checked |
| Installer (`deploy/box/install.sh`) | done | VERIFIED 2026-12-06: dry run, `--apply` twice (first run failed its own check, B36), `INSTALL OK` |
| Status feed: roster with stable colours, flow events, `status` / `subscribe` | built on `feat/status-routing` | TESTED; **VERIFIED live** against the box and the laptop daemon. The Android app does not use it yet. No UI |
| Routing: per-device `send_to` / `receive_from`, `to` list in the frame, pause | built on `feat/status-routing` | TESTED; VERIFIED live on the laptop and the box hub. Legacy relay transport cannot address (B38) |
| `phone_configure.py --fallback-config` | built on `feat/status-routing` | TESTED with a fake adb; **not run on the real phone** |
| Android Quick Settings tiles, boot receiver, Keystore | built | **never run** |
| Android: back to the preferred hub after a working link drops | done (B30) | VERIFIED 2026-12-05 |
| Android: probing for the preferred hub while connected, discovery | **not built** | |
| Incoming-transfer status feed (placeholder tiles in Win11Clip) | **built and tested** 2026-12-30 on `feat/incoming-signal` (meshcore early signal, daemon feed, Android announce; Win11Clip PR #23); **on top of today's `main`** 2026-12-31 on `clipsync-incoming-status` with the reference reader `clipsync incoming` and a live check with separate processes. Not merged, not installed (records `2026-12-30-incoming-signal.md`, `2026-12-31-incoming-status.md`; design `docs/design/incoming-status-feed.md`, readers `docs/design/incoming-feed-readers.md`) | Harsh reviews and merges `clipsync-incoming-status` (it contains PR #6) |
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
| P7 | Delete legacy single-relay path and duplicate crypto, archive merged branches | NOT STARTED |
| P8 | Files, contacts, Windows backend | NOT STARTED |

## 5. Latest verified phone results (2026-12-05, overnight run)

Phone Galaxy A55 (serial `RZCX809Y0FT`), Android 16. Passed on the real phone: text both ways;
copy B then re-copy A; same item twice; `ignore-next`; `send`; password-like dummy text both ways;
images (PNG both ways, GIF stays GIF, phone WebP arrives as PNG); hub kill, failover and failback.
**Not run:** a file copy in the Files app (it could not be driven; passed on 2026-12-05 earlier, check f
of the re-copy run). Details and the one unexplained miss: `docs/experiments/2026-12-05-overnight-run.md`.
Hub on the laptop, port 48765, throwaway token and key in `~/.config/clipsync/phone-test.*`.
The run left the laptop daemon running as the transient user unit `clipsync-daemon`
(`systemctl --user stop clipsync-daemon`; it does not survive logout or reboot). Superseded 2026-12-07:
it is now a persistent, enabled user unit (see `11`); a reboot test is pending.

## 6. What Harsh still owes (manual checks)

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
