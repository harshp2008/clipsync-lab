# Embedded helper: one app, no Shizuku (CC-clipsync-embedded-helper)

* Date: 2026-12-06, 12:11 to 13:10 IST (06:41 to 07:40 UTC). Phone checks 12:44 to 12:53 IST.
* Model: Opus 5.5 (`claude-opus-5-5`), effort high, as asked.
* Laptop: Python 3.12.3; box-like venv Python 3.13.17 (websockets 15.0.1, no Pillow, `PYTHONPATH`
  unset); JDK 21; AGP/Gradle as pinned in `android/`; Compose BOM 2025.09.00 (Material 3 1.4.0).
* Phone: Galaxy A55 (SM-A556E), serial `RZCX809Y0FT`, Android 16 / API 36, One UI 8.0.5, build
  `BP4A.251205.006.A556EXXSIDZI3`, en-GB. USB adb only.
* Branch: `feat/embedded-helper` from `main` at `453df41`. **Nothing pushed, nothing merged.**
* Tag before starting: `pre-embedded-helper-2026-12-06` on `453df41`.
* Commits: `29f5eca` (design, written before code), `0e12b42` (adb client), `1af9dfe` (helper
  process), `400af7b` (lifecycle, wizard, diagnostics), `2cc4fc2` (NOTICE, design corrections),
  plus the records commit.
* Result: **built and unit-tested; the helper process, its handoff, death, restart and update paths
  ran on the real phone over USB adb.** The app's own Wireless-debugging pairing and connect, the
  wizard on screen, and boot were **not** run on the phone: they need Harsh (list below).

## Design decisions (details in `docs/design/embedded-helper.md`)

| Decision | Why |
|---|---|
| Own minimal `app_process` server (`HelperMain`, about 180 lines) instead of vendoring Shizuku | The helper we already had (`ClipHelperService`) only needs a shell-uid process and a way to hand its binder over. Shizuku's server is a multi-client manager with permission UI, Sui and many APIs we must not ship. Shizuku is Apache-2.0, Shizuku-API MIT: ideas reused and attributed in `NOTICE`, no code copied |
| Own adb Wireless-debugging client (pairing, STLS connect, one shell stream) in Kotlin, no runtime library | `dadb` (Apache-2.0) has no pairing; `libadb-android` needs `spake2-java` (LGPL-3.0, rejected); Kadb (Apache-2.0) is unmaintained (0 stars). Our client is about 800 lines of Kotlin with no native code |
| Pure-Kotlin SPAKE2 over edwards25519 matching BoringSSL | No NDK; no per-ABI `.so`. Proven against the **real** laptop `adb pair` (platform-tools 34.0.4): a test pairing server made of our code paired, and a wrong code was refused |
| TLS keying material via `android.net.ssl.SSLSockets.exportKeyingMaterial` | Public API from 29; no Conscrypt in the APK (Conscrypt is a test-only dependency on the JVM) |
| adb RSA key wrapped by an AndroidKeyStore AES-256-GCM key | The key never leaves the app's storage unencrypted; refreshed after 3 days of use |
| Helper started under `setsid`, reparented to init | Survives the end of the shell stream and the app's death (seen: PPID 1) |
| Binder handoff through our own provider, allowed only for uid 2000/0, guarded by `INTERACT_ACROSS_USERS_FULL` | Apps cannot hand us a fake helper; the helper accepts calls only from our uid and while our APK and signature are unchanged |
| Embedded helper needs Android 11+, app `minSdk` stays 29 | Wireless debugging starts at 11; Android 10 keeps the Shizuku path |
| Compose + Material 3 only for the wizard and diagnostics | Asked for. M3 1.4.0 has only the `ExperimentalMaterial3ExpressiveApi` annotation and tokens, no public Expressive components, so standard M3 is used |
| "Use the old Shizuku app instead" switch: on for existing installs, off for new ones | Harsh's phone keeps working after the update until he runs the wizard |

## What ran on the phone (12:44 to 12:53 IST)

All over USB `adb shell`; the app's own adb client was **not** used, because that needs pairing
(a human). `WRITE_SECURE_SETTINGS` was **not** granted, so the app could not change any setting.

| Check | Result |
|---|---|
| `adb install -r` of the debug APK over the existing app (same key, data kept) | Success, three times; the service resumed and reconnected to the hub each time |
| Facts read by the app (`DebugHelperActivity --es do facts`) | sdk 36, developer options on, USB debugging on, Wi-Fi on, Wireless debugging **off** (`adb_wifi_enabled` readable), no secure-settings permission, not paired. Warning: `BATTERY_OPTIMIZED` |
| Authorisation-timeout option | Named **"Disable adb authorisation timeout"** in One UI 8 en-GB; `adb_allowed_connection_time` = 0, so it is **on** |
| The launch command (same as `HelperLauncher.command`, minus `pm grant`) | Helper runs as uid 2000, PPID 1; app logs `embedded helper attached`, state `Running` |
| Launch again over a running helper | Old helper killed, new one attached, the launching shell survived (`launched=1`), exactly one helper (after the B42 fix) |
| Kill the helper | App: `embedded helper gone` -> `Died (HELPER_DIED)` -> `NotSetUp` (correct: not paired, so no adb restart) |
| Crash the app (`am crash --user 0`) | Service restarted, the helper noticed the dead sink and handed its binder to the new process within about 2 s; state `Running` again (after the B43 fix) |
| Replace the APK while the helper runs | Helper logs `clipsync was updated or removed; exiting` and exits |
| Clipboard change events in the helper | Received. Reads returned **null** because the phone was **locked**: AOSP `ClipboardService.getPrimaryClip` returns null for any caller while `isDeviceLocked` (read in the source). Not our bug; reading real content needs the phone unlocked (needs Harsh) |
| Provider handoff refused for others | `call` from the app uid via `run-as` was refused by the provider permission; as shell without a binder it returned null |
| Debug dry run (debug builds only) | On during the checks, so nothing from the phone was sent to the group. Hub clips still arrived (normal) |

Restored at 12:52: helper killed, mode back to **Shizuku**, dry run **off**. The notification reads
"Phone→laptop paused: start Shizuku" exactly as before the run (Shizuku is installed but not running,
as found). The new APK stays installed. No phone setting was changed.

## Tests

| Run | Result |
|---|---|
| Android unit tests before (`453df41`) | 52 tests: 51 passed, 1 skipped |
| Android unit tests after (`clean assembleDebug assembleRelease testDebugUnitTest`) | **94 tests: 92 passed, 0 failed, 2 skipped**. Skips: the existing sandbox test and `PairingTest`'s real-adb test (runs only with `CLIPSYNC_ADB_SANDBOX`, via `scripts/adb_pair_check.sh`, which passed earlier this run) |
| New tests | `Spake2Test` 9, `AdbKeyTest` 3, `PairingTest` 4, `AdbConnectionTest` 5, `HelperMachineTest` 15, `LauncherAndDiagnosticsTest` 6 |
| Python 3.12, three consecutive full runs (no Python file changed on this branch; live laptop daemon running, not touched as the prompt asked) | **635 passed, 1 error**, three times (115 to 120 s). The error is B41 (below) |
| Python 3.13 venv, `PYTHONPATH` unset, three consecutive full runs | **628 passed, 6 skipped, 1 failed, 1 error**, three times (139 to 152 s). The failure is `test_state_isolation.py::test_real_state_dir_is_untouched_by_the_whole_suite` (B41); the error is B41 again; the 6 skips are B17's Pillow tests |
| Why these are B41 and not this branch | The ERROR is always reported against the **last collected test** (3.12: `test_daemon_process_exits_cleanly_on_sigterm_while_retrying`; 3.13: `test_beacon_vector_authenticates`), which is where pytest reports a failing **session** fixture teardown: `_hermetic_xdg_state` compares the real `~/.local/state/meshcore`. Both tests pass alone. The live daemon rewrote `known_devices.family-a.json` there at 12:58:27, during the runs. This also explains the "unexplained ERROR" of the status-routing record. Not re-run with the daemon stopped (the prompt says not to touch it), so **the gate is not clean on this machine as it runs today** |

## Size (same laptop, no minify in any build)

| APK | Before (`453df41`) | After | Change |
|---|---|---|---|
| debug | 4,091,262 bytes | 26,989,807 bytes | +22.9 MB |
| release, unsigned | 3,395,963 bytes | 21,640,720 bytes | +18.2 MB |

Almost all of it is Compose + Material 3 (the wizard and diagnostics). R8 is off in this project;
turning it on for release is the obvious fix and was **not** done (open item).

## Bugs

| ID | What | Status |
|---|---|---|
| B42 | `pkill -x clipsync-helper` never matched: the kernel name (`comm`) of an `app_process` child stays `main`. A launch would have left the old helper running next to the new one. Found on the phone | **Fixed**: `pkill -f '^clipsync-helper'` (anchored, so the launching shell, whose command line contains the name, is not killed). Test updated |
| B43 | After the app process died, the helper never handed its binder to the restarted app: `isBinderAlive` stays true until a call fails, and a locked phone makes no calls. Found on the phone | **Fixed**: death link on the sink, plus a ping in `hasLiveSink()`. Verified with `am crash` |
| B41 | (existing) The Python suite's real-state-dir guard fails next to the live laptop daemon; now explained: the "unexplained ERROR" is the same guard's session teardown, reported against the last collected test | Open, low (see Tests) |
| B44 | After switching to the Shizuku path, `HelperManager` keeps reporting its last state (e.g. `Running`) in diagnostics and the debug facts. The main screen and notification are right (they show the Shizuku text) | Open, cosmetic |

Known exception (not a bug): clipboard reads return nothing while the phone is locked (Android rule, any app).

## Not done, not tested (read this)

* The app's own pairing with the phone's adbd, connect, `pm grant` and launch: built and tested on
  the laptop (real `adb pair` against our server; fake adbd for connect), **never run against the
  phone's adbd**. This is the main risk.
* The Compose wizard and diagnostics screens were never seen on screen (phone locked, no human).
* Switching Wireless debugging on with `WRITE_SECURE_SETTINGS`, the trusted-network dialog, boot with
  and without Wi-Fi, the battery prompts and Samsung "Never sleeping apps": not run.
* Reading real clip content through the embedded helper: needs an unlocked phone.
* Android 11 to 15: no device; the table in the design is from AOSP source, not tests.
* R8 for release (size) not tried.

## Needs Harsh (6 steps)

1. Unlock the phone, open clipsync, tap **Set up the built-in helper** and follow the wizard
   (allow notifications and battery; add clipsync to Settings > Battery > Background usage limits >
   Never sleeping apps).
2. At **Start pairing**: in Wireless debugging tap **Pair device with pairing code**, keep it open,
   pull down the shade and type the 6 digits into clipsync's notification.
3. Check the wizard reaches **Running**, then copy some text in another app with the phone unlocked
   and see it arrive on the laptop.
4. Reboot once with Wi-Fi on; after unlocking, check Settings > clipsync shows the helper Running
   without doing anything.
5. If Android asks "Allow wireless debugging on this network?", tap **Always allow**.
6. Report what happened (or copy Diagnostics). If anything fails, turn on **Use the old Shizuku app
   instead** to get the old behaviour back.

## Revert

* Code: `git checkout main` (this branch is not merged). The tag `pre-embedded-helper-2026-12-06`
  marks the start. Delete `feat/embedded-helper` to drop everything.
* Phone: the new APK is installed but runs the old Shizuku path. To go back to the old APK, install
  the `main` build with `adb install -r` (same debug key, data kept).

## Done / to do

Done: design (before code), licence check and NOTICE, adb client (pairing, connect, shell), helper
process and handoff, state machine, wizard, diagnostics with redactor, settings switch, unit tests,
phone checks above, B42 and B43 fixed, phone restored.

To do: the needs-Harsh list; R8 for release; B44; notification sync on top of the helper (later);
remove the Shizuku path only after Harsh confirms.
