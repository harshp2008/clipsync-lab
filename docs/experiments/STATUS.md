# clipsync STATUS (running list)

> Full handbook: [`docs/project/README.md`](../project/README.md). Keep it in sync with this file.

Every run updates this file: move items between sections, add the date and the run
record that changed them. Oldest history stays at the bottom.

Last updated: 2026-12-05 by `2026-12-05-recopy-dedupe.md` (branch
`feat/recopy-dedupe`, not merged).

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
- [ ] Win11Clip: call `ignore-next` before each paste; "Send to devices"
- [x] Remove all secret/sensitive skipping (2026-12-05)
- [ ] Harsh: install the new APK (`adb install -r`); until then the phone still skips flagged clips
- [ ] P0 leftovers: stale NEEDS_HUMAN items; merge decision (merging brings the
      deadlock fix to `main`; do it before the TV box runs anything)
- [x] Harsh: uninstall the old app (B16)
- [x] Shizuku allowed; debug clip variants run on the phone (2026-12-05)
- [ ] Harsh: the real-app checks in "Images" of docs/research/android-device-tests.md
- [x] Laptop: shrink oversize images before sending (B17, 2026-12-05)
- [ ] Keep GIF/WebP from coming back as PNG (B20)
- [ ] Harsh: rest of docs/research/android-device-tests.md (steps 10–13, 15–17)
- [ ] Android: hub failback and discovery, "too large" notice, age limit on the hub's
      stored value, QR setup
- [ ] Harsh: run Android test plan T0–T8 (docs/research/android-seamless-clipboard.md),
      **T2 first**
- [ ] Harsh: approve the Gortex MCP server on next `claude` start in this repo
- [ ] P1 Android v0 laptop→phone (text passed on the phone 2026-12-05)
- [ ] P2 phone→laptop hands-free (text passed on the phone 2026-12-05, other app in front)
- [ ] P3 installer + relay on TV box (needs decision D3)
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
| B10 | 2026-12-04 | A stuck client can keep the hub port bound after `HubServer.stop()` returns | `meshcore/hub.py` |
| B11 | 2026-12-04 | Load flake left: A7 partition (cause unknown). G3 and exploratory parts fixed 2026-12-04 (spike) | acceptance tests |
| B12 | 2026-12-04 | One 300 s G7 stall before the fix, no stack; not seen again | unknown |
| B13 | 2026-12-04 | asyncio `_SelectorTransport.__del__` TypeError noise on 3.13 during hub flapping | unknown |
| B15 | 2026-12-04 | Old event channel: a publish before the link notices a close is lost (the state channel, which the daemon uses, resends) | `meshcore/link.py` |
| B16 | 2026-12-05 | The phone's APK was signed with a deleted throwaway key: `adb install -r` of any new build fails. Future builds pinned to `~/.android/debug.keystore`; needs one reinstall | spike build sandbox |
| B21 | 2026-12-05 | An image referenced only inside a clip's HTML cannot be read if its provider is not exported (Android grants item URIs only). Logged, not sent. Samsung Notes' real shape unknown | Android limit |
| B20 | 2026-12-05 | A laptop GIF/WebP is re-encoded by the phone on read-back and returns as PNG (from the code, not seen on a device) | Android `ImageFit` |
| B23 | 2026-12-05 | Setting the clipboard to what it already holds is invisible to polling: an armed `ignore-next` is left for the next real copy; re-copying an ignored paste is not sent | `clipsync/engine.py` (limit of polling) |
| B25 | 2026-12-05 | The phone ignores a value equal to the one it last synced, even if its clipboard has since changed without syncing, so `clipsync send` cannot restore it (drop seen; the rest from the code) | Android `SyncState.onFrame` |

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

* D3 OK to apt-install `python3-websockets` + `python3-cryptography` and add a `clipsync`
  system user on the TV box in a later run — recommended: yes.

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
