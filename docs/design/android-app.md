# Android app design (spike, 2026-12-04)

Wire details: [android-wire-format.md](android-wire-format.md). Device checks:
[../research/android-device-tests.md](../research/android-device-tests.md).

Decisions already made: own app; one tap in Shizuku after a reboot is fine; mom's phone
gets Quick Settings tiles instead of the hands-free setup. Text and images only; files
and contacts later on the same blob path.

Evidence from the real phone (A55, Android 16, One UI 8.0.5): scrcpy 5.0.1 read the
clipboard in the background with no taps, so a shell-UID process can do it. On
2026-12-05 this app's helper ran on the phone: text both ways passed, phone → laptop
with another app in front. Images failed phone → laptop; the fix (below) **passed on the phone** later the same
day with debug-tool clips (`docs/experiments/2026-12-05-phone-verify-and-b17.md`). One
limit remains: an image referenced only inside a clip's HTML cannot be read (B21).

## 1. Two processes

```
 app process (normal uid)                      helper process (shell uid 2000, via Shizuku)
 ┌──────────────────────────────┐   binder     ┌───────────────────────────────┐
 │ SyncService (foreground)     │ <─ onClip ── │ ClipHelperService             │
 │  HubClient + SyncState       │   (pipe fd)  │  OnPrimaryClipChanged         │
 │  keys, token, network        │              │  reads text / image URI       │
 │  writes the clipboard        │              │  no network, no keys          │
 │ MainActivity, 2 tiles, boot  │              └───────────────────────────────┘
 └──────────────┬───────────────┘
                │ websocket, meshcore protocol, Fernet end to end
                ▼
        hub (TV box, else laptop) TCP 48765
```

The helper only reads and forwards. Everything that decides or holds a secret is in
the app. Reading uses a `ClipboardManager` built on a context that names
`com.android.shell`, because Android checks the package against the calling uid (the
approach scrcpy takes).

Clips cross the binder through a pipe: a binder transaction cannot hold 1 MB of text
or an image. What crosses is a generic blob: MIME type, optional name, bytes.

**Reading a copied image.** Apps copy an image as a `content://` URI of their own
provider (Chrome, Gallery) or inside HTML (Samsung Notes); the clipboard grants read
access on the URI to the package that reads the clip, which for the helper is
`com.android.shell`. Opening a URI through the helper's `ContentResolver` threw
`SecurityException` on the phone; most likely because in the Shizuku user-service
process that resolver is attributed to `app.clipsync.android` while the uid is 2000
(the exact message is logged by the new build, not yet seen). So the helper opens
URIs with the shell's own identity, like `adb shell content read`:
`IActivityManager.getContentProviderExternal`, then `IContentProvider.openFile` with
an `AttributionSource` for uid 2000 / `com.android.shell` (hidden APIs, reflection,
`helper/ShellContent.kt`). The old route is still tried after a failure, only to log
its error.

## 2. Flows

* **Phone → laptop:** copy → helper listener → pick an item
  (content URIs, then `<img src="content://…">` in HTML, then text) → pipe →
  images made sendable (below) → `SyncState.onLocalCopy` → encrypt → state frame → hub.
  Every outcome logs a content-free line (types, sizes, provider authority); nothing
  is dropped silently.
* **Laptop → phone:** hub → `SyncState.onFrame` → `setPrimaryClip`. Writing needs no
  privilege. An image is stored in app cache and put on the clipboard as a
  `content://` URI served by `ImageProvider` (one file kept), with the image's MIME type
  in the clip description; the provider also answers the name/size query some paste
  targets make. Verified on the phone 2026-12-05: a laptop PNG arrived and One UI's
  clipboard listed it as `image/png`.

clipsync does not protect passwords or secrets: clips flagged `EXTRA_IS_SENSITIVE` are
sent like any other, end to end encrypted. Clip content is never logged.

## 3. Loop prevention

Writing a received clip fires the helper's listener. `SyncState` remembers the content
hash of the last value in either direction and does not resend it. The phone writes
every text type as plain text, so the remembered hash is that of the **read-back**
form. This also swallows the duplicate callbacks Android sometimes gives for one copy.
Incoming: own `origin`, repeated `id`, non-rising `seq` and older versions are dropped.

Known risk: if an app or One UI alters bytes on write (re-encodes an image), the hash
differs and the clip goes round once; the other side then sees its own content and
stops. To be measured on the device.

## 4. Images and size limits

Text 1,000,000 bytes. Images 6,000,000 bytes raw (the mesh limit, lower than the
protocol's 8 MiB).

Phone → laptop, `clip/ImageCodec.kt` with the policy in `clip/ImageFit.kt`:

* PNG or JPEG within the limit: sent as is (same bytes, so the echo check still works).
* Anything else (WebP, GIF, HEIC/HEIF, AVIF, BMP) or too big: decoded and re-encoded.
  Not a photo: PNG first. Then JPEG at quality 90, 80, 70; then JPEG 80 at 3/4 size,
  repeated until it fits or a side would drop below 64 px. Alpha goes on white for
  JPEG. An animated GIF keeps its first frame.
* The helper reads at most 48 MiB from another app; the app decodes at most 24 MP
  (bigger sources are subsampled).

The laptop writes what it gets with xclip up to 1,000,000 bytes and with `wl-copy`
above that: xclip 0.13 cannot serve about 1 MiB or more, readers hang (bug B19, found
and fixed 2026-12-05). Checked on the laptop (GNOME 46 Wayland): images from 17 KB to
6 MB round-trip byte for byte, and Wayland apps see them (wl-paste).

Laptop → phone: an image over 6,000,000 bytes is shrunk on read (`clipsync/imagefit.py`,
the same attempt order as `ImageFit.kt`; Pillow). The limit equals the phone's on
purpose, so the phone never re-encodes what it received and sends it back. The laptop's
own clipboard keeps the original. A "too large" notification is still a to-do.

Not handled: a GIF or WebP copied on the laptop is re-encoded by the phone when it
reads its own clipboard back, and comes back to the laptop as PNG (seen in the code,
not on a device; bug B20).

## 5. Reconnect and offline

* Back-off 1, 2, 5, 10, 30 s; reset when Android reports a network.
* WebSocket ping every 30 s to notice a dead link.
* **The offline queue is one slot.** The clipboard is a last-writer-wins register, so
  only the newest copy matters. It is kept in memory, never on disk, and is resent on
  reconnect; if something newer arrived meanwhile, it is dropped.
* On connect the hub sends its stored value and the phone applies it, like the laptop
  daemon does. **Open question:** a value hours old can then replace what is on the
  phone (for example, something copied while the helper was down). An age limit is a
  likely follow-up.
* A killed app loses the queued copy.

## 6. Which hub

Rule (must equal the Python election, or devices split): use the preferred relay (box)
when it answers; otherwise the first reachable willing device in `(perm, temp_rank, id)`
order. The phone is `will_hub = false` and never listens.

**v0 is a stub:** a hand-written list of addresses, tried in order after failures. It
does not probe the preferred hub while connected, so **it does not fail back** to the
box until its link drops. Needed in v1: periodic probe of the first address, debounce,
and UDP discovery for the hotspot case.

Current hub behaviour the phone must live with:

* Discovery port (UDP 48766) taken: the hub logs a warning and runs **without
  discovery**. So the phone must keep static addresses as a fallback.
* Hub port (TCP 48765) taken: the hub exits with **code 3** and systemd does not
  restart it. The phone only sees "connection refused": it must try the next candidate
  and say "hub unreachable" in the notification; the fix is on the hub.
* A hub that stops gracefully could accept a reconnect while closing (B14). Fixed on
  `feat/images-and-b14`: the hub stops listening before it closes its clients.

## 7. Battery

Event driven: no clipboard polling. Costs are the foreground service, the socket and a
ping each 30 s. One UI will likely need the app and Shizuku under "Never sleeping
apps". Foreground service type `connectedDevice` (no time limit like `dataSync`).
Not measured. If drain is high, lengthen the ping first.

## 8. Reboot

`BootReceiver` restarts the service if background sync was on. Laptop → phone works at
once. Shizuku is not running after a reboot, so the notification reads
"Phone→laptop paused: start Shizuku". One tap on Start in Shizuku (needs Wi-Fi and
wireless debugging on; pairing is remembered, to be confirmed). The app notices the
Shizuku binder and rebinds the helper by itself.

## 9. Mom mode (tiles, no Shizuku, no service)

"Save only" in setup, then add two tiles:

* **Send clip:** copy → tap → an invisible activity gets focus (the only way a normal
  app may read), connects, waits up to 1.5 s for the hub's value so the new version is
  newer, sends, disconnects. Toast "Sent" / "Hub unreachable".
* **Get clip:** tap → connect, take the stored value, put it on the clipboard → paste.

No battery cost between taps. Limits: nothing arrives unless she taps; after a hub
restart the box has nothing to give until a device reconnects; "Get clip" shows
"Nothing received" if the stored value is the one this phone sent.

## 10. Secrets and setup

Token and E2E key are wrapped with an Android Keystore key; backups are off; the setup
screen blocks screenshots. v0 entry is by hand (scrcpy lets you paste from the laptop).
Later: QR code. The token still crosses `ws://` in clear (bug B4); content does not.

## 11. Built vs designed

| Piece | State |
|---|---|
| Fernet, frames, hello, versions, loop prevention | Built, unit tested against Python vectors |
| Hub client, tile send/fetch logic | Built, tested against the Python hub and daemon on loopback |
| Shizuku helper, foreground service, notification | Ran on the phone 2026-12-05: text both ways |
| Image provider, laptop → phone image | Ran on the phone 2026-12-05 (old build): image arrived on the phone clipboard |
| Image read in the helper (shell identity), conversion, debug clip activity | Ran on the phone 2026-12-05 with debug-tool clips; not yet with real apps |
| Debug configure activity (`scripts/phone_configure.py`) | Ran on the phone 2026-12-05 |
| Tiles, invisible activity, boot receiver, Keystore, setup screen | Setup screen used on the phone; tiles and boot **never run** |
| Election / failback, discovery | Designed only |
| QR setup, "too large" notice, age limit on the stored value, "Never sleeping" prompt | Designed only |
| Files, contacts | Later: the blob path carries MIME and name; wire kind reserved, see the wire doc |
