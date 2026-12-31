# 05. Android

Detail docs: `docs/design/android-app.md`, `docs/design/android-wire-format.md`,
`docs/research/android-seamless-clipboard.md`, `docs/research/android-device-tests.md`,
`android/README.md`. This file is the plain overview plus the reasoning from the design chats.

## 1. Why Android is the hard half

Since Android 10 (API 29), `ClipboardManager.getPrimaryClip()` is allowed only for: the app
that currently has input focus, the default keyboard (IME), and the system (uid 1000). A
background service is none of those, so the read is **denied and returns null**. Worse, null
means either "empty" or "denied"; the app cannot tell the difference (a documented
accessibility-service case reports success with empty text while logcat says "Denying
clipboard access... application is not in focus"). A **foreground service does not help**: the rule is
about focus, not process priority. It is a hard-coded privacy rule, not a missing permission.

Writing the clipboard in the background needs no privilege. Reading is the problem, and it
only matters for phone to laptop; laptop to phone is easy.

Android 13+ also clears the primary clip about 60 minutes after it was set. So a "catch-up"
feature can never rely on the phone's own clipboard history.

## 2. Options that were weighed (and the decision)

| Option | Verdict |
|---|---|
| Plain background read | Blocked by the rule above |
| Accessibility service | Unreliable (returns null, OEM kills it); rejected |
| Overlay-window polling | Works but visible and heavy; rejected |
| `READ_LOGS` via ADB (what ClipCascade does) | Conflicts with start on boot (the permission popup is dismissed on boot); rejected |
| Root | The only 100% path, but root downsides; not pursued |
| Samsung system utility (what Phone Link uses) | Privileged; not available to us |
| **Shizuku** | **Chosen (D1).** A shell-uid process can read the clipboard in the background; proven on the phone with scrcpy 5.0.1 (no taps). Honest reliability about 90 to 95%; the gap is Shizuku's own lifecycle after a reboot |
| Shizuku AppOps `READ_CLIPBOARD` grant (LocalShare trick) | Considered: permanent grant with no resident service; but loses background writes, so not adopted |
| Flutter package `clipshare_clipboard_listener` (text + images + Shizuku) | Considered; the project went with **its own Kotlin app** (D2) |
| Quick Settings tile / notification action | **The floor.** Zero permissions, works everywhere; the app must show which mode it is in ("automatic (Shizuku)" vs "manual") |

DECIDED 2026-12-04: **D1** Shizuku helper with one tap to restart it after a phone reboot.
**D2** own Android app. **D4** mom's phone gets one-tap Quick Settings tiles instead of the hands-free setup.
Harsh accepts sideloading and scary permissions; Play Store is not a goal.

## 3. Two processes

```
 app process (normal uid)                      helper process (shell uid 2000, via Shizuku)
 +------------------------------+   binder     +-------------------------------+
 | SyncService (foreground)     | <- onClip -- | ClipHelperService             |
 |  HubClient + SyncState       |   (pipe fd)  |  OnPrimaryClipChanged         |
 |  keys, token, network        |              |  reads text / image URI       |
 |  writes the clipboard        |              |  no network, no keys          |
 | MainActivity, 2 tiles, boot  |              +-------------------------------+
 +--------------+---------------+
                | websocket, meshcore protocol, Fernet end to end
                v
        hub (TV box, else laptop) TCP 48765
```

The helper only reads and forwards. Reading uses a `ClipboardManager` built on a context that
names `com.android.shell` (what scrcpy does). Because a binder transaction cannot carry 1 MB,
clips cross through a pipe as a generic **blob** (MIME type, optional name, bytes).

The helper forwards every clip it can read, including ones an app flags
`EXTRA_IS_SENSITIVE`: **clipsync does not protect passwords or secrets.** Clips are
encrypted end to end between your own devices. (The skip was removed 2026-12-05.)

## 4. Features and their state

| Feature | State |
|---|---|
| Fernet, frames, hello, versions, loop prevention in Kotlin | BUILT, tested against Python vectors (51 Kotlin tests pass, 1 skipped without the interop script) |
| Hub client (stub) and tile send/fetch logic | BUILT, tested against the Python hub on loopback |
| Shizuku helper, foreground service, notification | VERIFIED 2026-12-05 on A55: text both ways; phone to laptop with another app in front (helper to app about 35 ms) |
| Image path (shell-identity URI reads, conversion, ImageProvider) | VERIFIED 2026-12-05 with debug-tool clips (content URI, JPEG, WebP, over 1 MB, phone shrink, laptop shrink); **real apps still to check** |
| Setup screen (says whether settings are saved, B27), debug configure intent (`scripts/phone_configure.py`, secrets over stdin, B32) | Used on the phone 2026-12-05 |
| Service resumes after an app update and when the app is opened (B26) | VERIFIED 2026-12-05 |
| Helper bound again until connected, also after it dies (B29) | VERIFIED 2026-12-05 |
| Quick Settings tiles (Send clip / Get clip), invisible activity, boot receiver, Keystore | BUILT, **never run** |
| Built-in helper (no Shizuku app): own Wireless-debugging adb client (SPAKE2 pairing, STLS connect, shell stream), own `app_process` helper, state machine, Compose setup wizard, redacted diagnostics, "Use the old Shizuku app instead" switch (`feat/embedded-helper`, 2026-12-06, `docs/design/embedded-helper.md`) | BUILT; pairing proven against the laptop's real `adb pair`; helper launch, handoff, death, app-crash re-handoff and APK-replace exit **VERIFIED on the A55 over USB adb**. The app's own pairing/connect against the phone's adbd, the wizard on screen and boot: **not run** (needs Harsh) |
| Hub election/failback, UDP discovery in Kotlin | DESIGNED ONLY. The stub tries a fixed address list (spaces or commas in the hub address field); after a working link drops it tries the first again, which with B30 gave a working failback on the phone 2026-12-05. It does not probe while connected |
| "Join a group": the app shows a code, a laptop of the group types it, the settings arrive by themselves. Works through the built-in Tailscale. Then the app follows the group's device list: it takes a new group key by itself and stops when it was removed (`JoinActivity`, `mesh/`, 2026-12-24) | **VERIFIED 2026-12-24 on the tablet** in a throwaway group: join, text both ways, new key, removal, join again. Not tried on the A55 |
| Approving another device, removing one, or scanning a QR code from the app | **not built**: use a laptop of the group |
| "Too large" notification, "Never sleeping apps" prompt, age limit on the stored value | DESIGNED ONLY |
| Files, contacts | Not built; generic blob path ready, wire kind reserved |

## 5. Setup after a reboot

`BootReceiver` restarts the service if background sync was on, after a reboot or an app update;
opening the app does the same. Laptop to phone works at once.
Shizuku is NOT running after a reboot, so the notification reads "Phone to laptop paused:
start Shizuku". One tap on Start in Shizuku (needs Wi-Fi and wireless debugging on; pairing is
remembered, to be confirmed). The app notices the Shizuku binder and rebinds the helper by
itself. Ideas not built: a watchdog, `WRITE_SECURE_SETTINGS` to re-enable wireless debugging, a
self-contained single-APK helper (check licences first): **built on `feat/embedded-helper`** (see
the next paragraph). **Harsh once forgot to enable Shizuku
and phone to laptop silently did not work: the notification must stay prominent.**

**Built-in helper (2026-12-06, not merged, partly verified).** After a one-time pairing in the
wizard, `SyncService` runs `HelperManager`: Wi-Fi -> switch Wireless debugging on if needed (with
`WRITE_SECURE_SETTINGS`, granted once by our own adb session) -> find adbd over mDNS -> connect
with our Keystore-wrapped key -> launch the helper with `app_process` as shell -> the helper hands
its binder to our provider. Boot uses the same path (no tap). A new Wi-Fi network still needs one
"Always allow" tap (Android's dialog). Reads return nothing while the phone is locked (Android rule).
Existing installs stay on Shizuku until the wizard is run; new installs use the built-in helper.

## 6. Reconnect, battery

* Back-off 1, 2, 5, 10, 30 s; reset on network; WebSocket ping every 30 s.
* Offline queue is **one slot** in memory (see `03` section 5).
* Event driven, no clipboard polling. Costs: the foreground service, the socket, a ping every
  30 s. Foreground service type `connectedDevice`. One UI will likely need the app and
  Shizuku under "Never sleeping apps". Not measured; lengthen the ping first if drain is high.

## 7. Mom mode (tiles, no Shizuku, no service) (BUILT, NOT RUN)

Setup choice "Save only", then two tiles:
* **Send clip:** copy, tap, an invisible activity takes focus (the only way a normal app may
  read), connects, waits up to 1.5 s for the hub's value so the new version is newer, sends,
  disconnects. Toast "Sent" / "Hub unreachable".
* **Get clip:** tap, connect, take the stored value, put it on the clipboard, paste.
No battery cost between taps. Limits: nothing arrives unless she taps; after a hub restart
the box has nothing to give until a device reconnects; "Get clip" shows "Nothing received" if
the stored value is the one this phone sent.

## 8. Secrets and setup

Token and E2E key wrapped with an Android Keystore key; backups off; setup screen blocks
screenshots. Set up with "Join a group" (2026-12-24): type the hub's address, then the code the app shows on a laptop of
the group (`clipsync approve`). Entry by hand still works. The device's own two long-term keys are wrapped the same way.
The token crosses `ws://` in clear (B4).

## 9. Device test status (`docs/research/android-device-tests.md`, 17 steps)

8 verified on the phone; steps 9 to 17 mostly not run. Step 13 (a password-manager copy) now
expects the clip to arrive. Still owed by Harsh: the four real-app image checks (Chrome "Copy image", Samsung
Gallery, screenshot copy, paste into WhatsApp), the Gboard history re-copy test, and the
Android test plan T0 to T8 in `android-seamless-clipboard.md` (**T2 first**).

## 10. Known Android facts to remember

* A55, Android 16, One UI 8.0.5. A debug build is signed with `~/.android/debug.keystore` so `adb install -r` keeps settings (the earlier APK used a deleted throwaway key and needed one uninstall: B16).
* Debug-only `DebugClipActivity` puts generated test clips on the clipboard:
  `adb shell am start -n app.clipsync.android/.DebugClipActivity --es variant uri`.
  With `--es variant text --es value CLIPSYNC-TEST-1` (only that prefix) it sets that text;
  add `--ez sensitive true` to mark it as password managers do.
* The phone's `adbd` logs the whole command of `adb shell <command>`: never put a secret on
  one (B32).
* Build: `./android/gradlew -p android assembleDebug testDebugUnitTest` (JDK 17+, SDK platform 36, build-tools 35.0.0, `ANDROID_HOME`). APK: `android/app/build/outputs/apk/debug/app-debug.apk`.
* Android allows one active VPN: Tailscale occupies it.
