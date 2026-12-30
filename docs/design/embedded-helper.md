# Embedded helper: one APK, no Shizuku app

Status: DESIGNED 2026-12-06 (written before the code, branch `feat/embedded-helper`). Sections
marked **VERIFIED** were checked on the A55 or against the real `adb` tool in the same run; the
record is `docs/experiments/2026-12-06-embedded-helper.md`. Everything else is a design or a
fact read from source code, and says so.

## 0. The problem in one example

Harsh reboots the phone. Today the clipsync service comes back, but phone-to-laptop stays off
until he opens the separate Shizuku app and taps Start (needs Wi-Fi and Wireless debugging). He
forgot once and nothing synced. Goal: the clipsync app does that step itself, and there is no
second app.

How: the clipsync app talks to the phone's own `adbd` over Wireless debugging (the same thing
the Shizuku app does), and through that adb session starts a small helper process of its own as
the `shell` user. The helper is the code we already run under Shizuku (`ClipHelperService`).

## 1. What the app uses Shizuku for today (audit of `main` at `453df41`)

Every privileged call, found by reading `android/app/src/main/java` (grep `Shizuku`, `shell`,
reflection):

| # | Call | Where | Why it needs shell |
|---|---|---|---|
| P1 | Build a `ClipboardManager` on a context whose package is `com.android.shell`, then `addPrimaryClipChangedListener` | `ClipHelperService.setSink` | Background clipboard access is only for the focused app, the IME and the system; `shell` holds `READ_CLIPBOARD_IN_BACKGROUND` |
| P2 | `ClipboardManager.getPrimaryClip()` from that manager | `ClipHelperService.forward` | Same |
| P3 | `IActivityManager.getContentProviderExternal` / `removeContentProviderExternal(AsUser)` | `ShellContent.withProvider` | Open a copied image URI under the shell identity that holds the clipboard's URI grant |
| P4 | `IContentProvider.getType` and `IContentProvider.openFile` with a shell `AttributionSource` | `ShellContent.type/open` | Same |
| -- | Clipboard **write** | `Clipboard.write` (app process) | Not privileged; stays in the app |
| -- | `Shizuku.bindUserService`, permission request, binder listeners | `SyncService`, `MainActivity` | Plumbing to start P1 to P4; replaced by our own starter |

The helper therefore exposes exactly: "watch the clipboard and hand each clip to the app"
(P1 to P4), plus `helperVersion()` and `destroy()` for its own life cycle. Nothing else: no
shell command API, no settings API, no package API. Granting `WRITE_SECURE_SETTINGS` is done
once through the adb session (section 4.1), not through the helper.

Later, notification sync will add a second watch (notification listener calls) to the same
helper, with the same caller check.

## 2. Licences and the build-or-vendor decision

| Candidate | Licence (checked 2026-12-06 on GitHub) | What we would take | Verdict |
|---|---|---|---|
| Shizuku server (`RikkaApps/Shizuku`) | Apache-2.0 (LICENSE file read) | Server, starter, manager pairing code | Not vendored. The server is a multi-client permission broker (per-app permission screen, Sui, remote processes, `newProcess`, user services for any app). We need about 5% of it |
| Shizuku-API (`RikkaApps/Shizuku-API`) | MIT | Already a dependency (old path). `UserService.create` shows how to build a package context in an `app_process` | Only the idea is reused (`ActivityThread.systemMain().getSystemContext()` then `createPackageContextAsUser`); written again in Kotlin, attributed in `NOTICE` |
| `mobile-dev-inc/dadb` | Apache-2.0 | adb protocol over TCP | No Wireless-debugging pairing, no STLS. Not enough |
| `MuntashirAkon/libadb-android` | No SPDX id on GitHub (custom/dual); pulls in `spake2-java` | Full adb client with pairing | `spake2-java` is **LGPL-3.0**: awkward inside an APK. Also brings Conscrypt and a BoringSSL-style native build. Rejected |
| `Flyfish233/Kadb` | Apache-2.0 | Kotlin adb client with pairing | Zero stars, one maintainer, multiplatform build. Too risky to depend on |
| Conscrypt | Apache-2.0 | `exportKeyingMaterial` for pairing | **Not needed on the phone**: Android 10+ has the public `android.net.ssl.SSLSockets.exportKeyingMaterial` (checked with `javap` on `android-36/android.jar`). Used only as a **test** dependency (`conscrypt-openjdk-uber`) so the pairing code can run on the laptop JVM |

**Decision: write our own minimal pieces, add no runtime dependency.**

* Server: a ~150-line `app_process` entry point (`HelperMain`) that builds the package context,
  creates the existing `ClipHelperService`, and hands its binder to the app. Smaller than
  stripping Shizuku's server, and it reuses the helper code that already ran on the phone.
* adb client: our own Kotlin code for the three things we need: (a) pairing (TLS 1.3 + SPAKE2 +
  AES-128-GCM), (b) connect (CNXN, STLS, TLS with our certificate), (c) one `shell:` stream. Plus a
  pure-Kotlin SPAKE2 over edwards25519 that matches BoringSSL byte for byte (no NDK on this laptop,
  and no native code means no per-ABI `.so`).
* Attribution: `NOTICE` names Shizuku/Shizuku-API (ideas: package-context creation, provider
  handoff, pairing flow with a notification reply), BoringSSL (`spake25519.cc`: the M/N point seeds
  and the algorithm, re-implemented), and AOSP adb (protocol constants). No source file is copied.

Why own SPAKE2 is acceptable: it is checked against the **real** `adb pair` of the laptop's
platform-tools (34.0.4): a test pairing *server* written with our code pairs with the real adb
*client* (section 3.6). The points M and N are derived from BoringSSL's seeds and compared with
its precomputed tables.

## 3. Starting without root

### 3.1 Pieces

```
 clipsync app (normal uid)                                    phone adbd (Wireless debugging)
 +------------------------------------------+   TLS 1.3        +----------------------+
 | HelperManager (state machine, backoff)   | ---------------> | pairing port (once)  |
 |  Pairing: SPAKE2 over TLS, code from a   |   127.0.0.1      | connect port         |
 |           notification reply            |                  |   shell: command     |
 |  AdbConnection: CNXN/STLS/TLS, shell:    |                  +----------+-----------+
 |  HelperProvider <-- binder --------------+---+                         | starts
 +------------------------------------------+   |                         v
                                                |    app_process (uid 2000 shell), nice name clipsync-helper
                                                +--- HelperMain -> ClipHelperService (P1..P4)
```

### 3.2 Key and certificate

* One RSA-2048 key per install, made with `KeyPairGenerator` (software key: TLS 1.3 needs
  RSA-PSS signatures from it inside Conscrypt, which an AndroidKeyStore key does not reliably do).
* At rest: PKCS#8 bytes encrypted with AES-256-GCM under an **AndroidKeyStore** key
  (`clipsync-adb-key`), stored in the app's private prefs. Same pattern as the token and E2E key in
  `ConfigStore`. Backups are off (`allowBackup=false`). Never logged.
* The adb public key format (`RSAPublicKey` struct: word count, `n0inv`, modulus and `R^2 mod n`
  little-endian, exponent; base64; then ` clipsync@phone`) is what pairing sends. Tested against
  a public key made by the real `adb keygen` (only the `.pub` file is a test fixture).
* A self-signed X.509 v3 certificate for that key, built with a ~100-line DER writer (no
  BouncyCastle). Used for both the pairing TLS and the connect TLS. adbd checks only that the
  certificate's key is one it paired with.

### 3.3 Pairing (once per phone install)

From `packages/modules/adb` (`pairing_connection.cpp`, `pairing_auth.cpp`, `aes_128_gcm.cpp`,
`tls_connection.cpp`, read 2026-12-06) and BoringSSL `spake25519.cc`:

1. Find the pairing port: mDNS service `_adb-tls-pairing._tcp` via `NsdManager`, keep only a
   service whose address is one of this phone's own addresses. Connect to `127.0.0.1:<port>`.
2. TLS 1.3 only, both sides present a certificate, nobody verifies it (SPAKE2 does the auth).
3. Export 64 bytes of keying material, label `"adb-label\0"` (10 bytes), no context.
4. SPAKE2 password = the 6 code digits (ASCII) followed by those 64 bytes. We are "alice", names
   `"adb pair client\0"` and `"adb pair server\0"` (16 bytes each, NUL included).
5. Packets: header `{u8 version=1, u8 type, u32 length big-endian}`; type 0 = SPAKE2 message (32
   bytes), type 1 = peer info. Each side writes its message, then reads the other's.
6. Key = SHA-512 transcript (BoringSSL order). AES-128-GCM key = HKDF-SHA256(key, no salt,
   info `"adb pairing_auth aes-128-gcm key"`, 16 bytes). Nonce = 12 bytes, a per-direction 64-bit
   counter little-endian in the first 8 bytes, starting at 0.
7. Send `PeerInfo` (8192 bytes: type 0 = RSA public key in adb format, NUL padded), encrypted.
   Read the phone's `PeerInfo` (type 1, device GUID). If it decrypts, pairing worked. A wrong code
   shows up as: the phone closes the connection (it cannot decrypt ours) or ours fails to decrypt.

Code entry: Android shows the code in Settings > Developer options > Wireless debugging > "Pair
device with pairing code". The app cannot read it. The wizard posts a notification with an
inline reply field (`RemoteInput`); the user pulls down the shade without leaving the Settings
dialog (the pairing port closes when the dialog closes) and types the 6 digits there. This is
the flow the Shizuku app uses.

### 3.4 Connect and start the helper (every boot / every helper death)

1. Find the connect port: mDNS `_adb-tls-connect._tcp` (own address only). The port changes every
   time Wireless debugging is switched on.
2. TCP to `127.0.0.1:<port>`. Send `CNXN(version 0x01000001, maxdata 1 MiB, "host::features=shell_v2")`.
   adbd answers `STLS(0x01000000)`; we answer `STLS`; then a TLS 1.3 client handshake on the same
   socket with our certificate (we ignore adbd's CA-list hint and always offer our key). adbd sends
   `CNXN` inside TLS. Any other answer = refused / not paired.
3. One stream: `OPEN(local, 0, "shell:<command>")`, collect `WRTE` (send `OKAY` after each) until
   `CLSE`. The command (built in `HelperLauncher`, all values are ours, no user text):

   ```
   [pkill -f '^clipsync-helper';]            only when no helper has attached for > 10 s (B45)
   (CLASSPATH='<our base.apk>' setsid /system/bin/app_process /system/bin
     --nice-name=clipsync-helper app.clipsync.android.helper.HelperMain </dev/null >/dev/null 2>&1 &);
   echo launched=1;
   pm grant app.clipsync.android android.permission.WRITE_SECURE_SETTINGS; echo grant=$?;
   echo authtime=$(settings get global adb_allowed_connection_time); echo tlsport=$(getprop service.adb.tls.port)
   ```

   **The launch comes first and `pm grant` after it, and the client never hangs up early (B45,
   found live 2026-12-06).** adbd kills the shell when the connection closes; `pm grant` is slow
   (about a second), and the first version closed the connection about 0.3 s after the command
   was accepted, so `app_process` never started. `HelperLauncher.launch` keeps the connection open
   and reads until the shell ends (EOF) or 15 s; a missing `launched=1` is a failure
   (`LaunchError.LAUNCH_NOT_CONFIRMED`) with the redacted output in Diagnostics. `pkill` is added
   only when the app has had no attached helper for longer than the attach timeout, never for one
   that is still starting or attached, and never for the one the previous attempt just launched.
   A helper left running by a dead app process is given 3 s to hand its binder over before the
   manager decides to launch (a second `start()` must not race it: seen on the phone, two helpers).
   No secret goes on this line (adbd logs `shell:` commands, see B32). `setsid` puts the helper in
   its own session so it survives the end of the shell stream. `pkill -x` does not work here: the
   kernel name (`comm`) of an `app_process` child stays `main`; only the command line carries
   `--nice-name`. The match is anchored (`^`) because the launching shell's own command line also
   contains the name (found on the phone, B42).
4. `HelperMain` (in the new process, uid 2000): main looper, system context, package context for
   `app.clipsync.android`, loads `ClipHelperService` from it, records our uid, APK path and signing
   certificate digest, then hands the binder to the app by calling our provider
   (`getContentProviderExternal` + `IContentProvider.call`, the call shape is picked by API level).

### 3.5 Finding the helper again

The helper keeps running when the app process dies. When the app's binder dies the helper looks
every 2 s (reading `/proc`, shell is in group `readproc`) for a process with our uid; when one
appears it hands the binder over again. It never starts a stopped app by itself. If our APK file
disappears (update or uninstall) or our signing certificate changes, the helper exits; the app
starts the new version.

### 3.6 How the protocol code is checked without the phone

* SPAKE2: the M and N points are rebuilt from BoringSSL's seeds and must equal the first entry of
  its precomputed tables; alice and bob of our code agree; a wrong password gives different keys.
* Pairing against the real adb: a JUnit test runs a pairing **server** made of our pieces
  (Conscrypt TLS on the JVM) and the laptop's real `adb pair 127.0.0.1:<port> <code>` against it,
  with its own adb server on a spare port and a throwaway `ANDROID_USER_HOME` in a sandbox.
  Success means our SPAKE2, label, HKDF, GCM nonces and framing match adb's. Our client uses the
  same pieces in the other role; client-vs-our-server is also tested.
* Connect: a fake adbd in a JUnit test (CNXN, STLS, TLS, shell stream). This does **not** prove
  the real adbd accepts us; only the phone can (needs-Harsh list). `LaunchShellTest` (B45): the
  fake adbd answers slowly and proves the client does not hang up before the output ends; a
  stream without `launched=1` and one that never ends both fail with a clear message and
  redacted output.

### 3.7 Manual check: early hang-up over USB (the B45 repro)

Shows that adbd really kills the shell on a hang-up, which is why the client must wait. With
the phone on USB (`$S` = serial, helper stopped with `adb -s $S shell "pkill -f '^clipsync-helper'"`
and the app's service stopped so it does not relaunch), run the launch command (without
`pkill`, with the real APK path from `pm path app.clipsync.android`) and hang up early:

```
timeout 0.12 adb -s $S shell "<launch command>"     # then: ps -A | grep clipsync-helper
```

Expected: hanging up after 0.05 s or 0.12 s leaves **no** helper (the old command order lost the
launch because `pm grant` came first); with the launch first the helper survives even a short
hang-up, and waiting for the command to finish always starts it. (Seen 2026-12-06 by Harsh's
chat session with the old order. Not re-run by this run: the live check used the app itself.)

## 4. Boot and auto-restart on a phone without root

Facts from AOSP `AdbService.java` / `AdbDebuggingManager.java` (frameworks/base main, read
2026-12-06). Samsung may change them; each is marked with what was seen on the A55.

| Mechanism | How | What works / what does not |
|---|---|---|
| `WRITE_SECURE_SETTINGS` | Granted once by our own adb session after pairing (`pm grant`). Then the app writes `Settings.Global.adb_wifi_enabled = 1` itself | Works on stock Android for a `development` permission granted by shell. Survives reboots and app updates; lost on uninstall. Checked in the app with `checkSelfPermission` |
| Wireless debugging after a reboot | AOSP keeps it on across a reboot (`persist.adb.tls_server.enable`) **only if Wi-Fi is connected when boot completes**; otherwise it is switched off | The app switches it on again (needs the permission above) |
| A new Wi-Fi network | adbd's manager checks the network's BSSID against "trusted networks"; if new, it switches Wireless debugging **off** and shows Android's own "Allow wireless debugging on this network?" dialog | Needs one human tap per new network ("Always allow on this network"). The app cannot bypass it and says so (state `NeedsWirelessDebugging`, reason `NETWORK_NOT_TRUSTED`) |
| Wi-Fi change / roaming | If Wi-Fi turns off or the **BSSID changes** (also between two access points of one mesh network), Android switches Wireless debugging off | The running helper is not affected (adbd itself keeps running). The app only needs adb again if the helper dies; it then switches it on again (trusted network: no dialog) |
| Boot | `RECEIVE_BOOT_COMPLETED` starts `SyncService` (foreground, type `connectedDevice`, allowed from boot even on Android 15). The service runs the helper state machine | A **force-stopped** app gets no boot broadcast until it is opened once (Android rule). The wizard says this |
| No Wi-Fi at boot | The state is `NeedsWifi`; a `ConnectivityManager` callback re-checks when Wi-Fi arrives and then starts the helper | Phone-to-laptop is off until Wi-Fi; laptop-to-phone is not affected |
| Helper died | Binder death -> state `Starting` (failure `HELPER_DIED`) -> restart with back-off 2, 4, 8, 15, 30, 60 s (then every 60 s) through adb | Needs Wi-Fi + Wireless debugging on (the app switches it on) |
| adb authorisation timeout | Android revokes a paired key not used for 7 days (setting `adb_allowed_connection_time`, default 604800000 ms; 0 = never). On this phone (en-GB) the developer option is **"Disable adb authorisation timeout"** (read from the A55's `SecSettings.apk` strings, 2026-12-06). It is currently **on** (value 0) | The adb session reads the value; if it is not 0 the app shows a warning with the exact option name. The app also reconnects once a day while Wireless debugging is on, which refreshes the key's last-use time. If revoked: state `NeedsPairing`, reason `AUTH_REVOKED` |
| Battery | `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` (system dialog) plus the Samsung list: Settings > Battery > Background usage limits > **Never sleeping apps** (path from One UI docs; the string was not in `SecSettings.apk`, it lives in Samsung's battery app; not verified on this phone) | Wizard step with the system prompt and a button to the app's battery page |
| Notifications | `POST_NOTIFICATIONS` (Android 13+) | Needed for the pairing-code reply and for the status notification. Without it pairing cannot be done from the shade; the wizard asks first |
| Turning off USB debugging / developer options | `adbd` stops and init kills everything it started, including the helper | Known Shizuku behaviour too. State `NeedsDeveloperOptions` |

Android versions:

| Version | Embedded helper |
|---|---|
| 10 (API 29) | **Unsupported**: no Wireless debugging. The app keeps the Shizuku path and the tiles (app `minSdk` stays 29) |
| 11 (30) | Wireless debugging + pairing exist. No persist-across-reboot property (AOSP added it later); the app switches it on at boot |
| 12, 12L (31, 32) | `AttributionSource` shapes for `IContentProvider` (already handled by `ShellContent`) |
| 13 (33) | `POST_NOTIFICATIONS` runtime permission |
| 14 (34) | Foreground-service types enforced (we declare `connectedDevice`, which needs one of a list of permissions; we hold `CHANGE_NETWORK_STATE`) |
| 15 (35) | Boot receivers may not start some FGS types; `connectedDevice` is not one of them. We target 34 anyway |
| 16 (36) | The A55 runs this (One UI 8.0.5). The current helper ran here under Shizuku |

Samsung One UI quirks: "Never sleeping apps" list; the Settings package is `SecSettings`; app
standby and "Put unused apps to sleep" can stop a background app; the en-GB strings say
"authorisation".

## 5. Hardening

* **Only our package can use the helper.** `ClipHelperService.onTransact` rejects any caller whose
  uid is not our app's uid. In the embedded mode `HelperMain` also records, at start, our APK
  path and signing-certificate SHA-256 and checks them again on `setSink`; if the package was
  replaced or its certificate differs, the helper exits.
* **Only shell can hand us a helper.** `HelperProvider.call` accepts a binder only when the calling
  uid is 2000 (shell) or 0 (root); the provider is also guarded by `INTERACT_ACROSS_USERS_FULL`
  (shell holds it, apps cannot).
* **Local only.** Binder between two processes on the phone. adb goes to `127.0.0.1`. The helper
  has no network code and opens no socket.
* **No content in logs.** The helper and the adb code log types, sizes, states and error class
  names, never clip text, never the pairing code, never key material. The diagnostics redactor
  removes anything that looks like a token, key, code or clip (tested).
* **The token and the E2E key never pass through the helper.** It only produces raw clips for
  the app; the app encrypts.
* **One client.** `setSink` replaces the previous sink; there is no permission screen and no API
  for other apps.
* Residual risk (honest): anything that can run as `shell` (a laptop paired over adb) can already
  read the clipboard; the helper adds nothing to that. Wireless debugging stays on while we use it
  (only paired keys can connect).

## 6. Minimum SDK, size, failure states

* Embedded helper: Android 11 (API 30) and newer. App `minSdk` stays 29 (Android 10 gets
  `Unsupported` and keeps the Shizuku path / tiles).
* Size (measured, same laptop, no minify in either build): debug APK 4,091,262 -> 26,989,807 bytes;
  release (unsigned) 3,395,963 -> 21,640,720 bytes. Almost all of it is Compose + Material 3,
  added only for the wizard and the diagnostics screen; the adb client and helper are small.
  Turning on R8 for release is the obvious fix and is listed as an open item, not done here.
* States (`HelperState`): `NotSetUp`, `NeedsDeveloperOptions`, `NeedsWirelessDebugging`, `NeedsWifi`,
  `NeedsPairing`, `Pairing`, `Starting`, `Running`, `Died` (no longer produced: a dead or failed helper of a paired phone stays in `Starting` with its failure and retries with back-off), `Unsupported`.
  `NeedsPairing` comes only from a phone that is not paired or a real authentication failure from adbd (`NOT_AUTHORIZED`: TLS refused, or closed right after TLS).
* Wizard resume (`WizardResume`): the saved step only covers pages without a requirement (welcome, the two "why we ask" pages, a skipped battery step). Every requirement is re-checked live (notifications, developer options and USB debugging, Wi-Fi, paired key present, helper alive); the wizard opens at the first step not actually done. "Re-run setup" opens at the welcome page. The main screen shows plain text "Helper running" with no set-up button once the helper runs; "Re-run setup", "Restart helper" and "Diagnostics" are under Settings.
* Failure reasons (`HelperFailure`), each with a plain sentence, why it matters and one action:
  developer options off; Wireless debugging off; network not trusted; Wi-Fi off; wrong or expired
  pairing code; pairing timeout; pairing service not found; adbd refused; authorisation revoked;
  helper died; secure-settings permission missing; battery optimisation; notifications denied;
  no Wi-Fi at boot. Table in `HelperFailure.kt`, tested so that every reason has all three.

## 7. Settings and the old path

* "Restart helper", "Re-run setup", "Diagnostics" (copyable, redacted).
* The helper setting ("Built-in helper" or "Shizuku app (the old way)", `HelperSetting.kt`; a switch named "Use the
  old Shizuku app instead" until 2026-12-30): in Shizuku mode the app never starts the embedded helper and binds through
  Shizuku exactly as before; in built-in mode it never touches Shizuku.
* The mode changes only when the user picks it: in that setting, or in the wizard by tapping "Start pairing" (or
  "Already paired: skip"), which says so when it leaves Shizuku. Pairing and launching run inside the embedded mode. If
  setup then fails, phone-to-laptop stays paused with a failure card until it is fixed or Shizuku is picked again. The
  Shizuku app may stay installed; it is ignored.
* The first value is decided once, at process start, and stored (`HelperMode.kt`, B71). A new install: built-in. An
  install that already has settings and no stored value: Shizuku only if the Shizuku app is installed and the built-in
  helper was never paired or set up (a phone set up before the built-in helper keeps working when updated).
