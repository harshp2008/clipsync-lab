# clipsync Android (spike)

Design: [../docs/design/android-app.md](../docs/design/android-app.md). Manual device
tests: [../docs/research/android-device-tests.md](../docs/research/android-device-tests.md).
**Never run on a device or emulator.**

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
| `net/HubClient.kt` | stub hub client and the one-shot tile calls; no Android types |
| `helper/ClipHelperService.kt` | Shizuku user service (shell uid): clipboard listener |
| `SyncService.kt` | foreground service, boot receiver |
| `Tiles.kt` | Send / Get Quick Settings tiles and their invisible activity |
| `Clipboard.kt`, `ConfigStore.kt`, `MainActivity.kt` | clipboard writes, secrets, setup |

Unit tests read `../tests/vectors/clipsync_wire_v1.json`, the same file the Python
tests check.
