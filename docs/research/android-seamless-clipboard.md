# Android: truly automatic (no-tap) phone → laptop clipboard

Research run 2026-12-04 (diag/clipsync-audit-2026-12-04). Target: stock Samsung Galaxy
(One UI), sideloaded personal app, no root. Nothing here was tested on a phone; the
test plan at the end is for Harsh to run.

Labels: **[V]** verified against the cited source in this run; **[I]** inferred
(reasoned from sources or experience, not confirmed); **[?]** unknown, settled by the
test plan.

## TL;DR

* **Yes, tap-free phone → laptop is possible on stock Samsung without root**, but only
  by borrowing a privilege that normal apps lack. The cleanest one: a small helper
  process running as the **ADB shell user**. The shell package holds
  `READ_CLIPBOARD_IN_BACKGROUND` **[V]**, so a helper started through ADB (directly or
  via **Shizuku**) can listen for every clipboard change in the background, which is
  how scrcpy syncs the phone clipboard to the computer "whenever it changes" **[V]**.
* **The catch:** that helper dies on every phone reboot and has to be re-armed
  (one tap in Shizuku over Wi-Fi, or a cable/ADB command). Stock Shizuku says so
  plainly **[V]**. A Shizuku fork claims start-on-boot with a one-time
  `WRITE_SECURE_SETTINGS` grant **[V claim, untested]**.
* **Fallback:** the ClipCascade / KDE Connect trick (grant `READ_LOGS` +
  `SYSTEM_ALERT_WINDOW` once via ADB; watch your own log for "clipboard denied", flash an
  invisible window to grab focus and read). Survives reboot without re-granting, but
  ClipCascade says it prompts every time its foreground service starts **[V]** and it is
  a race-prone hack.
* **Phone Link / Link to Windows is not copyable.** Microsoft says clipboard access
  needs "special OEM integration" with Samsung **[V]**: it is a preinstalled partner app
  with privileges a sideloaded app cannot get.
* **Laptop → phone is easy:** writing the clipboard from a background service is not
  restricted (only reads are) **[I, consistent with KDE Connect/Phone Link reports that
  PC→phone works while phone→PC fails [V]]**.

## The restriction

Android 10+: an app cannot read clipboard data "Unless your app is the default input
method editor (IME) or is the app that currently has focus" **[V]** ([Android 10
privacy changes](https://developer.android.com/about/versions/10/privacy/changes#clipboard-data)).
Android 12+ also shows a toast "APP pasted from your clipboard" the first time an app
reads another app's clip **[V]** ([Android 12 behavior
changes](https://developer.android.com/about/versions/12/behavior-changes-all)); there is
a system privacy toggle to turn these alerts off **[I: AOSP "Show clipboard access";
Samsung path to confirm in T6]**.

## Options evaluated

| # | Approach | No taps? | Survives app kill | Survives reboot | Re-grant how often | Battery | Version / One UI limits | Images |
|---|---|---|---|---|---|---|---|---|
| a1 | **Shell-UID helper via raw ADB** (`adb shell app_process ...`, scrcpy-style) | Yes **[V scrcpy]** | Yes, helper is a separate process **[I]** | **No** | After every reboot, rerun from laptop (needs wireless debugging on, or USB) | Low: event-driven listener, no polling **[I]** | Shell holds `READ_CLIPBOARD_IN_BACKGROUND` in AOSP main **[V]**; Samsung could strip it **[? T2]** | Likely; shell must read the clip's `content://` URI **[? T7]** |
| a2 | **`READ_LOGS` + overlay focus trick** (ClipCascade, KDE Connect) | Mostly; ClipCascade asks "monitor logs?" each time its service starts **[V]** | Service restarts, prompt again **[V ClipCascade]** | Grants persist (pm grant); prompt again after boot **[V/I]** | Once per install; uninstall removes grants **[V]** | Low-medium (reads logcat stream) **[I]** | Android 13 added a log-access consent dialog **[I, not found on the A13 pages this run]**; Android 15 tightens `SYSTEM_ALERT_WINDOW` exemptions for apps targeting 15 (must have a visible overlay before starting an FGS) **[V](https://developer.android.com/about/versions/15/behavior-changes-15)**; target SDK < 35 avoids that for a sideloaded app **[I]** | ClipCascade lists images/files from Android as supported **[V]**, but via share per its README summary **[unverified]** |
| a3 | `appops set <pkg> READ_CLIPBOARD allow` | **No (inferred)**: the background check is separate from the appop; the appop only *blocks* when set to ignore **[I]** | — | — | — | — | Commonly cited command **[V that it exists]**, never documented as a bypass | — |
| a4 | `pm grant <pkg> android.permission.READ_CLIPBOARD_IN_BACKGROUND` | **Expected to fail** (system-only permission, CTS tests it **[V](https://android.googlesource.com/platform/cts/+/680b05b92af%5E%21/)**); protection level not confirmed this run **[? T1]** | — | — | — | — | — | — |
| b | **Shizuku** (runs a server as the ADB shell user; your app binds a UserService into it) | Yes, same privilege as a1 **[I from V facts]** | Yes **[I]** | **No** on stock: "steps need to be performed again after each reboot" **[V](https://shizuku.rikka.app/guide/setup/)**. Fork `thedjchi/Shizuku` claims start on boot with `WRITE_SECURE_SETTINGS` granted via adb, Android 13+ "guaranteed" **[V claim](https://newreleases.io/project/github/thedjchi/Shizuku/release/v13.6.0.r1117-thedjchi), untested** | Pair once; after reboot one tap in Shizuku (Wi-Fi needed) or automatic with the fork | Low **[I]** | Wireless start needs Android 11+ **[V]** and a Wi-Fi connection **[I]**: on your own hotspot with no Wi-Fi, a reboot means USB cable to re-arm | Same as a1 |
| c | **Custom IME** (your sync app is the keyboard) | Yes: default IME is exempt **[V]** | Yes while it is the selected keyboard **[I]** | Yes **[I]** | Never | Low | You must type with that keyboard (lose Samsung Keyboard features); only a full keyboard fork (e.g. an open-source keyboard + sync) is usable day to day | Yes, IME can read any clip **[I]** |
| d1 | Accessibility service watching for "Copy" taps | Partly: it can *detect* a copy but still cannot *read* it **[I]** | Usually; One UI may kill it **[I]** | Yes | Sideloaded apps hit Android 13+ "restricted settings" for accessibility **[I]** | Medium | Fragile across apps and One UI updates | No |
| d2 | Transparent-activity focus trick (pop an invisible activity to become "the app with focus", read, close) | Works only if the app may start activities from background, which needs `SYSTEM_ALERT_WINDOW` **[V](https://developer.android.com/guide/components/activities/background-starts)**; this is the core of a2 | — | — | — | Flicker / keyboard focus loss risk **[I]** | Android 15 narrows SAW exemptions (above) | — |
| e | Phone Link / Link to Windows | Yes on Samsung **[V]** | — | — | — | — | Needs "special OEM integration" **[V](https://www.windowscentral.com/your-phone-will-support-cross-device-copy-and-paste-select-phones)**: preinstalled partner app. **Not reproducible** by a sideloaded app. Even it is reported flaky phone→PC **[V user report](https://r2.community.samsung.com/t5/Galaxy-S/Clipboard-Sync-Not-Working-from-Phone-to-PC-via-Link-to-Windows/td-p/20235601)** | Yes |
| f1 | **ClipCascade** (open source) | Via a2 (READ_LOGS + overlay) or Shizuku for granting **[V](https://raw.githubusercontent.com/Sathvik-Rao/ClipCascade/main/README.md)** | prompt per service start | grants persist | per install | — | Needs its own server (Java/Docker) or P2P with a STUN server; LAN-only/offline not documented **[V]** | Yes (table) |
| f2 | **KDE Connect / GSConnect** | Default: **no**, "Send Clipboard" button in the notification, or a Quick Settings tile on Android 14+ **[V](https://userbase.kde.org/KDEConnect)**; optional READ_LOGS workaround (a2) **[V]** | — | — | — | — | Root-only Magisk module removes the limit **[V]** | Text only for clipboard **[I]** |
| f3 | Join (joaoapps) | READ_LOGS workaround, "not guaranteed to work on 100%" **[V](https://joaoapps.com/AutoApps/Help/Info/com.joaomgcd.join/android_10_read_logs.html)** | — | — | — | — | Cloud-based | — |
| f4 | **scrcpy** | Yes: "the device clipboard to the computer clipboard whenever it changes" **[V](https://dyn.manpages.debian.org/bullseye/scrcpy/scrcpy.1.en.html)** | Only while scrcpy runs from the computer | No | per session | — | Proves a1 works; not a background product by itself. A GrapheneOS user saw a "Shell pasted from your clipboard" toast **[V user report](https://discuss.grapheneos.org/d/14510-scrcpy-and-copy-paste)** | — |

Samsung-specific risks:

* **Auto Blocker** (One UI 6+) blocks USB commands and sideloading; reported to grey out
  USB debugging; may ship enabled on One UI 6.1.1+ devices **[V Samsung support/news;
  wireless debugging effect unknown]** ([Samsung](https://www.samsung.com/ph/support/mobile-devices/protect-your-galaxy-device-with-the-new-auto-blocker-feature/)).
  Harsh already pushes APKs over wireless ADB, so it is presumably off **[I]**.
* One UI battery management kills background apps aggressively; the sync app and
  Shizuku must be on "Never sleeping apps" **[I]**.
* Whether One UI keeps `READ_CLIPBOARD_IN_BACKGROUND` on the shell package is the single
  most important unknown **[? T2]**: scrcpy on the A55 settles it in two minutes.

## Recommendation

**Primary: own Android app + Shizuku UserService clipboard listener (option b, built on
the a1 privilege).**

* Main app (Kotlin, foreground service): talks the meshcore protocol to the hub, does
  E2E (Fernet), and **writes** incoming clips to the phone clipboard. This part needs no
  special privilege.
* Shizuku UserService (runs as shell): registers a primary-clip-changed listener,
  reads the new clip (text, and image bytes via its URI), hands it to the main app over
  the Shizuku binder. Event-driven, no polling, no overlay, no taps.
* After a reboot: one tap in Shizuku when on Wi-Fi (stock), or zero taps with the
  start-on-boot fork plus a one-time `WRITE_SECURE_SETTINGS` grant (try it; fall back to
  stock if it misbehaves). The app shows a persistent notification "phone→laptop paused:
  start Shizuku" when the helper is gone, so failure is never silent.
* Why over a2: no per-start consent prompt, no invisible-window race, no flicker,
  no dependence on log text formats, and Android 15's SAW tightening does not apply.
  Why over raw ADB (a1): Shizuku already solves pairing, the binder hand-off and
  restart; we write no ADB client.

**Fallback: READ_LOGS + overlay focus trick (a2)**, exactly as ClipCascade/KDE Connect
ship it, if T2 shows One UI blocks the shell path. Keep target SDK at 34 to avoid the
Android 15 overlay-before-FGS rule **[I]**.

**Always-available manual path:** a Quick Settings tile and share-sheet target "Send
to laptop" (the KDE Connect approach), for mom's phone or when the helper is down.

## Real-device test plan (Harsh runs this; laptop on the same Wi-Fi as the phone)

Use non-sensitive text only. `PHONE` = `ip:port` shown under Developer options →
Wireless debugging (after `adb pair` once). Record results in
`docs/experiments/STATUS.md`.

**T0: baseline facts**
```bash
adb connect PHONE
```
```bash
adb shell getprop ro.build.version.release; adb shell getprop ro.build.version.sdk; adb shell getprop ro.build.version.oneui
```
Expected: Android version, SDK number, One UI code (e.g. 80000). PASS = values recorded.

**T1: is the background-read permission grantable to a normal app?** (uses any installed
sideloaded package of yours, e.g. the uscreen pro package name)
```bash
adb shell pm grant YOUR.PACKAGE android.permission.READ_CLIPBOARD_IN_BACKGROUND
```
Expected: an error such as "not a changeable permission type" or "has not requested
permission". PASS (as expected) = error. If it succeeds, tell me: that would be a much
simpler route.

**T2: does One UI let the shell user read the clipboard in the background? (the key test)**
```bash
sudo apt install scrcpy
```
```bash
scrcpy --no-audio
```
Then on the phone, in any app (e.g. Samsung Notes), copy the word `probe-123`. On the
laptop, paste into a text editor. PASS = `probe-123` pastes on the laptop without you
touching the scrcpy window. Also note whether a toast "Shell pasted from your clipboard"
appeared on the phone. FAIL = nothing arrives: tell me, the primary plan changes to the
fallback.

**T3: does the clipboard-access toast toggle exist?** Phone: Settings → Security and
privacy → More privacy settings → look for "Clipboard access alerts" (or Settings search
"clipboard"). PASS = toggle exists (switch it off if T2 showed toasts) and re-run T2: no
toast.

**T4: Shizuku survives app kill but not reboot**
Install Shizuku (GitHub release or Play), Settings → Developer options → Wireless
debugging on, Shizuku → "Start via Wireless debugging" → pair. Then:
```bash
adb shell pidof shizuku_server
```
Expected: a PID. Swipe Shizuku away from recents, run the same command: PASS = still a
PID. Reboot the phone, run it again: expected empty (stock Shizuku). Note how many taps a
restart takes.

**T5: (optional) start-on-boot fork**
Install the `thedjchi/Shizuku` fork per its README (uninstall stock first, re-pair), grant
```bash
adb shell pm grant moe.shizuku.privileged.api android.permission.WRITE_SECURE_SETTINGS
```
Reboot while on home Wi-Fi, wait 2 minutes, then `adb shell pidof shizuku_server`. PASS
= PID without touching the phone.

**T6: Auto Blocker state** Settings → Security and privacy → Auto Blocker. Record on/off.
If on, note whether wireless ADB still works.

**T7: images through the shell path** With scrcpy running (T2), long-press an image in
Chrome → Copy image. PASS = scrcpy log shows no error and the laptop clipboard holds
an image (`xclip -selection clipboard -t TARGETS -o` lists `image/png`). scrcpy may
only sync text; a FAIL here is informative, not blocking.

**T8: fallback sanity (only if T2 fails)** Install KDE Connect, run the three commands
from [the KDE userbase](https://userbase.kde.org/KDEConnect) (`pm grant ... READ_LOGS`,
`appops set ... SYSTEM_ALERT_WINDOW allow`, `am force-stop ...`), pair with GSConnect,
copy text on the phone. PASS = arrives on the laptop with no tap; note any prompt.

## Sources

* [Android 10 privacy changes: clipboard](https://developer.android.com/about/versions/10/privacy/changes#clipboard-data)
* [Android 12 behavior changes: clipboard access notifications](https://developer.android.com/about/versions/12/behavior-changes-all)
* [Android 15 behavior changes (SAW + foreground service)](https://developer.android.com/about/versions/15/behavior-changes-15)
* [Background activity starts](https://developer.android.com/guide/components/activities/background-starts)
* [AOSP Shell AndroidManifest.xml (READ_CLIPBOARD_IN_BACKGROUND)](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/packages/Shell/AndroidManifest.xml)
* [AOSP CTS commit for READ_CLIPBOARD_IN_BACKGROUND](https://android.googlesource.com/platform/cts/+/680b05b92af%5E%21/)
* [Shizuku user manual](https://shizuku.rikka.app/guide/setup/), [Shizuku repo](https://github.com/RikkaApps/Shizuku), [thedjchi fork release notes](https://newreleases.io/project/github/thedjchi/Shizuku/release/v13.6.0.r1117-thedjchi)
* [ClipCascade README](https://raw.githubusercontent.com/Sathvik-Rao/ClipCascade/main/README.md)
* [KDE Connect userbase](https://userbase.kde.org/KDEConnect), [KDE bug 428167](https://bugs.kde.org/show_bug.cgi?id=428167)
* [Join: Android 10 READ_LOGS](https://joaoapps.com/AutoApps/Help/Info/com.joaomgcd.join/android_10_read_logs.html)
* [scrcpy man page (clipboard autosync)](https://dyn.manpages.debian.org/bullseye/scrcpy/scrcpy.1.en.html), [GrapheneOS forum: "Shell pasted"](https://discuss.grapheneos.org/d/14510-scrcpy-and-copy-paste)
* [Windows Central: Your Phone clipboard needs OEM integration](https://www.windowscentral.com/your-phone-will-support-cross-device-copy-and-paste-select-phones), [Samsung community: phone→PC failing](https://r2.community.samsung.com/t5/Galaxy-S/Clipboard-Sync-Not-Working-from-Phone-to-PC-via-Link-to-Windows/td-p/20235601)
* [Samsung Auto Blocker](https://www.samsung.com/ph/support/mobile-devices/protect-your-galaxy-device-with-the-new-auto-blocker-feature/), [Samsung newsroom op-ed (default state)](https://news.samsung.com/us/setting-boundaries-without-building-walls-choice-means-stronger-security-dr-seungwon-shin-samsung/)

Not verified this run: the protection level of `READ_CLIPBOARD_IN_BACKGROUND` (core
manifest too large to read fully), whether Android 13 shows a log-access dialog (not on
the Android 13 behaviour pages), whether shell holds `SUPPRESS_CLIPBOARD_ACCESS_NOTIFICATION`
(not in the Shell manifest: so expect the toast unless the user toggle is off), and
whether One UI changes any of this.
