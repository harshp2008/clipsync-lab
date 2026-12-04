# Android device tests (Harsh runs these by hand)

Nothing here has been run on a phone. The APK builds; the Shizuku helper, service,
tiles and screens are untried code. Use **throwaway text**, never a real password.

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

**6. Configure the app.** To paste the token and key, use scrcpy with Ctrl+V, then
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

**14. Images.** Chrome on the phone: long-press an image → Copy image. Then:
```bash
xclip -selection clipboard -t TARGETS -o
```
Expected: `image/png` (or `image/jpeg`). Then copy an image on the laptop and paste it
into a phone chat. Note any app that refuses it.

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

## Clean up
```bash
adb uninstall app.clipsync.android
```
Delete the `phone-test` files in `~/.config/clipsync/` when done.
