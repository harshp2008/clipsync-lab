# 2026-12-18: images in native format, one clipboard item, echo guard (backend only)

Source prompt: `CC-clipsync-images-and-ui` (Harsh's chat "ClipSync lab server restart"), done by
Claude in Claude Duet on Harsh's laptop, phone and tablet instead of Claude Code. Phase 2 (UI)
was **not** started: the backend came first, as the prompt says, and stops here for review.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-18, 01:24 to about 03:20 IST (stage 1 diagnosis was 2026-12-14 and 2026-12-17) |
| Branch | `fix/image-sync-and-ui` off `feat/embedded-tailscale` |
| Base / revert point | tag `pre-images-and-ui-2026-12-18` = `1130a85` (old `feat/embedded-tailscale` head) |
| Commits | `9d7e848` laptop + hub (Python); the Android + docs commit after it (see `git log`) |
| Pushed / merged | No / no. A fresh-agent review of the full diff comes before any merge (Harsh's call). |
| Laptop | Ubuntu, Python 3.12.3, xclip backend on XWayland, daemon `clipsync-daemon.service` |
| Phone | Galaxy A55 `RZCX809Y0FT` (USB), app updated with `adb install -r` (same key) |
| Tablet | Tab S9 FE `R52X708AEHK` (USB), updated from `0.0.1-spike` (versionCode 1, 2026-12-08) to this build, same key `c3c9c0d1`. Old APK sha256 `9767618f…a094` (rebuild from the tag if needed). |
| Box hub | `/opt/clipsync` updated via `deploy/box/README.md`. Backup `/root/clipsync-opt-backup-20261218-pre-images.tar.gz`. Rollback: `ssh root@100.102.147.28 'systemctl stop clipsync-relay && tar -C /opt -xzf /root/clipsync-opt-backup-20261218-pre-images.tar.gz && systemctl start clipsync-relay'` |
| Tailscale | Not touched on any device. Phone and tablet reach the box direct on the LAN (not relayed). |

## What changed (approved by Harsh 2026-12-18 01:24)

1. **Native format, one clipboard item.** The bytes travel as they were copied (JPEG stays JPEG,
   WebP/AVIF/HEIC stay as they are).
   * Laptop: `clipsync/xowner.py` owns the clipboard itself and offers the native type **plus** a
     lazy `image/png` (made only when an app asks), plus `application/x-clipsync-own`
     (`{mime, sha256, v}`) to mark our own write. One entry in Win11Clip.
   * Phone/tablet: one `ClipData` from our provider (`content://app.clipsync.android.clips`, label
     `clipsync`); the provider answers `getStreamTypes` with the native type and `image/png`, and
     converts on `openTypedAssetFile` (`PasteTypes.kt`, `BlobStore.typed`).
   * Settings: laptop config `image_paste_format = "native" | "png" | "jpeg"` and
     `notify_images = true|false`; app button **Paste images as: Original format / Always PNG /
     Always JPEG** (pref `image_paste_format`).
2. **Limit 6 MB → 16 MB.** Laptop `MAX_IMAGE_BYTES` 16 MiB with mesh frame/state caps raised to fit
   (`meshcore` default 8 MiB is kept and still pinned by S9; clipsync passes larger caps). App:
   receive cap `MAX_RECEIVE_IMAGE_BYTES = 16_000_000`; send cap `MAX_IMAGE_BYTES = 9_000_000`
   (see design choice D1).
3. **"Syncing image…" notice after about 1 s.** The sender announces an image before the bytes
   (`Announce.kt`, hub forwards it); the receiver shows a quiet notice only if the image has not
   landed 1 s later, then "Image from <device> is ready to paste", or a failure line if it never
   comes. Laptop: `clipsync/notices.py` (desktop notice); phone: `ImageNotices.kt` (own quiet
   channel).
4. **Echo guard (must pass).** Our own writes are marked and never sent back: laptop by the
   `application/x-clipsync-own` target, phone by our provider authority + label. In addition the
   phone treats the stored converted copy and the original bytes as the same clip (read-back
   alias) and ignores Samsung Keyboard's re-post of a just-synced image (D3).

Not changed (proposal only, needs Harsh): websocket compression and the inner base64 (see
"Bottleneck").

## Design choices made without asking (each can be undone)

| # | Choice | Why | Undo |
|---|---|---|---|
| D1 | Phone **send** cap 9 MB (`Wire.MAX_IMAGE_BYTES`), receive cap 16 MB | A 9 MB image is already a 16 MB frame after base64 + Fernet; bigger sends from the phone took minutes and hit the hub's frame cap | Set `MAX_IMAGE_BYTES` back to `6_000_000` or up to `16_000_000` |
| D2 | Clips from `DebugClipActivity` use label `clipsync-debug` so they are still sent | Test clips come from our own provider; without this the echo guard swallowed them | Remove the label check in `ClipExtractor` |
| D3 | Samsung Keyboard re-post window: a clip from `com.samsung.android.honeyboard.provider` within **5 s** after we wrote an image is not sent (`SyncState.REPOST_MS`, `BlobTypes.KEYBOARD_PROVIDERS`) | Samsung's own cross-device clipboard copies each device's clip to the other one (see B54) | Empty `KEYBOARD_PROVIDERS`, or set `REPOST_MS = 0` |
| D4 | An image the hub **announced** in the last **120 s** is not sent again when Samsung sync brings it first (`ANNOUNCED_MS`) | Samsung sync can beat clipsync by 30 s+ on big images (B56) | Set `ANNOUNCED_MS = 0` |
| D5 | Delivery retry waits while the upload queue is still shrinking (poll 1 s), and reconnects only if it has not moved for **20 s** (`Delivery.UPLOAD_POLL_MS`, `STALL_MS`) | The old timer resent a 2.7 MB frame mid-upload and then reconnected, killing it (B55) | Revert `DeliveryTracker.tick` to the no-argument version |
| D6 | Helper `VERSION = 7` | The helper changed (keyboard provider name); a version bump makes old helpers restart | Set back to 6 |
| D7 | Notice delay 1 s, fixed | Harsh's probe idea needs a new round trip; a delay gives the same "only when slow" result | Change the delay constant in `notices.py` / `ImageNotices.kt` |

## Tests

| Suite | Result |
|---|---|
| Laptop 3.12 (`env -u PYTHONPATH python3 -m pytest -q -p no:cacheprovider`), Python 3.12.3, websockets 10.4, cryptography 41.0.7 | **689 passed** x3 (150.8 s, 152.6 s, 151.7 s), 3 of 3 clean |
| Laptop 3.13 venv (new, `uv venv --python 3.13.17`), **websockets 17.4, cryptography 51.0.1, pytest 9.2.0** (only versions in the offline cache; the box has 15.0.1 / 43.0.0, not installed because that needs the network) | **682 passed, 7 skipped** x3 (188.2 s, 174.0 s, 162.0 s), 3 of 3 clean. Skips: no Pillow (6 old, 1 new in `test_images_and_ui.py`). 1-2 warnings per run, not failures. Venv deleted with the sandbox. |
| Android unit tests (`./gradlew --offline testDebugUnitTest`) | **192 tests, 0 failed, 2 skipped** (was 168 at the base) |
| Frozen acceptance tests S1–S14 | Unchanged. S9 still pins the meshcore 8 MiB default; clipsync passes its own larger cap. |

New Android tests: `NativeImagesTest` (one item with several types, read-back alias, original bytes
after Always PNG not sent, keyboard re-post not sent, a keyboard image long after the last sync is
the user's copy, a text write opens no window, an announced image Samsung brought first is not
sent, own image counts as current), `DeliveryTest` (nothing resent while uploading, a stalled
upload is a dead link). Laptop: `tests/test_images_and_ui.py`.

## Echo tests (must pass)

Each: copy on one device, watch the other two and the laptop's subscribe stream for 60 s.

| # | Setup | Result |
|---|---|---|
| E1 | Laptop → phone, native JPEG | PASS: one item on the phone; the Samsung re-post had identical bytes, so the guard dropped it |
| E2 | Phone → laptop, native JPEG (400x300) | PASS: one Win11Clip entry; the laptop sent nothing back |
| E3 | Phone **Always PNG**, laptop → phone JPEG (build 0) | **FAIL**: phone and tablet sent each other's copy (B54) |
| E4 | Same, after first fix | Showed the re-post has the original size: Samsung sync, not our provider |
| E5 | Phone Always PNG, 53 KB JPEG from laptop (build 1) | PASS: phone stored PNG 198 KB, skipped own clip and the keyboard re-post; tablet stored JPEG natively (`[image/jpeg, image/png]`, one item); no "in" on the laptop |
| E6 | Phone Always JPEG, 166 KB PNG from laptop | PASS: phone stored JPEG 44 KB; no "in". Arrived 8 s late because the phone changed network at 02:35:29; the resend after reconnect worked |

Phone set back to **Original format** afterwards.

## Timings (seconds from copy to the other side's clipboard)

Phone → laptop (debug noise JPEG from the phone, laptop polls its clipboard):

| Size | Before D5 | After D5 |
|---|---|---|
| ~50 KB | 0.66 | 0.47 |
| ~500 KB | 2.69 | 1.62 |
| ~2 MB | 12.42 | 6.25 |
| ~7.7 MB | 53.57 (reconnects, tablet resent duplicates) | 36.53 (no reconnect, no duplicate) |

Laptop → phone (native JPEG, until the phone app stored it):

| Size | Seconds |
|---|---|
| 48.6 KB | 0.73 |
| 475 KB | 1.24 |
| 1.94 MB | 5.45 |
| 7.73 MB | 26.69 |
| 15.46 MB | 106.66 (one reconnect, see B57) |

The 2 MB, 8 MB and 16 MB runs showed "Syncing image from Laptop…" then "Image from Laptop is
ready to paste" on the phone. The 16 MB link drop was visible in the notice, not silent.

## Bottleneck (report only)

* Frames are about **1.78×** the image (inner base64, then Fernet, then JSON): 7.68 MB → 13.66 MB,
  15.46 MB → 27.48 MB.
* The box (RK3188, idle load about 2.25) deflates at about **1.76 MB/s per recipient** (8 MB of
  base64 random data in 4.54 s, ratio 0.76; inflate 0.43 s). Images do not compress, so this is
  pure cost, and it likely runs on the hub's event loop and delays pongs.
* The laptop needs 5.4 s (8 MB) to 12 s (16 MB) between the copy and sending.
* **Proposals for Harsh:** (a) send image frames without permessage-deflate; (b) drop the inner
  base64 (send the Fernet token over a binary frame). Expected: roughly 2× smaller frames and the
  deflate time gone. Both change the wire format, so they wait for his yes.

## Bugs

| ID | Found | What | State |
|---|---|---|---|
| B54 | E3 | Samsung's own cross-device clipboard (same Samsung account on phone and tablet) re-posts the other device's clip 0.4–1 s after each write via `com.samsung.android.honeyboard.provider`. With identical bytes our echo guard caught it; with Always PNG the bytes differ and phone and tablet sent each other's copy in a loop | FIXED (D3, read-back alias) |
| B55 | Timings | `DeliveryTracker` resent a big clip at `2 s + bytes/1000 ms` while it was still uploading, then reconnected, which killed the upload | FIXED (D5) |
| B56 | Timings | When Samsung sync delivered an image to the tablet before clipsync did, the tablet sent it again (and the phone showed "Syncing image from Tablet…") | FIXED (D4 + notice skips an image already current) |
| B57 | 16 MB run | Phone logged `hub disconnected: SocketTimeoutException` during the 27 MB download (OkHttp 30 s ping behind the frame); it reconnected and the hub resent | OPEN: goes away with the compression proposal or a longer ping during big frames |
| B58 | Box journal | Every ~10 s a client opens a connection and fails the handshake ("no close frame received or sent"). Client not identified | OPEN, low |
| B59 | Cleanup | Win11Clip was killed at 02:43:18 (863 MB peak, likely out of memory) while its history held two very large test images (40 MB and 10 MB entries). Restarted at 02:52 with the test entries removed; history 68 MB → 1.5 MB | OPEN, Win11Clip's own (it keeps every image as base64 in memory and in one JSON file) |

## Cleanup done

* Win11Clip: 12 test images (2026-12-18 01:34 to 02:43) removed; Harsh's Amazon link from 02:14
  and everything older kept. Backup taken before the edit, then deleted with the sandbox.
  The 2026-12-14 test images had already left the 50-item list.
* Laptop clipboard set back to Harsh's text from before the timing runs (it syncs to the phone).
* Subscribe stream stopped; sandbox `/tmp/w11c-sandbox.8tfeeY` deleted.
* The phone and tablet clipboard history (Samsung Keyboard) still has the test images; only Harsh
  can clear those (long-press, delete).

## Not tested here (needs Harsh's hands or eyes)

1. **One entry in Samsung Keyboard's clipboard history** for a synced image (I can't see the
   keyboard panel over adb).
2. **PNG fallback on the phone:** paste a synced JPEG into an app that only takes PNG (needs a
   real target app).
3. **Brave and Win11Clip paste on the laptop:** paste a synced phone JPEG into Brave and from
   Win11Clip's list.
4. **Always PNG / Always JPEG paste** in a real app on each side.
5. **Laptop desktop notice** look and timing (only the phone notice was seen).
6. HEIC/HEIF: the laptop's PNG copy needs a GdkPixbuf HEIF loader; not checked.
7. Mobile data and screen-off behaviour with big images.

## Phase 2 (UI) not started

Quiet notifications are done as part of item 3. The Material 3 Expressive main screen, Advanced
and Settings split, screenshots: next run, after the review.

## Corrections added by the fix run (review S5, S6; `2026-12-18-fix-run.md`)

* **Commits:** `9d7e848` laptop + hub (Python), `aae1dd6` Android + docs.
* **Wire changes in this run, and what an old peer does with them** (S5):
  * `MAX_IMAGE_BYTES` 8 MiB to 16 MiB (`clipsync/protocol.py:24`) and the frame caps raised
    through `mesh_frame_bytes()` (`clipsync/config.py:161`). An old Python peer has an 8 MiB
    websocket cap: a frame for an image over about 6 MB makes it drop the link, reconnect, get
    the same current state from the hub and drop again, until something new is copied.
    **Every laptop must be updated together** (the VivoBook, offline since 2026-12-07, is not).
  * AVIF, HEIC and HEIF added to the accepted image types: an old peer drops them (harmless).
  * The new `incoming` announce on the data channel: an old peer ignores it.
* **Undo for the laptop clipboard helper:** there was none in config. The fix run adds
  `image_helper = false` (falls back to the one-type xclip write).
* **New dependencies:** `python-xlib` (the helper) and Pillow (the PNG copy), now both in the
  `images` extra of `pyproject.toml`.
* **D5** (upload-aware delivery retry, B55) was outside the approved scope: an extra bug fix,
  documented and tested.
* **"The laptop needs 5.4 s (8 MB) to 12 s (16 MB) between the copy and sending"** is wrong as
  worded. The hub's `out` flow event is stamped by the hub when it has the whole frame, so that
  time is laptop prep **plus upload plus the box receiving it**. Laptop CPU is about 0.6 s for
  8 MB (xclip read 0.03 s, base64 + Fernet + deflate about 0.6 s).
* **"Phone and tablet reach the box direct on the LAN"**: direct, yes, but through the app's
  built-in Tailscale (userspace WireGuard), which the fix run's timings point to as the main
  remaining limit on upload speed.
