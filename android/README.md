# clipsync Android (spike)

Design: [../docs/design/android-app.md](../docs/design/android-app.md). Manual device
tests: [../docs/research/android-device-tests.md](../docs/research/android-device-tests.md).
Ran on a Galaxy A55 on 2026-12-05: text and images both ways (images with debug-tool
clips; real apps not yet checked).

Debug builds are signed with `~/.android/debug.keystore` (pinned in
`app/build.gradle.kts`) so `adb install -r` keeps the app's settings. Debug builds also
contain `DebugClipActivity`, which puts a generated test image on the clipboard:
`adb shell am start -n app.clipsync.android/.DebugClipActivity --es variant uri`
(see `docs/research/android-device-tests.md`, "Images").

Debug builds can also be configured from the laptop, without typing on the phone
(`DebugConfigActivity`, used on the A55 2026-12-05):
`python3 scripts/phone_configure.py ~/.config/clipsync/phone-test.toml --serial SERIAL`

## Build (from the repository root)

Needs JDK 17 to 21 (JDK 25 fails with "What went wrong: 25.0.5.1", 2026-12-24: set `JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64` where 25 is the default), Android SDK platform 37.1 (`platforms;android-37.1`) and build-tools 36.0.0, `ANDROID_HOME` set.
The build is Gradle 9.5.1, Android Gradle plugin 9.3.3, Kotlin 2.2.21 and Compose BOM 2026.12.00 (Material 3
1.5.0, which needs that toolchain); `targetSdk` stays 34.

First build the built-in Tailscale library, `app/libs/tsbridge.aar` (not committed; again after
any change under `tsbridge/`). It needs Go and an Android NDK (`ANDROID_NDK_HOME`), and
downloads Go modules. Design: [../docs/design/embedded-tailscale.md](../docs/design/embedded-tailscale.md).

```bash
scripts/build_tsbridge.sh
```

```bash
./android/gradlew -p android assembleDebug testDebugUnitTest
```

APK: `android/app/build/outputs/apk/debug/app-debug.apk`

## Helper mode check on an emulator

`python3 scripts/android_helper_mode_check.py android/app/build/outputs/apk/debug/app-debug.apk --serial emulator-5554`
checks that the phone-to-laptop helper mode changes only when picked (B71): a fresh install, saving, switching both
ways, restarts; with `--old-apk` also the update from a build before the fix. It uninstalls the app, so it refuses
anything but an emulator.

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
| `tailnet/` | built-in Tailscale: pure logic and controller, the Android side, sign-in screen |
| `helper/ClipHelperService.kt` | Shizuku user service (shell uid): clipboard listener |
| `helper/ShellContent.kt` | opens copied content URIs with the shell's identity (hidden APIs) |
| `SyncService.kt` | foreground service, boot receiver |
| `Tiles.kt` | Send / Get Quick Settings tiles and their invisible activity |
| `Clipboard.kt`, `ConfigStore.kt`, `MainActivity.kt` | clipboard writes, secrets, setup |

Unit tests read `../tests/vectors/clipsync_wire_v1.json`, the same file the Python
tests check.

## Pairing check against the real adb (built-in helper)

`scripts/adb_pair_check.sh` runs `PairingTest`'s real-adb case: a pairing server made of the app's
own Kotlin code, and the laptop's real `adb pair` against it, on a spare adb server port with a
throwaway `ANDROID_USER_HOME` in a `/tmp/w11c-sandbox.*` directory (removed afterwards). It needs
`adb` on `PATH` and `ANDROID_HOME`. It does not touch the phone or your adb keys.

Debug builds also have `DebugHelperActivity` (guarded by `DUMP`, so only `adb shell` can start it):
`adb shell am start -n app.clipsync.android/.DebugHelperActivity --es do facts` (or `diag`,
`mode --es value embedded|shizuku`, `dryrun --ez value true|false`); output goes to logcat tag
`clipsync-debug`. Dry run stops the phone from sending clips to the group during a test.
