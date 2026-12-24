# Review: fix/image-sync-and-ui (2026-12-18)

Reviewer: fresh Claude agent that did not write the code. Read only: no code changed, nothing committed,
pushed or merged, no device touched.

| What | Value |
|---|---|
| Repo | `~/Documents/GITHUB PROJECTS/clipsync-lab` |
| Branch / commits | `fix/image-sync-and-ui`: `9d7e848` (laptop + hub), `aae1dd6` (Android + docs) |
| Base | `1130a85` = tag `pre-images-and-ui-2026-12-18` = `feat/embedded-tailscale` head (checked) |
| Size | 37 files, +2672 / -75 |
| Hub compression change | **Not in the diff** (no change to `meshcore/hub.py`, `meshcore/link.py` or `deploy/`). Good. |
| Laptop suite (rerun in a scratch worktree, Python 3.12.3) | **689 passed** in 156 s |
| Android unit tests (rerun, `--offline testDebugUnitTest`, JDK 21) | **192 tests, 0 failed, 2 skipped** |

Note for reruns: the default JDK (25) can't run this Gradle (8.11.1); use
`JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64`. `app/libs/tsbridge.aar` is not in git and must be copied
into a fresh checkout.

Overall: the code is careful, well commented, every new constant has a dated comment and an undo, and the
new tests test real behaviour (the echo test drives a real `SyncEngine` + `XclipClipboardBackend` over a fake
X selection in all three modes). The problems are mostly about big photos and about failure paths.

## Must fix before merge

### M1. A synced photo now makes Win11Clip store a PNG 4x its size (the B59 crash, in normal use)
`clipsync/xowner.py:66` (`offered_types` always adds `image/png`), `clipsync/xowner.py:192` (lazy convert).
Win11Clip reads PNG only, so with this change it now asks for the PNG copy of every synced photo. Measured
here: a 13.9 MB 6000x4000 JPEG becomes a **58.5 MB PNG**, which Win11Clip keeps as base64 in memory and in
its JSON file (about 78 MB per entry). The record's B59 shows Win11Clip already dies at about 863 MB with two
big entries, so a few phone photos in a row would crash it. Before this branch Win11Clip saw nothing for a
JPEG, so this is a new way for something else to break.
Fix, pick one: don't offer the PNG copy above a size (for example 8 MB or 12 MP, the native type still goes
through), or have Win11Clip refuse or shrink very large image entries (its own repo). Either way, add a line to
the record.

## Should fix

### S1. Failure paths leave the "Syncing image…" notice waiting, then say "didn't arrive"
Laptop `clipsync/engine.py:347` and `:396`, `clipsync/notices.py:283`; phone `SyncService.kt:176`,
`ImageNotices.kt:49` and `:62`.
When a received image fails (too large, or the clipboard write fails), a separate failure notice shows, but
the announced image stays pending. Example: write fails at 2 s, user sees "couldn't be put on the clipboard",
then 30 s to 5 min later "Image from Phone didn't arrive". Also true for frames dropped as stale or invalid.
Fix: `failed()` should take the content hash and clear that pending entry (and close its notice).

### S2. On a machine without Pillow the laptop offers a PNG it can't make, so some apps paste nothing
`clipsync/clipboard.py:552` (`xowner_available` checks python-xlib only), `clipsync/xowner.py:66`.
Pillow is an optional extra in `pyproject.toml:19`. Without it, `image/png` is still listed, and apps that
pick PNG first when both are listed (Brave, GIMP, LibreOffice) get nothing, though they could have used the
JPEG. That is worse than before. Fix: list `image/png` only if the converter can run (Pillow importable, or
GdkPixbuf for AVIF/HEIC).

### S3. python-xlib is not declared anywhere, and the fallback is silent
`pyproject.toml:10`, `clipsync/clipboard.py:667` and `:791` (`except ClipboardError: pass`).
It works on this laptop because python-xlib comes from apt. On a fresh install (mom's account, a friend's
machine via the install script) the daemon quietly falls back to one-type xclip: no PNG copy and no
own-write marker, with no log line. Fix: add `python-xlib` to the `images` extra (or a new one), and log once
when the helper is missing or fails.

### S4. Phone: any keyboard image within 5 s of a synced image is dropped, even a different one
`android/.../wire/SyncState.kt:165` (`isKeyboardRepost`), `REPOST_MS` at `:338`.
It never checks that the re-post is the same picture. Example: an image lands from the laptop, and within
5 s you pick an older image from Samsung Keyboard's clipboard history: it is not sent, and it is remembered
as "current", so copying it again isn't sent either until something else is copied. Fix: also require the
same pixel size as the written image (a cheap `inJustDecodeBounds` read), or a much shorter window.

### S5. A Python peer still on the old code gets stuck reconnecting after a big image
`clipsync/protocol.py:24`, `clipsync/config.py:154`, `android/.../wire/Wire.kt:23`.
Frames for images over about 6 MB are now bigger than an old peer's 8 MiB websocket cap. The old peer drops
the link, reconnects, gets the same current state from the hub and drops again, until someone copies
something new. Old peers also drop the new AVIF/HEIC types (harmless). All four current devices run the
branch, but the old VivoBook (offline since 7 Dec) may not. Fix: say in the record and the merge notes that
every laptop must be updated together, or have the hub skip a frame a member can't take.

### S6. The record and docs miss some changes and undo steps
`docs/experiments/2026-12-18-images-and-ui.md:14` and its "What changed" list.
- Commits line says "the Android + docs commit after it": name `aae1dd6`.
- Wire changes are not listed as wire changes: `MAX_IMAGE_BYTES` 8 to 16 MiB, AVIF/HEIC/HEIF added to the
  accepted types, frame caps raised through `mesh_frame_bytes()`, the new `incoming` announce on the data
  channel. Each needs one line on old-peer behaviour (see S5).
- No undo for the new laptop clipboard helper itself: the only switch is in code
  (`image_owner=None`). A config key (for example `image_helper = false`) would make it a one-line undo.
- New dependencies (python-xlib, Pillow for the PNG copy) are not mentioned.
- D5 (upload-aware delivery retry, B55) is outside the approved scope. It's documented and tested, so fine
  to keep, but the "What changed" list should say it was an extra bug fix.

### S7. Phone sends at most 9 MB, not the approved 16 MB (your call)
`android/.../wire/Wire.kt:23` (D1). Phone photos between 9 and 16 MB are still re-encoded before sending.
The reason is real (OkHttp's 16 MiB send queue) and documented, and the fix is the base64/compression
proposal you haven't approved yet. Just make sure you're happy with it before merge.

## Nice to have

- N1. `clipsync/xowner.py:192`: the PNG copy is made inside the X event loop (3.4 s for the 14 MB photo
  above), so every other paste or TARGETS request waits. Fine for now; a worker thread would fix it.
- N2. `clipsync/xowner.py:256`: an INCR transfer to an app that quits mid-read stays in `transfers` for the
  helper's life (memory only). `MULTIPLE` requests are refused (`:258`); a few older apps use it.
- N3. `clipsync/engine.py:212`: the announce is sent on every send retry while the link is down. Harmless,
  but announcing once per frame is cleaner.
- N4. `ImageCodec.kt:52` says "at full size", but images over 24 MP are downscaled for the PNG/JPEG copy.
- N5. `Clipboard.kt:162`: offered types follow the setting at paste time, not at copy time, so changing the
  setting changes what an already-synced image offers.
- N6. Not tested in the suite: the real X side of the helper (`serve()`, INCR) is only checked by hand. The
  record's "Not tested here" list (Brave, Win11Clip paste, Samsung Keyboard one entry) still stands and
  matters most for M1 and S2.
- N7. Picking a synced image from Win11Clip's history re-copies it as PNG, which clipsync then sends to the
  phone as a new, bigger image (a second entry there). That's a user copy, not an echo, but worth checking
  when you do the hand tests.

## What is fine

- Echo guard, laptop: the marker plus SHA-256 check is sound; a forged marker is ignored; after a restart the
  exact bytes are re-read, never the converted copy. Tests cover all three modes.
- Echo guard, phone: own provider + label, read-back alias for Always PNG/JPEG, Samsung sync window; tested.
- Memory on the clipsync side: no needless whole copies. The daemon keeps one reference to the last written
  payload (no copy); the helper holds the image plus its PNG copy until the next copy (same as xclip did, plus
  the PNG).
- Threading: notices run off the sync path (one worker thread on the laptop, main handler on the phone), and
  every notice call is wrapped so it can't break sync.
- Older Android and Python peers ignore the announce (checked in the base code).
- Settings are validated, and an unknown value falls back to Original.

## Merge verdict

**Merge after the must-fix (M1).** S1 to S3 are small and worth doing in the same pass; S6 is docs only.
Do the hand tests from the record (Brave, Win11Clip, Samsung Keyboard) after M1, because M1 changes what
Win11Clip receives.
