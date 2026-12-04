# Android device tests (Harsh runs these by hand)

Run 2026-12-05 on the A55: steps 1–9 passed for text; step 14 (images) failed phone →
laptop and is fixed in a build that has **not run on the phone yet**: do "Images" at the
end. Use **throwaway text** and test images, never a real password or private photo.

## Status (updated 2026-12-05, run `2026-12-05-phone-verify-and-b17`)

That run could not reach the phone (not on USB), so **nothing below was newly verified
on the phone**. "Passed" means Harsh's earlier 2026-12-05 test, with the old build.

| Step | State |
|---|---|
| 1 Build | Passed; rebuilt this run |
| 2 Secrets and config | Done earlier; config still loads |
| 3 Laptop daemon | Passed (old run) |
| 4–6 Install, Shizuku, configure | Passed with the old build. **Redo once** with the new APK (uninstalled since) |
| 7 Laptop → phone text | Passed (old build) |
| 8 Phone → laptop, other app in front | Passed for text (old build). Not repeated with the new build |
| 9 No loop | Passed (old build) |
| 10 Screen off | Not run |
| 11 Swiped away | Not run |
| 12 Hub down and back | Not run |
| 13 Sensitive clip | Not run |
| 14 Images | Laptop → phone passed (old build). Phone → laptop **not verified** |
| 15 Reboot | Not run |
| 16 Mom mode | Not run |
| 17 Battery | Not run |

Replace `PHONE` with `ip:port` from Developer options → Wireless debugging (the port
changes), `LAPTOP_IP` with the laptop's Wi-Fi address. Both on the same Wi-Fi. Run
laptop commands from the repository root. Note PASS/FAIL per step.

## Setup

**1. Build the APK**
```bash
./android/gradlew -p android assembleDebug
```
Expected: `BUILD SUCCESSFUL`. (Needs `ANDROID_HOME=$HOME/Android/Sdk` if unset.)

**2. Make throwaway secrets and a laptop-only hub config**
```bash
python3 scripts/gen_secrets.py --write ~/.config/clipsync/phone-test.secrets
```
Find the address:
```bash
ip -4 -brief addr
```
Create `~/.config/clipsync/phone-test.toml` (mode 600) with the `token` and `e2e_key`
from the secrets file:
```toml
device_id = "laptop"
name = "Laptop"
group_id = "family-a"
perm = 0
token = "CHANGE-ME"
e2e_key = "CHANGE-ME"
bind = "CHANGE-ME-LAPTOP_IP"
port = 48765

[[peers]]
device_id = "phone"
name = "Phone"
address = "127.0.0.1:9"   # never used: the phone does not listen
will_hub = false
```

**3. Start the laptop daemon** (leave it running; it uses the real clipboard)
```bash
python3 -m clipsync.daemon --config ~/.config/clipsync/phone-test.toml
```
Expected: `clipboard backend: xclip …` and `Hub changed from None to laptop`.
If the phone later cannot connect, check the firewall with `sudo ufw status`.

**4. Install on the phone**
```bash
adb connect PHONE
```
Expected: `connected to PHONE` (first time: `adb pair` with the pairing code).
```bash
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```
Expected: `Success`. (If it reports a signature mismatch, uninstall the old one first.)

**5. Shizuku.** Install Shizuku, start it with "Start via Wireless debugging".
```bash
adb shell pidof shizuku_server
```
Expected: a number.

**6. Configure the app.** With a debug build, from the laptop (the daemon config of
step 2; the token and key are not printed):
```bash
python3 scripts/phone_configure.py ~/.config/clipsync/phone-test.toml --serial RZCX809Y0FT
```
Expected log: `clipsync: debug config saved, sync started`. Then open clipsync once, tap
"Allow Shizuku" and allow notifications. (Not yet run on a phone. If it fails, type the
values as below.) To paste the token and key, use scrcpy with Ctrl+V, then
**close scrcpy** (it syncs the clipboard itself and would fake every result below).
Address `ws://LAPTOP_IP:48765/`, device id `phone`, group `family-a`. Tap "Save and
start background sync", allow notifications, tap "Allow Shizuku" and allow.

Expected notification: `clipsync running` / `Hub: connected`.
```bash
adb shell ps -A -o USER,PID,NAME | grep app.clipsync
```
Expected: two lines, a `u0_a…` user for `app.clipsync.android` and `shell` for
`app.clipsync.android:helper`.
```bash
adb logcat -d -s clipsync-helper
```
Expected: `listening`. If it says `cannot listen to the clipboard`, stop and send me
that line: the helper's clipboard access is wrong.

## Watchers (two more terminals)

Phone log (no clip content is logged):
```bash
adb logcat -v time -s clipsync clipsync-helper
```
Laptop clipboard, one timestamped line per change:
```bash
prev=; while sleep 0.2; do now=$(timeout 1 xclip -selection clipboard -o 2>/dev/null); [ "$now" != "$prev" ] && echo "$(date +%T.%3N) $now"; prev=$now; done
```

## Tests

**7. Laptop → phone.** Copy `l2p-1` on the laptop. On the phone, paste into a note.
Expected: `l2p-1`; log `hub clip received: text/plain, 5 bytes`.

**8. THE missing check: phone → laptop, another app in front.** Screen on, clipsync not
open. In Samsung Notes copy `probe-bg-1`.
Expected within **2 s**: the laptop watcher prints `probe-bg-1`; log
`clipboard changed: text/plain, 10 bytes` then `phone clip taken…`. Compare the two
timestamps. Repeat from Chrome, WhatsApp and your messaging app (`probe-bg-2` …).

**9. No loop.** Repeat step 7 with `l2p-2`.
Expected: `clipboard changed` may appear, followed by `not sent (echo, …)`, and the
laptop watcher prints nothing new.

**10. Screen off.**
```bash
adb shell input keyevent KEYCODE_SLEEP
```
Wait 10 minutes. Copy `off-1` on the laptop, wake and unlock, paste on the phone
(expected `off-1`). Then copy `off-2` on the phone: laptop shows it within 2 s. Repeat
once after an hour, unplugged.

**11. App swiped away.** Swipe clipsync from recents, repeat step 8. Expected: still
works. Also note whether the notification survived.

**12. Hub down and back.** Stop the daemon (Ctrl+C). Copy `queued-1` on the phone.
Start the daemon again. Expected within 30 s: laptop clipboard `queued-1`.

**13. Sensitive clip.** Copy a **dummy** entry from your password manager. Expected:
nothing on the laptop. If it arrives, tell me which manager.

**14. Images.** See "Images (2026-12-05 build)" below.

**15. After reboot.**
```bash
adb reboot
```
Unlock, wait a minute. Expected notification: `Phone→laptop paused: start Shizuku`.
Copy `boot-1` on the laptop: it pastes on the phone. Open Shizuku and start it
(reconnect adb afterwards, the port changes). Expected: notification becomes
`clipsync running` without opening clipsync; step 8 passes. **Write down how many taps
it took.**

**16. Mom mode.** Tap "Stop background sync". Add the tiles "Send clip" and "Get clip".
Copy `tile-1`, tap Send: toast `Sent`, laptop shows it. Copy `tile-2` on the laptop,
tap Get: toast `Ready to paste`, paste gives `tile-2`.

**17. Battery** (background sync on, a normal day, unplugged).
```bash
adb shell dumpsys batterystats --charged app.clipsync.android
```
Record the app's estimated mAh. Also note whether One UI ever stopped it.

## Images (2026-12-05 build)

**A. Install the new build.** The old app (wrong signing key, B16) has been
uninstalled, so this is a fresh install. Builds always use `~/.android/debug.keystore`.
```bash
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```
Then step 6 again (**Allow Shizuku again**). Expected log: `clipsync-helper: listening`.

**B. Test images without a real app (debug build only).**
```bash
adb shell am start -n app.clipsync.android/.DebugClipActivity --es variant uri
```
Variants: `uri` (Chrome/Gallery shape), `raw`, `rawuri`, `html` (Samsung Notes shape),
`htmluri`, `richtext` (formatted text, no image), `text`; add `--es format jpeg` or
`webp`, `--ei width 3000 --ei height 3000`. (`html` and `htmluri` crashed before
2026-12-05's second build: HTML needs a plain text beside it.)
Expected for `uri`:
```
clipsync: debug image: image/png, N bytes
clipsync-helper: clip seen: items=1 types=[image/png] #0{uri=content://app.clipsync.android.clips text=no html=no}
clipsync-helper: image read: content://app.clipsync.android.clips provider type image/png, sniffed image/png, N bytes
clipsync-helper: clipboard changed: image/png, N bytes
clipsync: image kept: image/png, N bytes
clipsync: phone clip taken: image/png, N bytes
```
and on the laptop `xclip -selection clipboard -t TARGETS -o` lists `image/png`. With
`--es format webp` the app line is `image converted: image/webp … -> image/png …`.
If a line says `shell open failed` or `image read failed`, send me that line.

Other variants (byte counts differ):

* `raw`: as `uri`, `clip seen: items=1 types=[image/png] #0{uri=content://app.clipsync.android.clips text=no html=no}`.
* `html`: `clip seen: items=1 types=[text/html] #0{uri=none text=0ch html=…ch img=1}`,
  `image read: content://app.clipsync.android.clips (from html) …`, then as `uri`.
* `richtext`: `clip seen: items=1 types=[text/html] #0{uri=none text=…ch html=…ch img=0}`,
  `clipboard changed: text/plain, N bytes`, `phone clip taken: text/plain, N bytes`.
* An HTML clip with neither a `content://` image nor text logs
  `nothing to forward: no readable image and no text`.

**C. Real apps (the four checks).** Watch `adb logcat -v time -s clipsync clipsync-helper`.
Laptop check after each phone copy: `xclip -selection clipboard -t TARGETS -o`.

1. Chrome: long-press an image → Copy image. Expected `clip seen: … uri=content://<Chrome's
   provider> …`, `image read: … sniffed image/png` (or jpeg/webp), `clipboard changed:
   image/…`, then `image kept: …` or `image converted: … -> image/png …`, `phone clip
   taken: image/png` (or jpeg). Laptop: `image/png` or `image/jpeg`; paste into a chat
   or LibreOffice.
2. Samsung Gallery: open a photo → ⋮ / long-press → Copy (to clipboard). Expected `image
   read: content://media …` (or a Samsung authority), `image/jpeg` kept, or `image/heic
   … -> image/jpeg …` converted; `phone clip taken: image/jpeg, N bytes`.
3. Screenshot: take one, open it in Gallery, Copy. Expected as 2, usually `image/jpeg`
   or `image/png`. Also try Samsung Notes: tap an image in a note → Copy (this is the
   shape that failed on 2026-12-05); expected `clip seen: … html=…ch img=1 …`.
4. Laptop → phone, paste in WhatsApp: on the laptop copy a test image
   (`xclip -selection clipboard -t image/png -i some.png`). Expected `hub clip received:
   image/png, N bytes`, `clipboard set: image/png as content://app.clipsync.android.clips`,
   then the echo `clipsync-helper: clipboard changed: image/png, N bytes`,
   `clipsync: image kept: …`, `not sent (echo, repeat or too large)`. In a WhatsApp chat,
   long-press the message box → Paste: the image preview opens. Repeat in Samsung Notes.

5. Big laptop image (B17): copy a PNG over 6,000,000 bytes on the laptop. The daemon
   logs `image shrunk to fit: image/png N bytes WxH -> image/jpeg M bytes WxH`, the
   phone logs `hub clip received: image/jpeg, M bytes`, and the laptop clipboard still
   holds the original.
6. Big phone image → laptop (B19): `--ei width 3000 --ei height 3000`, or a photo over
   1 MB. `xclip -selection clipboard -t TARGETS -o` must answer at once and the image
   must paste.

Report any app that refuses, with the log lines.

## Clean up
```bash
adb uninstall app.clipsync.android
```
Delete the `phone-test` files in `~/.config/clipsync/` when done.
