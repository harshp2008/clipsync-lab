# 03. How it works (flows, step by step)

Plain-words flows first, details after. Everything here describes the **current code and
agreed design**; status labels say which is which. Coordination (hub choice, ranks) has its
own file: `04`.

## 1. Copy on one device, paste on another (the normal path)

1. **Notice the copy.** Laptop: the daemon polls the clipboard (default every poll interval)
   using the backend (xclip under XWayland on GNOME, or wl-paste). File copies from a file
   manager are ignored (`06` section 3). Android: the Shizuku helper
   gets an `OnPrimaryClipChanged` event (event driven, no polling).
2. **No secret filtering.** clipsync does **not** protect passwords or secrets, on the laptop
   or the phone: whatever is copied is synced, encrypted end to end. Content equal to what this device itself just wrote is skipped (echo break, section 3).
3. **Package.** Build a frame: content hash, id, origin device, `seq` that only rises,
   payload (text or image). Images over 6,000,000 bytes are first shrunk.
4. **Encrypt.** meshcore encrypts with the group's Fernet key.
5. **Publish into the state channel.** The device's own register is updated first (version
   `(wall_ms, counter, author)`), then the frame goes to the hub if connected.
6. **Hub forwards.** The hub checks the author and the clock bound, keeps the newest
   ciphertext per group, and forwards only winners to the other members of the same group.
   Never back to the sender.
7. **Receivers apply.** Each member decrypts, drops frames from its own origin, repeated ids,
   stale versions or content already on its clipboard, otherwise writes the clipboard (xclip /
   wl-copy on the laptop; on Android text is written plainly, images as a `content://` URI served by the app's `ImageProvider`).
8. The write sets the device's remembered hash so the next read does not send it back.

## 2. What is on the wire during sync

`hello` (after every connect) then `state_sync`; the hub replies with its stored value;
then one binary state frame per copy. See `02` section 5 for the byte layout.

## 3. Why it does not loop forever (echo prevention)

Problem: after device B writes what A sent, B's own clipboard watcher sees "a new copy" and
would send it back. An ACK does not help because the question is local ("did I write this or
did the user?"). The mechanisms, all active at once:

| Mechanism | Where |
|---|---|
| `_last_local_hash`: after applying a remote clip, remember its content hash; the next local read equal to it is not sent | Laptop engine and Android `SyncState` (remembers the hash of the **read-back** form, because Android writes every text type as plain text) |
| Drop frames whose `origin` is this device | Both |
| Per-origin `seq` must rise; stale dropped | Both |
| `msg_id` dedup (LRU of 512) | Both |
| Hub never echoes a frame to its sender | Hub |
| Applying a received state never mints a version and never re-publishes | meshcore |
| Android label idea (`clipsync:<device>:<id>` on `ClipData`) | **Designed, superseded** by the hash approach on the shipped app |

Known hole: if something re-encodes the bytes between write and read-back (an image
re-encode, a clipboard manager that normalises), the hash differs and the clip goes round
**once**; the other side then sees its own content and stops. The phone's own case of it, a
received GIF or WebP converted to PNG on read-back, is fixed (B20, 2026-12-05): it compares the
bytes with the received clip before converting.

## 4. The re-copy rules (Harsh's rulings, DECIDED 2026-12-05; TESTED 2026-12-05; VERIFIED 2026-12-05 laptop to phone)

Context: Win11Clip lets you pick an old history item. Picking it puts that item on the
clipboard, which looks exactly like a fresh copy to clipsync, so it would be sent to the
other devices (unwanted), while a deliberate re-copy of an old item must still sync.

1. **Copying always syncs**, no matter what (even the same old image copied again).
2. **The only exception:** the new item equals the CURRENT top clipboard item (the group's
   current value: the last one this device sent or received), so there is nothing to sync.
3. **Pasting never syncs.**

Rules 1 and 3 together need a cooperating manager. Built on `feat/recopy-dedupe`
(laptop daemon only; Android is unchanged):

* `repeat_suppression = "exact"` (default): rule 2, plus an armed `clipsync ignore-next`
  that ignores exactly one clipboard change within `ignore_next_window` (default 3 s).
  A copy made before `ignore-next` but not yet polled is sent first. A remote item that
  arrives in between does not use the arm up.
* `"memory"` (opt-in): also skips anything among the last `memory_size = 1000` items seen
  (SHA-256 content hashes, in memory only). Breaks rule 1 for repeats.
* `"off"`: neither suppression; `ignore-next` is accepted and does nothing. Echo
  prevention (section 3) is the same in all three modes.
* `clipsync send` sends the current clipboard now and bypasses all suppression. Exit codes:
  0 ok, 2 daemon not running, 3 clipboard empty (send only), 4 other.
* Both commands talk to the daemon over a unix socket (mode 0600),
  `$XDG_RUNTIME_DIR/clipsync/control.sock`. The socket answers in 5 to 10 ms (measured).
* **Win11Clip must call `ignore-next` BEFORE it sets the clipboard for a paste** (contract:
  `06` section 5). Other managers (Gboard history etc.) cannot cooperate: rule 1 wins and
  their pastes may sync.

**What polling cannot see (B23, open).** The laptop notices a copy only when the clipboard
content changes. So: (a) if a paste puts the item that is already on the clipboard, nothing
changes, the arm stays, and a real copy within the next 3 s is not sent; (b) after an
ignored paste, copying that same item again changes nothing and is not sent. `clipsync
send` covers (b). After a daemon restart the clipboard is sent once, even if it was an
ignored paste.

**What the phone ignores.** While the helper is watching, the phone drops a received value
equal to the one its clipboard holds, so a `send` of the current item usually changes nothing
there. While nothing is watching, or after a change that is not sent, it writes it (B25, fixed
2026-12-05). Changes the helper cannot read (Android clearing the clip) are still not noticed.

## 5. A device goes offline and comes back (rejoin)

* **While offline** the device keeps working locally. Its own copies update only its local
  register ("the register is the outbox"); nothing is queued as a list.
* **On reconnect:** hello, state_sync, the hub's stored value arrives, and the device pushes its
  own latest value. The newer version wins on both sides.
* **What is lost:** every intermediate copy. Example: phone offline for an hour, laptop copies
  A B C D E; the phone gets only E. History is not replayed (by design and by test S3).
* **Android specifics:** the offline queue is ONE slot in memory (own newest copy, dropped if
  something newer arrived meanwhile, lost if the app is killed). Back-off 1, 2, 5, 10, 30 s,
  reset when Android reports a network; WebSocket ping every 30 s.
* **Open question (OPEN, see `10`):** a value hours old can replace what is on the phone when
  it connects (for example something copied while the helper was down). An age limit on the
  hub's stored value is on the to-do list; an optional "missed while offline" list of the last
  few text items is only an idea.
* **Never replicate histories.** Reasons: sensitive items would land on devices that should
  not see them, images are heavy on battery and data, clocks make merged ordering unreliable,
  re-copies could loop.

## 6. The hub dies (failover) and comes back (failback)

1. Each client sends a heartbeat every 10 s; **3 missed (about 30 s)** means the hub is gone.
   Since 2026-12-23 the connected hub is asked on the open connection, not with a new one (B58).
2. Each device **independently** probes the ordered list top-down (2 s timeout each). First
   responder is the hub; if none answers, this device becomes hub.
3. **30 s debounce:** a hub change only takes effect after the same candidate has been
   stable for 30 s, so a flapping device never causes migration.
4. A device that declined hub duty (`will_hub=false`) is skipped. If no reachable device
   is willing, the first reachable one is **forced** to be hub and the user is notified.
5. When the preferred hub (the box, `relay`) is reachable again, the same debounce hands the
   role back to it automatically (about 10 to 40 s). **Exception (2026-12-24, decision 28):** a
   device that is its own hub with no other device attached checks every 2 s and goes back at
   once, without the debounce; nobody is attached, so nobody can be disturbed by a flap.
   Example: the laptop was offline for 75 s and made itself the hub; the box answers again and
   the laptop is back on it within a few seconds instead of 37 to 38 s.
6. Frames in flight when the hub dies are lost, but the register push on reconnect repairs it,
   so the latest value always converges. (The earlier idea that "ACK is required for safe failover" was replaced by this register mechanism.)
7. Measured: loopback failover 1.76 s with `FAILOVER-RETRY 0`; never run across real machines.
   Measured 2026-12-05 with the real phone and two hubs on one laptop: the laptop took over 58 s
   after the hub was killed, the phone moved to it in 2 s; handback took 38 s.
8. A device that is not the hub drops whoever is connected to its own server when it learns who
   the hub is. The Android app does not run the election: it moves only when its link drops,
   then tries its preferred address first (B30, fixed 2026-12-05). A phone that reaches a
   non-hub device while the preferred hub is merely unreachable *to the phone* stays there until
   that device changes its mind about the hub.

## 7. Images

* **Rule:** an image is never put raw on the Android clipboard; it is a `content://` URI of a
  file, because the Binder limit (~1 MB) applies to the clip itself.
* **Phone to laptop:** apps copy a `content://` URI of their own provider (Chrome, Gallery)
  or HTML (Samsung Notes). The helper opens the URI **with the shell's identity**
  (`IActivityManager.getContentProviderExternal` plus `openFile` with an `AttributionSource`
  for uid 2000, hidden APIs by reflection); the normal route throws `SecurityException`. Items
  tried: content URIs, then `<img src="content://...">` in HTML, then text. Result goes through
  a pipe (Binder cannot hold 1 MB) to the app. PNG/JPEG within 6,000,000 bytes sent as is; anything
  else (WebP, GIF, HEIC, BMP) or too big is converted/shrunk (PNG first, then JPEG at quality
  90/80/70, then 3/4 size until it fits or a side is under 64 px; alpha goes on white; animated GIF keeps its first frame).
* **Laptop to phone:** the app stores the image in cache and puts a `content://` URI served by
  `ImageProvider` on the clipboard (one file kept; the provider also answers the name/size
  query some paste targets make). Images over 6,000,000 bytes are shrunk on read by
  `clipsync/imagefit.py` with the same order as the phone.
* **Laptop clipboard write:** up to 1,000,000 bytes with xclip; above that with `wl-copy`
  (xclip 0.13 cannot serve about 1 MiB or more, readers hang: B19).
* **Limit:** an image referenced only inside an HTML clip whose provider is not exported
  cannot be read (B21, logged, not sent).

## 8. Reconnect timings cheat sheet

| Thing | Value |
|---|---|
| Heartbeat | 10 s |
| Missed pongs before "hub dead" | 3 (about 30 s) |
| Probe timeout per candidate | 2 s |
| Debounce before a hub change | 30 s (none when leaving one's own hub with nobody attached, 2026-12-24) |
| Check interval while alone on one's own hub | 2 s (`ALONE_CHECK_S`, 2026-12-24) |
| Android back-off | 1, 2, 5, 10, 30 s |
| Link back-off (laptop) | base 0.2 s, max 30 s, jitter 0.5 |
| Android WebSocket ping | 30 s |
| Per-address connect timeout | 2 s |
| Beacon interval / expiry | 5 s / 15 s (3 missed) |
| Beacon replay window | 30 s |
| Clock-ahead rejection bound | 300 s |

## 9. Who does what, in one example

You copy a screenshot on the phone in Samsung Gallery.
1. The helper (shell uid) is told the clipboard changed, reads the `content://` URI under the
   shell identity, pipes the bytes to the app.
2. The app converts/shrinks it if needed, encrypts it, publishes the state frame to the hub.
3. The hub (box, or the laptop if the box is off) forwards it to the laptop and any other
   members of the group.
4. The laptop writes the PNG to the clipboard with xclip (or wl-copy if large) and remembers
   its hash. Win11Clip, watching the clipboard, shows it in history.
5. You paste it anywhere on the laptop.
