# 01. Vision and requirements

## 1. Why this project exists

Harsh switched from Windows to Ubuntu. On Windows, Phone Link gave him seamless clipboard
sharing: copy a screenshot on the tablet, paste it on the laptop, and the other way round, for
about two years. On Ubuntu nothing does this reliably. Every project Harsh builds is a
personal pain point of living on Ubuntu; clipsync is one of them. It is "a pain-point
solution, not a product". It is open source on GitHub, Play Store is explicitly NOT a goal,
sideloaded APK is fine, scary-permission setup is fine if it is automated.

Existing tools were evaluated and rejected as the final answer (full reasoning in
`12-sources-and-provenance.md`): KDE Connect (text only), ClipCascade (mature, images and
files, but broadcasts to everyone, no per-device routing, Android background reads rely on
workarounds that conflict with start-on-boot), ClipShare, UniClipboard, LocalShare,
Sefirah. Harsh's rule: "use ClipCascade unless our custom code solves these pain points".
The pain points that justify custom code are in section 3.

## 2. The goal in one sentence

Copy on any of my devices and it is on my other devices, both ways, without me doing anything,
reliably, even after reboots, even with no internet, and without anyone else being able to
read it.

## 3. Requirements (from Harsh, in his priority order)

### 3.1 Must have

1. **Seamless two-way sync.** Copy on one device, it appears on the others. No notification,
   share sheet or button needed. Phone to laptop AND laptop to phone.
2. **Reliability** and **multi-device support** are the two things he cares most about
   ("I want 2 things... reliability... and multi device support").
3. **Text and images now.** Files and contacts later (Quick-Share style, see 3.3).
4. **Hub = always-on TV box.** If the hub is off, another device takes over automatically;
   when the box comes back, the hub moves back to it.
5. **Works with no internet** (hotspot, airport, plane Wi-Fi).
6. **Several groups on one hub.** Mom has her own group (her laptop and phone) on the same
   hub; each person configures only their own devices; nothing crosses groups.
7. **End-to-end encryption.** The hub only forwards ciphertext.
8. **Automated Android setup** that survives restarts as far as the platform allows
   (Shizuku helper plus a watchdog and a manual fallback).
9. **No clutter in the user interface** of Win11Clip and clipboard managers.
10. **Installer that installs every dependency** (design goal; not built yet).

### 3.2 The four pain points that justify custom code (Harsh, 2026-10)

1. Automated setup of Android permissions that keeps working after restarts.
2. **Per-device routing:** every device lets you choose which device(s) you send to and which
   you receive from (also with a "near" proximity mode).
3. Reachability from anywhere over HTTPS-like links (answer: Tailscale; Funnel only if
   truly needed; it is configuration, not protocol).
4. **Native integration with Win11Clip** (his own clipboard manager): show which device each
   item came from.

### 3.3 Later / ideas (DECIDED to do eventually, not specified)

* **Files and contacts**: separate explicit action, NOT through the clipboard channel.
  Triggered by a deliberate variant of copy (for example Ctrl+Alt+copy or Ctrl+Shift+copy), with
  a progress indicator, and an accept prompt ("Quick Share" style, "other devices are also
  copying something"). Clipboard managers (Win11Clip and all others) hold only text and images; when
  a file is copied in a file manager, nothing appears in the clipboard manager and clipsync
  ignores the file-copy formats. Contacts travel as vCard files. Details in `10`.
* **Per-device send/receive rules** (designed, see `04`).
* **Proximity modes**: Always / Same network / Proximity (Bluetooth RSSI) / Never.
* **Device graph UI** (hub/boss bubbles, per-device options) and a panel.
* **Self-contained single-APK helper** (auto-start after reboot, no separate Shizuku).
* **Cross-OS**, all experimental: macOS is easy; iPhone is only possible tap-based
  (iOS blocks background clipboard reads); Windows maybe later.
* **"Missed while offline" catch-up** of the last few text items (OPEN, see `10`).

### 3.4 Non-goals

* **Protecting passwords or secrets.** clipsync syncs whatever is copied, on the laptop and
  the phone, encrypted end to end between your own devices (the hub cannot read clips). It
  does not skip marked clips, guess from content or look at the source app: marks are set by
  only some apps, so a skip would promise what it cannot keep (Harsh, 2026-12-05).
* No Play Store release, no accounts, no central server run by the project.
* No history sync between devices. Each clipboard manager keeps its own history.
* No consensus protocol (Raft/Paxos). A deterministic ordering plus the LWW register is enough.
* Not for concurrent text editing or counters (LWW).
* Built for "a handful" of personal devices, not hundreds.
* Not a way around Android's rules; the best honest result is "automatic nearly always, with
  a manual fallback that always works".

## 4. Harsh's explicit rules and rulings (keep, they override agent opinion)

| Topic | Rule |
|---|---|
| Re-copy / paste | **Copying always syncs**, even the same old item copied again. The only exception is when the new clipboard item equals the CURRENT top clipboard item (nothing to sync). **Pasting never syncs.** |
| Win11Clip | First-class integration; it calls `clipsync ignore-next` before pasting from history. Other managers cannot cooperate; rule 1 (copy always syncs) wins by default. Fingerprint "memory" mode is opt-in only. No UI clutter |
| Clipboard managers | Hold only text and images. Files copied in a file manager: show nothing |
| Hub willingness | A phone must be able to refuse to be hub (battery). Declared by config flag `will_hub=false`, not by an offer/decline dialog |
| Ordering | Perm number, then temp rank, then device id. Temp rank is settable offline through the hub's local panel. Perm numbers come only from the naming service |
| Merge | Network with the most devices should win; clashing newcomers go to the back (see `04` for what survived analysis) |
| Offline | A device with no internet gets only temp IDs; sync never depends on the website |
| Tests/verification | Run by Claude Code via prompts, not by chat Claude |
| Trust | Distrust agents agreeing with whoever pushed last; turn scenarios into executable tests (DeepSeek flipped answers three times in one sitting) |

## 5. Who and what is involved

* **Harsh** (owner, decides). **Claude chat**: reviewer and prompt writer. **Claude Code (CC)**:
  does the work. **dsh/DeepSeek, agy**: earlier builders (Oct 2026).
* Devices: Samsung Galaxy A55 phone (Android 16, One UI 8.0.5); main laptop (Ubuntu,
  GNOME Wayland); old laptop; Samsung tablet; TV box rk3188-box (Debian trixie, armv7,
  Tailscale 100.102.147.28); mom's laptop and phone (later). Planned move to Malaysia: the box
  travels with him; during the flight no box means no sync, and that is accepted.

## 6. Success measures (from the original plan)

* **Background read success rate** on the phone over a day of normal use: target near 100%
  with Shizuku (above ~95% or the reliability requirement is not met).
* **Stale-state rate** after a reconnect: must be zero (a device never applies an older state
  over a newer one).
* Copy in 5 different phone apps appears on the laptop within about 2 s; battery drain over
  24 h at most about 2 %; box failover at most about 40 s; failback automatic.
