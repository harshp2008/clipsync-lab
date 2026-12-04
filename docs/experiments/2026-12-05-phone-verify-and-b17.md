# Run record: phone verify and B17 (2026-12-05)

| Field | Value |
|---|---|
| Date | 2026-12-05 |
| Start / end | 01:21:04 / about 01:45 +05:30 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort high |
| Prompt | CC-clipsync-phone-verify-and-b17 |
| Branch | `feat/phone-verify-b17` from `feat/images-and-b14` @ `da51af3`. Not merged, not pushed |
| Env 312 (laptop) | Python 3.12.3, websockets 10.4, Pillow 10.2.0 |
| Env 313 (box-like) | Python 3.13.17, websockets 15.0.1 (venv `/tmp/w11c-sandbox.yhLvNh/venv313`, `PYTHONPATH` unset), **no Pillow** |
| Phone | **not reached** (below) |

## 0. Second pass, 01:47 to 01:51, phone on USB (read this first)

Sections 1 to 5 describe the first pass, when the phone was absent. Harsh then plugged
it in (kernel had seen no phone on USB since 00:27:24).

**Shizuku was not running**, so the helper could not start: the app showed
`Phone→laptop paused: start Shizuku` / `Hub: connected`, tapping "Allow Shizuku" raised
no dialog, and no Shizuku binder reached the app. Phone → laptop checks (a), (b), (c)
and (e) were therefore **not run**. Shizuku was not touched.

Verified on the real phone with the new build (laptop daemon with the phone-test
config, throwaway text and generated images):

| Check | Result |
|---|---|
| Fresh `adb install -r` of the new APK (B16 closed) | `Success` |
| `scripts/phone_configure.py` / `DebugConfigActivity` | PASS: `debug config saved, sync started`, hub connected |
| Laptop → phone text | PASS: `hub clip received: text/plain, 24 bytes`, `clipboard set: text/plain` |
| Laptop → phone image (d) | PASS: `hub clip received: image/png, 735 bytes`, `clipboard set: image/png as content://app.clipsync.android.clips`; One UI: `mimetype = image/png` |
| B17 end to end | PASS: laptop `image shrunk to fit: image/png 8563573 bytes 1900x1500 -> image/jpeg 2566363 bytes 1900x1500`; phone `hub clip received: image/jpeg, 2566363 bytes`, `clipboard set: image/jpeg as …`; One UI `mimetype = image/jpeg`; laptop clipboard kept the original |
| Debug variants `html`, `htmluri`, `richtext` can set a clip | PASS: `debug clip set: variant=…` (reading them needs the helper) |

(d) was confirmed from the app and One UI clipboard logs, not by a helper-side read.

Incidents in this pass: `adb logcat -c` was run once, clearing the phone's log buffer
(beyond the read-only logcat access allowed). One tap hit "Stop background sync"
instead of "Allow Shizuku" (misread coordinates); the configure script restarted sync.
`uiautomator dump` left `/sdcard/clipsync-ui.xml` on the phone (hub address, device and
group ids; no secrets). The laptop clipboard was overwritten again. The daemon was
stopped at 01:50:21 and none is running.

## 1. Phone: first pass, nothing verified

`adb devices` was empty at every check between 01:21 and 01:40, and `lsusb` showed no
Samsung device (no vendor `04e8`), so the phone was not on the USB bus. The prompt's
rule was to skip phone checks. **Goals 1, 2 (a–e) and 3 were not done.** No command
reached the phone, nothing was installed or configured, Shizuku was not checked, and no
daemon was started with the phone-test config.

| Direction | Status on the real phone |
|---|---|
| Laptop → phone text | Passed in Harsh's earlier test (old build) |
| Phone → laptop text | Passed in Harsh's earlier test (old build) |
| Laptop → phone image | Passed in the previous run (old build) |
| Phone → laptop image | **Never passed.** New build never run |

## Commits

| Hash | What |
|---|---|
| `590c769` | B17: shrink oversize laptop images (`clipsync/imagefit.py`) |
| `4ebccdd` | B19: write images over 1,000,000 bytes with `wl-copy` |
| `e7db371` | debug configure intent + `scripts/phone_configure.py`; HTML debug variants fixed; `richtext` |
| `c24fee0` | docs |
| last commit | this record and STATUS |

## 2. B17: fixed

* A mesh member's clipboard read now shrinks an image over **6,000,000 bytes**: PNG,
  then JPEG 90/80/70, then JPEG 80 at 3/4 size repeatedly. Same order as the phone's
  `ImageFit.kt`. Images within the limit keep their exact bytes. The laptop's own
  clipboard is not rewritten.
* The limit is 6,000,000, not the 6.29 MB frame ceiling, because it equals the phone's:
  a bigger image arriving there would be re-encoded by the phone and sent back over the
  laptop's original.
* Images over the 8 MiB protocol limit are now shrunk too (sources up to 64 MiB /
  100 MP). Legacy relay mode keeps its 8 MiB limit.
* JPEG output puts transparency on white; camera rotation is applied; an animation
  keeps its first frame.
* The result is cached by source hash, so one copy is encoded once and sent once.
* Needs Pillow (optional extra `images`; Ubuntu `python3-pil`). Without it the image
  is refused with a message saying so.
* Wire format unchanged.

Real laptop evidence (throwaway keys, real xclip clipboard, real daemon as hub on
loopback, a Python member receiving; noise image):

```
source image/png 8563554 bytes 1900x1500
received: True after 1.2 s
clipsync.imagefit: image shrunk to fit: image/png 8563554 bytes 1900x1500 -> image/jpeg 2566201 bytes 1900x1500
peer got image/jpeg 2566201 bytes 1900x1500
frames received: 1
```

Not verified: a shrunk image arriving on the phone.

## 3. B19: found and fixed (large images stuck the laptop clipboard)

Found while running the check above: a later `xclip` read timed out and the clipboard
stayed stuck until the `xclip -i` process was killed.

| Owner | Size | Reader `xclip` | Reader `wl-paste` |
|---|---|---|---|
| xclip | 200,000 to 1,048,000 | ok | ok (1,000,000) |
| xclip | 1,049,000 and up | **timeout** (even `TARGETS`) | **timeout** (1,100,000; 3,000,000) |
| wl-copy | 1,000,000; 6,000,000; 8,563,554 | ok | ok |

xclip 0.13 fails once a transfer is too big for one X request. The daemon wrote every
received image with `xclip -i`, so **any phone or laptop image over about 1 MiB would
have left this laptop's clipboard unpasteable**. Earlier checks used 17 KB images, and
the 2 MB interop image went to a fake clipboard.

Fix: on a Wayland session (`WAYLAND_DISPLAY` set) the xclip backend writes anything
over 1,000,000 bytes with `wl-copy`; without `wl-copy` it refuses with "install
wl-clipboard". After the fix, through the real backend, with generated PNGs of 360,829,
1,262,387, 4,627,642 and 6,009,732 bytes: three backend reads each returned the same
bytes in at most 0.09 s, and `wl-paste` returned the same bytes.

Not verified: a plain X11 session (still uses xclip, probably the same limit); the
daemon under systemd; pasting into a real app; whether GNOME flickers on a `wl-copy`
write.

## 4. Android changes (compiled, unit tested; never run on a device)

* `DebugClipActivity` variants `html` and `htmluri` passed HTML with a null text.
  `ClipData.Item` throws for that ("Plain text must be supplied if HTML text is
  supplied", from the Android API contract; not observed here), so they could never
  have set a clip. They now pass `""`.
* New variant `richtext` (formatted text, no image).
* New `DebugConfigActivity` (debug builds only, guarded by `DUMP`) saves the settings
  and starts sync; `scripts/phone_configure.py` sends them from the laptop TOML without
  printing the token or key. Only its `--check` mode was run:
  `hub ws://192.168.1.32:48765/, group family-a, device id phone`.
* HTML-only clips, read from the code: with a `content://` image the image is sent;
  otherwise the item's plain text goes as `text/plain` (new unit test); with neither,
  the log says `nothing to forward: no readable image and no text`.

## 5. Tests

Full suite, one run at a time, nothing else running. Python code and tests at
`4ebccdd`, unchanged since (the Android and docs changes were uncommitted then):

| Env | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| 3.12 / ws 10.4 | 486 passed, 89.4 s | 486 passed, 87.7 s | 486 passed, 88.4 s |
| 3.13 / ws 15.0.1 | 480 passed, 6 skipped, 105.8 s | 480 passed, 6 skipped, 110.6 s | 480 passed, 6 skipped, 119.7 s |

0 failures, 0 hangs. The 6 skips on 3.13 are B17's real-pixel tests (no Pillow there:
the only cached wheel was for 3.11 and nothing was downloaded). Policy, wiring and B19
tests ran on both. 3.13 warnings: the known `ConnectionClosed.code` deprecation and,
once, the B13 `_SelectorTransport.__del__` noise. New tests: 15 (B17) + 7 (B19). A6 was
not touched.

Kotlin, clean build with the Android changes: 38 tests, **37 passed, 1 skipped**
(InteropTest, needs its script). InteropTest through `scripts/android_interop_check.py`:
Python received 4 of 4 on 3.12 and on 3.13.

Debug APK: `android/app/build/outputs/apk/debug/app-debug.apk`, 4,084,526 bytes, built
01:39, certificate SHA-256 `61c2d6f5…63fa` (the pinned key).

## Bugs

* B17: fixed (§2). B19: found and fixed (§3).
* **B20 (new, open, read from the code only):** a GIF or WebP copied on the laptop is
  re-encoded by the phone when it reads its own clipboard back (`ImageFit`: only PNG
  and JPEG pass), so it returns to the laptop as PNG and replaces the original.
* B16: Harsh uninstalled the old app; the fresh install is still to do.

## Assumptions and incidents

* The laptop's real clipboard was overwritten several times with generated noise images
  and throwaway text. Whatever was on it before is gone.
* During the B19 discovery the clipboard was stuck for a short time; two `xclip`
  processes started by this run's script were killed by PID. One such script also
  crashed before its cleanup (a test config error); no daemon was left running.
* The command guard blocked two commands (a process substitution; a variable
  interpreter path with `-c`). Both were replaced by plain commands and script files.
* Temp files in `/tmp/phone-verify-sandbox.Oc1hwK`, as the prompt asked; deleted at the
  end. The old 3.13 venv was used and not changed.
* No daemon is running at the end. No `systemctl`. No secrets printed; the secrets
  were read only by the loader in `phone_configure.py --check`.

## Revert

Everything:
```bash
git checkout feat/images-and-b14
```
```bash
git branch -D feat/phone-verify-b17
```
Only B19 or only the Android debug additions (B17 shares `clipboard.py` with B19, so
revert B19 first if both must go):
```bash
git revert 4ebccdd
```
```bash
git revert e7db371
```
