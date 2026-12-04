# clipsync Android (spike)

Design: [../docs/design/android-app.md](../docs/design/android-app.md). Manual device
tests: [../docs/research/android-device-tests.md](../docs/research/android-device-tests.md).
Ran on a Galaxy A55 on 2026-12-05 (text both ways). The image path of the
2026-12-05 build has **not** run on a device yet.

Debug builds are signed with `~/.android/debug.keystore` (pinned in
`app/build.gradle.kts`) so `adb install -r` keeps the app's settings. Debug builds also
contain `DebugClipActivity`, which puts a generated test image on the clipboard:
`adb shell am start -n app.clipsync.android/.DebugClipActivity --es variant uri`
(see `docs/research/android-device-tests.md`, "Images").

Debug builds can also be configured from the laptop, without typing on the phone
(`DebugConfigActivity`, used on the A55 2026-12-05):
`python3 scripts/phone_configure.py ~/.config/clipsync/phone-test.toml --serial SERIAL`

## Build (from the repository root)

Needs JDK 17+, Android SDK platform 36 and build-tools 35.0.0, `ANDROID_HOME` set.

```bash
./android/gradlew -p android assembleDebug testDebugUnitTest
```

APK: `android/app/build/outputs/apk/debug/app-debug.apk`

## Interop check against the Python hub (loopback, throwaway secrets, fake clipboard)

```bash
python3 scripts/android_interop_check.py -- ./android/gradlew -p android testDebugUnitTest --tests '*InteropTest' --rerun
```

Without that script the interop test is skipped.

## Layout

| Path under `app/src/main/java/app/clipsync/android` | What |
|---|---|
| `wire/` | Fernet, frames, versions, loop prevention; no Android types |
| `clip/` | generic clip blob, image sniffing and size fitting, item picking (pure); image conversion and ClipData reading (Android) |
| `net/HubClient.kt` | stub hub client and the one-shot tile calls; no Android types |
| `helper/ClipHelperService.kt` | Shizuku user service (shell uid): clipboard listener |
| `helper/ShellContent.kt` | opens copied content URIs with the shell's identity (hidden APIs) |
| `SyncService.kt` | foreground service, boot receiver |
| `Tiles.kt` | Send / Get Quick Settings tiles and their invisible activity |
| `Clipboard.kt`, `ConfigStore.kt`, `MainActivity.kt` | clipboard writes, secrets, setup |

Unit tests read `../tests/vectors/clipsync_wire_v1.json`, the same file the Python
tests check.
