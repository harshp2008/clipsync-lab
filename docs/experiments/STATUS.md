# clipsync STATUS (running list)

> Full handbook: [`docs/project/README.md`](../project/README.md). Keep it in sync with this file.

Every run updates this file: move items between sections, add the date and the run
record that changed them. Oldest history stays at the bottom.

Last updated: 2026-12-31 by `2026-12-31-incoming-status.md`.

**Test device is now the tablet: `R52X708AEHK` (SM-X616B, Android 16).** The A55 is left as it was.

## What runs where (2026-12-31)

| Device | Code | Since |
|---|---|---|
| TV box hub (`clipsync-relay`) | `main` at `2dbb42a` (easy-setup merge) | 2026-12-31 15:00 IST |
| Main laptop daemon (`~/.local/share/clipsync-live-main`) | `2dbb42a` | 2026-12-31 15:01 |
| OLD-LAPTOP daemon (`~/.local/share/clipsync-live`) | `2dbb42a` | 2026-12-31 15:03 |
| Tablet | the easy-setup debug app (2026-12-24) | 2026-12-24 |
| A55 | the 2026-12-18 app | 2026-12-18 |

## Open pull requests and how they merge with `main` (checked 2026-12-31 with `git merge-tree`)

| PR | Branch | Against `main` after the easy-setup merge |
|---|---|---|
| #13 | `clipsync-direct-or-hub-rule` | conflicts: `clipsync/config.py`, `meshcore/hub.py`, `messages.py`, `node.py`, the G7 test, `README.md` and docs |
| #12 | `docs/clipsync-b81-deploy` | conflicts in `README.md`, this file and `09`; its B81 to B84 rows are now in `09` on `main` |
| #9 | `docs/security-page` | conflicts in docs only |
| #8 | `cleanup/2026-12` | conflicts: `ConfigStore.kt`, `README.md`, docs |
| #7 | `clipsync-shizuku-mode` | clean |
| #15 | `clipsync-incoming-status` | from `main` `c5a07a4`: contains PR #6 with its conflicts resolved, so it merges cleanly. Against the others: #13 conflicts in `clipsync/config.py`, `meshcore/hub.py`, `link.py`, `messages.py`, `node.py`, the G7 test, `README.md`, docs; #2 in `clipsync/config.py`, `daemon.py`, `engine.py`, `README.md`, docs (all both sides adding code) |
| #6 | `feat/incoming-signal` | conflicts: `meshcore/hub.py`, `link.py`, `messages.py`, `node.py`, the G7 test, `README.md`, this file. Resolved in `clipsync-incoming-status` (PR #15), which contains it: merge that one instead |
| #5 | `docs/clipsync-plan` | conflicts in docs only |
| #4, #3, #1 | design and audit docs | conflict in this file only (#1 also `09`) |
| #2 | `fix/small-bugs-failure-tests` | conflicts: `clipsync/config.py`, `daemon.py`, `README.md`, docs (as the easy-setup record said) |

## DONE (2026-12-31, incoming feed onto `main`, reader and live check; `2026-12-31-incoming-status.md`, branch `clipsync-incoming-status`, draft PR #15)

* PR #6 (`feat/incoming-signal`) merged into a branch from today's `main`: seven conflicts, all both sides adding
  code, kept both. Nothing merged into `main`, nothing installed.
* `clipsync incoming`: the reference reader and test client of the feed (tiles in the sender's order, restart and
  reconnect rules); guide for Win11Clip `docs/design/incoming-feed-readers.md`.
* The headless `file` clipboard keeps images; `scripts/incoming_feed_live_check.py` runs the item's cases with
  separate daemon processes (one, three, a 15 MB image, write_failed, timed out then late, two senders, restart):
  7 of 7; `--serve` keeps a sandbox group up for Win11Clip's run.
* New tests: 29 (file backend 9, reader 16, cases at the real caps 3, live acceptance 1).

**To do:** Harsh: review and merge this branch (it replaces PR #6); O17, O18. **Bugs:** B86 new (open): a copy is
lost when a synced clip is written within one poll of it.

## DONE (2026-12-31, easy setup merged and deployed; `2026-12-31-easy-setup-merge.md`)

* Revert point: tag `pre-easy-setup-merge-2026-12-31` (= `e124d11`). `feat/easy-setup` merged without a conflict.
* Gate on the merge: 3.12 829 passed, 1 skipped x3; 3.13 819 passed, 11 skipped x3; Kotlin 215 tests, 0 failed,
  2 skipped; the app's join check passed.
* Box backed up (`~/.config/clipsync/box/backup-2026-12-31-pre-easy-setup/`, checksums equal), then the box hub, the
  Main laptop and OLD-LAPTOP updated. Test texts both ways between the laptops, to the phone and the tablet, and a
  test PNG (same SHA-256 on OLD-LAPTOP): all arrived. Both laptops and the tablet are now in the signed device list.

**To do:** a real join and a removal through the box; the A55 app update; B82 to B85. **Bugs:** B82 seen again (the
tablet stayed on the Main laptop's standby hub after the box restart until that daemon restarted); B85 new (a
manual-config laptop is listed as kind "other").

## DONE (2026-12-31, B81 fixed and deployed; record on PR #12, branch `docs/clipsync-b81-deploy`)

* B81 (members kept every received clip in memory) fixed in `meshcore/link.py`, merged as `e124d11` (PR #11), and
  deployed to the box and both laptops. B82 to B84 found there (ledger `09`).

## DONE (2026-12-30, incoming feed built, build plan Part 0; `2026-12-30-incoming-signal.md`, branch `feat/incoming-signal`, draft PR #6)

* meshcore early signal (`coming_sub`/`coming_ready`, `state_coming`, `state_dropped`, generic names), the daemon's
  `incoming` feed on `subscribe`, the Android app's announce, B77 fixed; Win11Clip reads it (Win11Clip PR #23) and
  its `--slow` live check passes with a 5.9 MB image (tile median 0.64 s, 9 of 10 runs within 1 s). Nothing installed.

**To do:** Harsh: review both PRs, O17, O18; Part P merges. **Bugs:** B77 and B78 fixed; none new open.

## DONE (2026-12-25, incoming-transfer status feed, design only; `2026-12-25-incoming-feed-design.md`, branch `docs/burn-clipsync-feed-design`, draft PR)

* Spec `docs/design/incoming-status-feed.md`: wire frames `coming_sub`/`coming_ready`, `state_coming`, `state_dropped`
  (meshcore, generic); local `incoming` events on the existing `subscribe` stream; states `sending`, `forwarding`,
  `writing`, `arrived`, `failed`, `timed_out`; restart, link/unlink, security, test plan. No code, 0 tests run.

**To do:** built 2026-12-30 (above). **Bugs:** none new.

## DONE (2026-12-24, easy setup; `2026-12-24-easy-setup.md`, branch `feat/easy-setup`, merged 2026-12-31)

* Revert point: tag `pre-easy-setup-2026-12-24` (= `555e929`).
* A new device joins with one command (or the app's "Join a group") and one approval: it shows a code, a device of the
  group types it (`clipsync approve`). No key or config file is copied by hand. Design: `docs/design/easy-setup.md`.
* `scripts/install.sh` (laptop, `--relay`, `--new-group`), `clipsync join`, `approve`, `setup`, `doctor`.
* Signed device list; `clipsync devices`; `clipsync revoke` gives the others a new token and key; `join --again`.
* Tablet: join, text both ways, new key, removal and joining again passed in a throwaway group. It is back on
  `family-a` and keeps this branch's debug build.
* 3.12 827 passed, 1 skipped x3; 3.13 817 passed, 11 skipped x3; Kotlin 215 tests, 0 failed, 3 skipped.

**To do:** Harsh's merge decision; then the box hub first, then laptops and phones; `install.sh` on a fresh machine;
approve and remove from the app; a QR scanner. **Bugs:** B70 new and fixed.

## DONE (2026-12-24, main deployed to the box hub and both live laptops; `2026-12-24-deploy-main.md`)

* Box hub, main laptop daemon and old laptop daemon all run `555e929`. Box backup `/root/clipsync-opt-backup-20261224-083655.tar.gz`.
* The main laptop's daemon now runs from the detached worktree `~/.local/share/clipsync-live-main`, like the old laptop's.
* Checks passed: text both ways main laptop <-> tablet, image to the tablet, old laptop -> main + tablet, B68 live, B58 gone (box quiet).

**To do:** phone check on this build (phone was not on USB); clear `CLIPSYNC-TEST-` clips. **Bugs:** none new.

## DONE (2026-12-24, startup clipboard, failback, tablet; `2026-12-24-startup-failback-tablet.md`, branch `fix/startup-failback-2026-12-23`)

* Revert point: tag `pre-startup-failback-2026-12-23` (= `e3f967b`).
* B68 fixed (`4e3e1bc`, behaviour change approved by Harsh): a starting laptop daemon takes the group's clip and
  sends its own clipboard only after it changes.
* Failback (`b96835d`, `f9378f7`, approved): alone on its own hub a device checks every 2 s and goes back without the
  30 s wait. Clip after a 75 s / 100 s drop: 0.99 s / 1.00 s (old code on this laptop 39.08 s / 37.96 s).
* 3.12 755 passed x3; 3.13 745 passed, 10 skipped (no Pillow) x3; Kotlin 204 tests, 0 failed, 2 skipped (JDK 21; JDK 25 fails).
* Android B53 and B67 built; tablet updated (APK `64cec27c`, same debug key). Echo test Always PNG and Always JPEG, both
  directions: **PASS** on the tablet in an isolated test group. B53 on real Wi-Fi: clip 1.09 s / 1.13 s after a 15 s / 40 s
  drop. Tablet restored to family-a.
* **Merged into `main`** (`--no-ff`: `fix/image-sync-and-ui`, `fix/timing-bugs-2026-12-23`, this branch); tag
  `pre-merge-2026-12-23` = old main `9150d03`.

**To do:** update the live laptop daemon, the box hub and the A55 to `main` (not done: out of scope); Harsh's 2 hand paste
checks; clear test clips from Samsung Keyboard history on the tablet; check the router's client isolation (B69); O15, O16.
**Bugs:** B68 fixed; B53 (Android) and B67 built and checked; B69 new (home network, not clipsync); B11, B47 likely fixed;
B49, B57, Win11Clip B59 open.

## DONE (2026-12-23, timing and network bugs; `2026-12-23-timing-bugs.md`, branch `fix/timing-bugs-2026-12-23`, not pushed, not merged, not installed)

* Revert point: tag `pre-timing-bugs-2026-12-23` (= `a69a2ce`).
* B53: after a 15 s network drop a clip arrives in 0.6 s (was 11.5). B58: it was the laptop's own check of the box.
* B52 was test timing. B62 to B66 found and fixed (reconnect, dead devices, slow uploads, failed clipboard writes).
* 3.12 724 passed x3; 3.13 714 passed, 10 skipped (no Pillow) x3.
* Android code for B53 and B67 written, **not built** (no SDK on OLD-LAPTOP).

**To do:** Harsh's decisions (O13 to O16 in `10`); merge; update the laptop daemon and the box; build and test the Android part;
check on real Wi-Fi.
**Bugs:** B52, B53 (Python), B58, B62 to B66 fixed; B67 and B53 on Android not built; B68 new and open; B11, B47 likely
fixed; B49, B57, Win11Clip B59 open.

## DONE (2026-12-18, fix run after the review; `2026-12-18-fix-run.md`, branch `fix/image-sync-and-ui`, not merged)

* Review must-fix (PNG copy cap, so huge photos no longer crash Win11Clip) and should-fix 1 to 6 done; review file is
  `2026-12-18-image-sync-review.md`; Harsh's later ideas are in `docs/project/14-backlog.md` (none built).
* Hub frame compression off (D9); box updated with a backup (rollback in the record). B60 and B61 found and fixed.
* 8 MB: about 13 to 14 s both ways (was 36.5 / 26.7 s); 2 MB 3.4 s (was 6.3); 16 MB photo 12.5 s (the phone shrinks it
  to 7.6 MB first). Phone limit stays 9 MB (OkHttp's 16 MiB queue).
* Laptop paste checks: notice, one item with JPEG + PNG, one Win11Clip entry: all pass.
* 3.12 705 passed x3; 3.13 695 passed, 10 skipped (no Pillow) x3; Kotlin 199 tests, 0 failed, 2 skipped.

**To do:** merge decision; Harsh's 2 hand paste checks; echo test with Always PNG / JPEG on this build (reaches the
A55, needs his word); delete the 1430x1430 test image from Win11Clip history; a wire change for real 16 MB sends.
**Bugs:** B60, B61 new and fixed; B57 likely explained by D9 + B61 (open until it stays away); B47, B49, B52, B53,
B58, Win11Clip B59 open.

## DONE (2026-12-18, images in native format, backend only; `2026-12-18-images-and-ui.md`, branch `fix/image-sync-and-ui`, not merged)

* Revert point: tag `pre-images-and-ui-2026-12-18` (= `1130a85`). Box hub, laptop daemon, A55 and tablet run the branch.
* Images travel byte for byte and land as **one** clipboard item with the native type plus a PNG copy (laptop and
  Android); settings Original / Always PNG / Always JPEG; limit 16 MB (phone sends up to 9 MB); "Syncing image…"
  notice only after 1 s; our own writes are marked and never sent back.
* Echo test with Always PNG and Always JPEG passed after B54 was fixed. 3.12 689 passed x3; 3.13 682 passed, 7 skipped x3;
  Kotlin 192 passed, 2 skipped.

**To do:** fresh-agent review of the full diff, then merge decision; Harsh's hand checks (record, "Not tested here");
compression / base64 proposal (needs Harsh); Phase 2 UI; clear test images from Samsung Keyboard history.
**Bugs:** B54, B55, B56 new and fixed; B57 (16 MB download drops the phone link once), B58 (box handshake-failure
loop), B59 (Win11Clip killed with huge images in its history) new and open; B47, B49, B52, B53 open.

## DONE (2026-12-08, built-in Tailscale spike; `2026-12-08-embedded-tailscale.md`, branch `feat/embedded-tailscale`, not merged)

* `feat/ordering-and-acks` merged into local `main` (`9150d03`).
* The app can join a tailnet as its own node (tsnet, no VPN slot), by browser sign-in or auth key; off by default,
  the Tailscale app path stays as the fallback. Tested on the tablet against a **fake** tailnet only.
* Android 168 tests, 0 failed, 2 skipped; Go 5 passed; 3.12 and 3.13 pass apart from B52.

**To do:** Harsh's live sign-in (steps at the top of the record); screen-off idle and battery (measured screen-on only: +0.38 mAh/h); mobile data; Wi-Fi
network change; two machines of one tablet on the real tailnet; merge decision; clear the `CLIPSYNC-TEST-` entries.
**Bugs:** B52 new (`test_a5_handback_after_debounce_and_flap_without_migration` fails sometimes on 3.12 and 3.13;
seen before any change of this run's); B53 new (after a short Wi-Fi drop a clip waits about 10 s after the address
returns; seen on the built-in path); B47, B49 open.

## DONE (2026-12-08, ordering and delivery acks; `2026-12-08-ordering-and-delivery-acks.md`, branch `feat/ordering-and-acks`, not merged)

* `feat/helper-offline-fallback` merged into local `main` (`815f4b7`).
* The app reads the clipboard before an incoming clip overwrites it; delivery acks (v1) in hub, laptop and app; kind
  `tablet` (B51). Box hub updated; laptop daemon and tablet run the branch.
* 3.12 659 passed x3; 3.13 653 passed, 6 skipped x3; Kotlin 146 passed, 2 skipped. Tablet checks passed.

**To do:** merge decision; acks on a flaky real network; real adbd restart with a clip in flight; A55 app update;
clear the `CLIPSYNC-TEST-` history entries (tablet and laptop).
**Bugs:** B51 fixed; B47, B49 open.

## DONE (2026-12-08, helper offline fallback; `2026-12-08-helper-offline-fallback.md`, branch `feat/helper-offline-fallback`, merged into `main` the same day)

* "Send clipboard now" on the notification; "Paused: <reason>" after 15 s without a helper; device name "Tablet".
* B50 found and fixed (no relaunch after Wi-Fi returned). Kotlin 133 tests, 2 skipped, 0 failed. Checked on the tablet.

**To do:** merge decision; send over mobile data (untested, no SIM); adbd restart triggers, reboot, real-app copy.
**Bugs:** B50 fixed; B47, B49, B51 open.

## DONE (2026-12-08, tablet setup; `2026-12-08-tablet-setup.md`)

* Debug build installed and configured (box, then laptop), permission and battery exemption set. Helper (started
  over USB) Running, reads copies, one helper after force-stop. Kotlin 125 tests, 2 skipped, 0 failed.
* Tailscale and pairing done. Through the box: text both ways, PNG to the tablet, force-stop and helper relaunch passed.

**To do:** adbd restart triggers, reboot, real-app copy on the tablet.
**Bugs:** no new one; B47, B49 open.

## DONE (2026-12-08, clipboard access research; `2026-12-08-clipboard-access-research.md`)

* No grant gives the app background reads (`signature|role`; app-op does not help). Focused window reads work with no helper.
* Wireless debugging will not start without a Wi-Fi connection, own hotspot included: no relaunch off Wi-Fi that way.

**To do:** decide on a "send now" notification action; whether to test `adb tcpip` loopback.
**Bugs:** no new one; B47, B49 open.

## DONE (2026-12-08, merge and remaining triggers; `2026-12-08-merge-helper-survives-and-triggers.md`)

* Unlock receiver now checks the action. `fix/helper-survives-adbd` merged into `main` (`2740fa3`).
* 3.12 636 passed x3; 3.13 630 passed, 6 skipped x3; Kotlin 123 passed, 2 skipped.
* Cable replug: no adbd restart. Tethering on/off: restart, helper back in about 3 s, catch-up correct.

**To do:** Wi-Fi network switch (untested), USB-setting hint, real-app copy, phone and laptop reboot.
**Bugs:** B48 closed (cause known, mitigated, not preventable); B47, B49 open.

## DONE (2026-12-07/08, helper vs adbd restart; `2026-12-07-helper-survives-adbd.md`, branch `fix/helper-survives-adbd`)

* **No launch method survives an adbd restart** (7 detached methods, each 5/5 died): all stay in adbd's cgroup, which
  shell cannot leave. Launch unchanged. Helper died on 10/10 restarts; relaunched in about 3 s (once 7 s).
* **Shizuku has the same weakness:** its server died 5/5 and did not come back by itself. Stopped again afterwards.
* USB mode changes, `adb tcpip`, `adb usb` restart adbd. Wireless debugging off/on, Wi-Fi off/on, screen off do not.
* Catch-up read on (re)attach, or at the next unlock if locked; checked on the A55. Kotlin 122 passed, 2 skipped.

**To do:** merge decision; hint in the app for Default USB configuration "Charging phone only"; Wi-Fi network switch
(untested). **Bugs:** B48 cause confirmed, mitigated (not preventable); B47, B49 open.

## DONE (2026-12-07, B48 USB test; `2026-12-07-b48-usb-test.md`)

* 1 death since the 11:00 install (11:00:56), none in the next 12 h 26 min with 13 unlocks.
* Phone was mostly unplugged during the earlier 19 deaths too, so the USB setting is the likelier change.

**B48:** open, watching. **To do:** recheck after another day, including plugged into the laptop.

## DONE (2026-12-07, B48 investigation; `2026-12-07-helper-died-b48.md`)

* 19 helper deaths: 1 explained (unlock switched USB to tethering, adbd restarted), 18 unexplained.
* Death line now records phone state. Kotlin 111 passed, 2 skipped. Installed on the phone 11:00, Running.

**To do:** compare new death lines, try Default USB configuration = no data transfer.
**Bugs:** B47, B48, B49 open.

## DONE (2026-12-07, TLS close and phone check; `2026-12-07-tls-close-and-phone-check.md`)

* A bare TLS close is now retried; pair again only after 3 in a row over a minute, or on a TLS alert.
* Merged build on the A55: helper Running, text both ways and PNG to the phone through the box, Shizuku fallback
  reads copies, one helper after force-stop. Kotlin 110 passed, 2 skipped.

**To do:** real-app copy, phone reboot, laptop reboot. **Bugs:** B47, B48 (helper dies often), B49 (low), all open.

## DONE (2026-12-07, merge of feat/embedded-helper into main, `789ce76`)

* Embedded helper (with the Shizuku fallback switch) is on `main`; older "not merged" notes below are history.
* 3.12 636 passed x3; 3.13 630 passed, 6 skipped (5 of 6 runs; 1 run had one failure, B47). Kotlin 105 passed, 2 skipped.
* Laptop daemon restarted from `main`; test clip reached the box.

**To do:** reboot test; phone checks of the merged APK. **Bugs:** B47 (open, low).

## DONE (2026-12-06, embedded helper run, branch feat/embedded-helper, not merged)

* **One app, no Shizuku app:** own Wireless-debugging adb client (SPAKE2 pairing proven against the real
  `adb pair`, STLS connect, shell stream), own `app_process` helper started as shell, binder handoff through
  our provider, state machine with back-off, Compose setup wizard, redacted diagnostics, settings switch
  "Use the old Shizuku app instead" (on for existing installs). Design: `docs/design/embedded-helper.md`; `NOTICE`.
* On the A55 over USB adb: helper launch (uid 2000, PPID 1), handoff, relaunch over a live helper, death ->
  `Died` -> `NotSetUp`, app crash -> re-handoff, APK replace -> helper exits. Phone restored to the Shizuku path.
* Found and fixed on the phone: B42 (`pkill -x` never matched), B43 (no re-handoff after the app died). New open: B44 (cosmetic).
* Kotlin 94 tests: 92 passed, 2 skipped. Python (no Python change): 3.12 635 passed + 1 error x3; 3.13 628 passed, 6 skipped, 1 failed, 1 error x3, all B41 (live daemon writes the real state dir; not stopped, as asked).
* APK (no minify): debug 4.09 -> 26.99 MB, release 3.40 -> 21.64 MB (Compose).

* 2026-12-06 Helper launch fix (`2026-12-06-helper-launch-fix.md`): B45 (our hang-up killed the launch shell) fixed, B44 fixed, B46 found and fixed; wizard resumes from live checks; main screen plain "Helper running". Kotlin 107 tests: 105 passed, 2 skipped. On the phone: kill -> back in about 3 s over Wireless debugging, no Died loop for 2+ min, force-stop resumes with one helper, a copied string reached the laptop.

**To do (needs Harsh, 6 steps in the record):** wizard + pairing on the phone, check Running and a real copy
(unlocked), one reboot, "Always allow" on a new network, report. **Untested:** the app's own pairing/connect
against the phone's adbd, the wizard on screen, boot, Android 11 to 15. Then: R8 for release, B44, decide the merge.

## DONE (2026-12-07, laptop unit and B41; record `2026-12-07-laptop-unit-b41.md`)

* Laptop daemon is a persistent, enabled user unit (`clipsync-daemon.service`). B41 fixed.
* Merged into local `main`. 3.12 636 passed x3; 3.13 630 passed, 6 skipped x3, with the daemon running.

**To do:** reboot test; bring `main` into `feat/embedded-helper`. **Bugs:** none new.

## DONE (2026-12-06, status routing run)

* **Box hub installed and verified** (`install.sh --apply`, `INSTALL OK`, `box_check.py` PASS). B36 found and
  fixed on the way (a drop-in cannot remove `network-online.target`). B31 and B35 fixed. Backup:
  `/root/clipsync-backup-20261206.tar.gz` on the box.
* On `feat/status-routing` (not merged): known-device roster with stable colours, status feed (`status`,
  `subscribe`), per-device send/receive rules with an optional `to` list, global pause,
  `phone_configure.py --fallback-config`. Protocol and graph spec in `docs/design/status-protocol.md`.
* Tests: 3.12 635 passed x3; 3.13 venv 629 passed, 6 skipped x3. Live: 24 of 24 checks with a probe member
  (text, PNG, rules, pause, relay down 62 s and back, colours stable).
* New open: B37, B38, B40, B41 (the isolation guard fails next to a live daemon: stop it for the gate). B39 by design. B34 reduced.

**To do:** phone check of `--fallback-config` and the feed (needs adb); Android `kind` / `status_sub` / `to` /
switches; the graph UI; forget-device; decide the merge of `feat/status-routing`.

## DONE (on branch feat/tvbox-install, from main d3a5160, merged into main)

* TV box hub install prepared (`deploy/box/`), dry-run on the box. Real group secrets and hub config generated
  outside the repo. Installed later the same day (see above).
* 563 passed (3.12, one run). New: B33, B34 (open).
* The branches below are now merged into local `main`.

## DONE (on branch feat/overnight-fixes, on top of recopy-dedupe, not merged)

* Fixed: B10, B20, B25, and the newly found B26, B27, B29, B30, B32.
* Win11Clip calls `clipsync ignore-next` before each paste (its branch
  `feat/clipsync-ignore-next`; **not installed**). `scripts/clipsync-cli` gives the command.
* **Real phone:** a to f, h, i pass; hub failover and failback pass after the B29/B30 fixes;
  g (Files app) not run.
* New APK installed on the phone and configured.
* Gate, three runs each: 563 passed (3.12); 557 passed, 6 skipped (3.13). Kotlin 51 passed,
  1 skipped. Interop 4 of 4 on both; smoke PASS.
* New open: B28 (file list without the GNOME marker), B31 (repeated disconnect warning).

## DONE (on branch feat/recopy-dedupe, on top of phone-verify, not merged)

* Re-copy rules in the laptop daemon (`repeat_suppression`), `clipsync ignore-next` and
  `clipsync send` over a 0600 control socket, file-manager copies ignored (B22 fixed, B24
  fixed). 556 tests on 3.12, 550 + 6 skipped on 3.13.
* **Real-phone check a to f PASSED** (second pass, 2026-12-05 19:15 to 19:21, real GNOME
  Wayland session and real Files app).
* Open: B23 (a set of identical content is invisible to polling); B25 (the phone ignores a
  value equal to its last synced one).
* Secret/sensitive skipping removed on laptop and Android (2026-12-05): clipsync does not
  protect passwords or secrets. New APK built, **not installed**.

## DONE (on main)

* Protocol, engine, resilient daemon, xclip auto-backend (text verified on real laptop
  2026-10-30, H31).
* Meshcore: hub, election with failover/failback to preferred relay, groups (mom's group
  possible), LAN discovery, LWW state channel closing the H24 lost-copy window. All
  loopback/in-process tested only.
* Tests: 421 collected, 419 pass on the laptop; the 2 failures are bug B1/B3 (port 8765).
* Smoke: PASS 1.88 s, 0 retries, failover 1.76 s (2026-12-04).
* Gortex code graph installed + project MCP registered (2026-12-04).

## DONE (on branch fix/p0-websockets-and-ports, not merged)

* P0: websockets 10.4 and 15.0.1 both supported (B2); defaults TCP 48765 / UDP 48766
  (B1); L8 uses port 0 (B3). 421 passed and smoke PASS in both environments
  (2026-12-04; see B7/B8 for one flaky failure and one hang).

## DONE (on branch fix/p0b-flakes-and-preflight, on top of the P0 branch, not merged)

* **Election/link deadlock that froze a running node (B8): fixed. It is still live on
  `main`.** Also fixed: late reconnect after stop, link thread death on cancel,
  traceback on a taken port, half-started node after a failed start.
* Port-in-use preflight for hub and LAN discovery: one-line error, exit 1.
* Test port race (B7) fixed; per-test hang guard in `tests/conftest.py`.
* 436 tests. Proof and stress counts are in the run record (2026-12-04).

## DONE (on branch fix/p0c-restart-loop-and-sigterm, on top of P0b, not merged)

* Taken LAN discovery port now only warns; taken hub port exits 3.
* Deploy units: no restart on exit 3; 10 s back-off, 10 starts per 600 s. Verified with
  `systemd-analyze verify` only, never run under systemd.
* SIGTERM during startup (B9) fixed in the daemon and in the test.
* 442 tests. 10 consecutive clean runs on 3.12 and on 3.13.

## DONE (on branch feat/android-spike, on top of P0c, not merged)

* B11's two timing flakes fixed (tests only). 460 tests. 10 consecutive clean runs on 3.12 and on 3.13, run alone.
* Android design, wire format, device test plan, cross-language vectors.
* Android spike in `android/`: builds a debug APK; 15 Kotlin tests pass, 1 skipped
  without the interop script; interop with the Python hub passes on loopback. **Never
  run on a device or emulator.**

## DONE (on branch feat/images-and-b14, on top of the spike, not merged)

* Phone test 2026-12-05 (Harsh): APK installs, helper runs as shell, text both ways,
  phone → laptop with another app in front (35 ms helper → app). Images failed
  phone → laptop.
* Root cause found from the phone's log: Samsung Notes image copies were dropped
  silently by the helper, and the helper's ContentResolver cannot open a copied
  `content://` URI (SecurityException, reproduced with a laptop → phone image).
* Fix built, **not run on the phone** (could not install, B16): helper reads URIs with
  the shell's identity, tries every clip item, logs a content-free reason for every
  outcome; app converts non-PNG/JPEG or oversize images to PNG/JPEG ≤ 6,000,000 bytes.
  Generic blob path (MIME + name + bytes) ready for files/contacts; none implemented.
* Verified for real: laptop → phone image arrives (old build); laptop clipboard writes
  `image/png` and `image/jpeg` via xclip and Wayland apps see them.
* B14 fixed with a regression test. The A6 load flake it made more frequent (B18) is
  fixed in the test (1.0 s probe, as G3). Full suite 464 passed, 3/3 clean runs on
  3.12 / ws 10.4 and 3/3 on 3.13 / ws 15.0.1.
  Kotlin 36 passed + 1 skipped; interop 4 of 4 in both envs; APK rebuilt 01:05.
* Debug builds pinned to `~/.android/debug.keystore`; debug-only `DebugClipActivity`
  for adb image tests.

## DONE (on branch feat/phone-verify-b17, on top of images-and-b14, not merged)

* **Verified on the real phone: images and text both ways** with the new build,
  including content-URI images, JPEG, WebP, over 1 MB, phone-side shrinking and the
  B17 laptop-side shrink. Copies were made by the debug tool, not by real apps.
* Images referenced only inside HTML cannot be read (B21).
* B17 fixed: laptop images over 6,000,000 bytes are shrunk before sending. Checked on
  the real laptop clipboard with a loopback peer, not with the phone.
* B19 found and fixed: images over about 1 MiB written with xclip stuck the laptop
  clipboard; they are now written with `wl-copy`.
* Debug configure intent (`scripts/phone_configure.py`); `html`/`htmluri` debug clip
  variants fixed; `richtext` added. None run on a device.
* 486 passed 3/3 on 3.12; 480 passed + 6 skipped (no Pillow) 3/3 on 3.13. Kotlin 37
  passed + 1 skipped; interop 4 of 4 in both envs; APK rebuilt 01:39.

## TO-DO (roadmap order; see docs/design/target-architecture-and-roadmap.md §5)

- [x] Re-copy phone check a to f (2026-12-05, `2026-12-05-recopy-dedupe.md`)
- [x] Win11Clip: call `ignore-next` before each paste (built, not installed)
- [ ] Win11Clip: "Send to devices"
- [ ] Harsh: install the Win11Clip build and link `clipsync-cli` (commands in `2026-12-05-overnight-run.md`)
- [ ] Harsh: merge decision (`merge-candidate/2026-12-05`)
- [x] Remove all secret/sensitive skipping (2026-12-05)
- [x] Install the new APK (done 2026-12-05 by the overnight run)
- [ ] P0 leftovers: stale NEEDS_HUMAN items; merge decision (merging brings the
      deadlock fix to `main`; do it before the TV box runs anything)
- [x] Harsh: uninstall the old app (B16)
- [x] Shizuku allowed; debug clip variants run on the phone (2026-12-05)
- [ ] Harsh: the real-app checks in "Images" of docs/research/android-device-tests.md
- [x] Laptop: shrink oversize images before sending (B17, 2026-12-05)
- [x] Keep GIF/WebP from coming back as PNG (B20)
- [ ] Harsh: rest of docs/research/android-device-tests.md (steps 10–13, 15–17)
- [ ] Android: probing for the preferred hub, discovery, "too large" notice, age limit on the
      hub's stored value, QR setup
- [ ] Harsh: run Android test plan T0–T8 (docs/research/android-seamless-clipboard.md),
      **T2 first**
- [ ] Harsh: approve the Gortex MCP server on next `claude` start in this repo
- [ ] P1 Android v0 laptop→phone (text passed on the phone 2026-12-05)
- [ ] P2 phone→laptop hands-free (text passed on the phone 2026-12-05, other app in front)
- [ ] P3 installer + relay on TV box (prepared 2026-12-06; Harsh runs `deploy/box/README.md`)
- [ ] P4 images both ways (verified on the phone 2026-12-05 with generated clips;
      real apps still to be checked by hand)
- [ ] P5 hotspot/offline profile + challenge-response auth (B4)
- [ ] P6 mom's group
- [ ] P7 delete legacy relay path, duplicate crypto; archive merged branches
- [ ] P8 files, contacts, Windows

## BUGS (open)

| ID | Found | Summary | Where it started |
|---|---|---|---|
| B4 | 2026-10-28 (H15) | Bearer token cleartext over `ws://` | `meshcore/link.py` |
| B5 | design | Relay state memory-only (accepted) | meshcore-state design |
| B6 | 2026-12-04 | Legacy single-relay path + duplicate crypto still present | `clipsync/relay_*`, `peer.py`, `crypto.py` |
| B11 | 2026-12-04 | Load flake left: A7 partition (likely fixed 2026-12-23, `2be5dab`). G3 and exploratory parts fixed 2026-12-04 (spike) | acceptance tests |
| B12 | 2026-12-04 | One 300 s G7 stall before the fix, no stack; not seen again | unknown |
| B13 | 2026-12-04 | asyncio `_SelectorTransport.__del__` TypeError noise on 3.13. Cause found 2026-12-05 (a connection racing the server's close, inside CPython); noise only | CPython `Server._attach` |
| B15 | 2026-12-04 | Old event channel: a publish before the link notices a close is lost (the state channel, which the daemon uses, resends) | `meshcore/link.py` |
| B16 | 2026-12-05 | The phone's APK was signed with a deleted throwaway key: `adb install -r` of any new build fails. Future builds pinned to `~/.android/debug.keystore`; needs one reinstall | spike build sandbox |
| B21 | 2026-12-05 | An image referenced only inside a clip's HTML cannot be read if its provider is not exported (Android grants item URIs only). Logged, not sent. Samsung Notes' real shape unknown | Android limit |
| B23 | 2026-12-05 | Setting the clipboard to what it already holds is invisible to polling: an armed `ignore-next` is left for the next real copy; re-copying an ignored paste is not sent | `clipsync/engine.py` (limit of polling) |
| B28 | 2026-12-05 | A local file list with plain text but no GNOME marker is sent as text | `clipsync/clipboard.py` |
| B31 | 2026-12-05 | Disconnect warning repeats several times a second while there is no hub | `clipsync/daemon.py` |
| B33 | 2026-12-06 | Hub can start before the tailnet address exists (fix built, not run) | `deploy/clipsync-relay.service` |
| B34 | 2026-12-06 | `phone_configure.py` takes the hub URL from `bind` | `scripts/phone_configure.py` |
| B68 | 2026-12-23 | A starting laptop daemon puts its old clipboard over the group's newest clip | `clipsync/engine.py`, first poll |

Fixed on `feat/overnight-fixes` 2026-12-05: B10, B20, B25, B26, B27, B29, B30, B32 (see
`2026-12-05-overnight-run.md`).
Fixed on `feat/recopy-dedupe` 2026-12-05: B22 (a Nautilus file copy synced the full file
paths as text; every earlier branch), B24 (`wayland` backend: empty clipboard counted as an
error; from the code, not run against a real wl-paste).
Fixed on branches 2026-12-04: B1, B2, B3 (P0); B7, B8 (P0b); B9 (P0c).
Fixed on `feat/phone-verify-b17` 2026-12-05: B17, B19 (xclip cannot serve about 1 MiB
or more; present on every earlier branch with the xclip backend, `main` included).
Fixed on branches 2026-12-05: B14, B18 (`feat/images-and-b14`). B18 was the A6 test's
50 ms probe timing out under load (n1 forced itself hub); the B14 fix made it 8x more
frequent. A6 now probes with 1.0 s, timing only. Under 22 parallel streams x 10: 0/220
(3.13), 1/220 (3.12, a different assertion: n2 still following n0 after 8 s, same family
as B11).

## Decisions pending (Harsh)

* None for the box: D3 approved 2026-12-06.

## Decided (2026-12-04)

* D1 Shizuku helper, one tap to restart it after a phone reboot.
* D2 Own Android app.
* D4 Mom's phone: one-tap Quick Settings tiles.

## Stale items in docs/orchestrator/NEEDS_HUMAN.md (resolved by evidence 2026-12-04)

H8, H11, H13, H14, H18, H19, H22, H30 already merged; H24 implemented (H29 remains);
H28 effectively approved by merge 644e6e6; H6/H23 superseded by H31; H25 answered.

## History

* 2026-12-04 audit + plan run: created this file.
* 2026-12-04 P0 run: websockets compat, new default ports, L8.
* 2026-12-04 P0b run: deadlock fix, port preflight, test port race, hang guard.
* 2026-12-04 P0c run: SIGTERM startup race, restart limits, discovery port warning.
* 2026-12-04 Android spike: flake fixes, wire vectors, design, Android skeleton.
* 2026-12-05 Images + B14: image root cause from the phone, image path rebuilt (not yet
  on the phone), B14 fixed, B18 (A6 load timing) fixed, pinned debug key.
* 2026-12-05 Phone verify + B17: phone not on USB; B17 fixed, B19 (stuck clipboard on
  large images) found and fixed, debug configure intent.
* 2026-12-05 Re-copy dedupe: rules built, control socket and `ignore-next`/`send`, B22 and
  B24 fixed, B23 logged; phone check not run (phone not on USB).
* 2026-12-05 Re-copy phone pass: a to f passed on the real phone; B25 logged.
* 2026-12-05 Password-manager skip in automatic sync.
* 2026-12-05 All secret/sensitive skipping removed (laptop and Android); APK built, not installed.
* 2026-12-05 Overnight run: B10, B20, B25, B26, B27, B29, B30, B32 fixed; Win11Clip
  `ignore-next`; real-phone failover and failback; merge candidate.
