# Delivery acknowledgements, retries and read-before-overwrite

Written 2026-12-08, before the code. Branch `feat/ordering-and-acks`.

## 1. What exists today

| Area | Today | Where |
|---|---|---|
| Acknowledgements | **None.** `status_flow` `out.to` lists who the hub *queued* the frame for, and `in` is sent at that same moment | `meshcore/hub.py` `_emit_flow` |
| Resync on connect | After `state_sync` the hub sends its stored value of each key (LWW, memory only; a hub restart empties it) | `meshcore/hub.py` |
| Resend by the author | On every (re)connect a Python member resends its stored frames (the hub rejects other authors'); the app resends its one pending own frame until a newer value arrives | `Node._on_link_connected`, `SyncState.pendingFrame` |
| Retries while connected | None. The hub ignores a frame whose version it already holds, so resending changes nothing | `StateRegister.merge` |
| Duplicates | Version not newer: dropped. Then per-origin `seq`, message `id`, and "already on the clipboard" | `node.py`, `engine.py`, `SyncState.onFrame` |
| Dead (half-open) link | The app pings every 30 s. **The Python member never pings**, so it does not notice | `HubClient.kt`, `link.py` |
| Gap copies on Android | One read when the helper reattaches. An incoming clip during the gap is written at once and **overwrites** a copy made in the gap | `SyncService`, `CatchUpGate` |

So "a reconnecting device gets the latest clip it missed" already works and is not rebuilt. Missing: knowing that a
clip arrived, resending one that was lost while both ends stayed "connected", and noticing a dead link.

## 2. Delivery acks, protocol version 1

Supported version range: **1 to 2** (since 2026-12-31). Version 2 is the same protocol with generic names (`held`
for `clip_held`, `ack` for `clip_ack`, `item` for `clip` in flow events), for meshcore as a library (plan Part 1a). The
version is agreed per connection with `ack_sub` / `ack_ready`, so a version-1 device (the Android app) keeps the old
names, and a receiver accepts both. Direct sends (`direct-or-hub.md`) need a version-2 hub. The tables below use the
version-1 names. JSON text frames beside the other control frames.

**Clip ID** = the state version already in the clear frame header: `[wall_ms, counter, "author"]`. Nothing new is
invented, and an ack carries the ID only, never content or a content hash.

| Message | Direction | Meaning |
|---|---|---|
| `{"type":"ack_sub","v":N}` | member to hub, after `hello` | opt in; `N` is the highest version the member speaks |
| `{"type":"ack_ready","v":M}` | hub to member | `M = min(N, hub's highest)`. No reply = no acks |
| `{"type":"clip_held","v":1,"id":ID,"waiting":[dev…]}` | hub to author | the hub has the clip; these connected, ack-capable devices still have to confirm |
| `{"type":"clip_ack","v":1,"id":ID}` | receiver to hub | applied (or the clipboard already held it) |
| `{"type":"clip_ack","v":1,"id":ID,"from":dev}` | hub to author | that device confirmed |

**Compatibility.** An old hub ignores `ack_sub`, never answers, and the member neither acks nor retries. An old
member never sends `ack_sub`, gets no new message, is never listed in `waiting`, and sees the same frames as before.

### Sender rules

Only the **latest own** clip is tracked.

1. Wait about 2 s (plus 1 s per MB, so a large image is not resent while still uploading).
   Once the hub answers `clip_held` with devices still `waiting`, wait at least 2 s plus 4 s per MB from that answer,
   so the receivers can download it first: a resend makes the hub forward the whole frame to them again (2026-12-18, B61).
   While the clip is still leaving the device nothing is due; the wait starts once it has left (phone 2026-12-18, B55;
   Python member 2026-12-23, B65, Linux only).
2. No full confirmation: send the same frame once more.
3. Wait again. If the hub said nothing at all since that resend, the link is presumed dead: drop it and reconnect
   (at most once per clip). Otherwise stop sending and wait.
4. On any reconnect the latest own frame goes out again (existing behaviour).
5. Stop when every `waiting` device confirmed, when a newer clip (ours or received) supersedes it, when paused, or
   after 10 minutes. The 10 minutes end the retries only; the existing resync (section 1) is unchanged.

### Hub rules

* A frame equal in version to the stored one, from its author, is a **resend**: forward it again to the ack-capable
  addressed devices that have not confirmed, repeat `clip_ack` for those that have, answer `clip_held`.
* A frame older than the stored one is answered `clip_held` with an empty `waiting`: superseded.
* Acks for the last 32 versions per group are kept in memory.
* A device that vanished without a close is given up after about 7 minutes of silence (kernel keepalive, 2026-12-23, B64).

### Receiver rules

* Ack **after** the clipboard write, never on receipt. Paused, receive-off or a failed write: no ack.
* A resend of a clip already acked is acked again and **not** applied again. A resend of a clip received but not yet
  applied (the app's hold, section 3) does nothing; the ack follows the write.

The Python member also pings the hub every 20 s (timeout 40 s), so a dead receiving link is noticed and the
reconnect resync delivers what was missed. Since 2026-12-23 (B53) the election's check every 10 s also drops a connection on
which nothing at all arrives for 2 s. A failed clipboard write is retried for about 31 s and acked when it works (B66).

### Status feed

`flow` stays version 1; the additions are ignored by existing readers.

| Event | To | When |
|---|---|---|
| `out` | author | the hub forwarded the clip. For an ack-capable author it adds `clip` (the ID) and `confirms` (which of `to` will confirm) |
| `arrived` (new `dir`) | ack-capable author | one device confirmed: `to:[dev]`, `clip` |
| `in` | receiver | ack-capable: only when **it** confirms. Others: at forward time, as before |

An arrival animation should use `arrived`; a device in `to` but not in `confirms` is unconfirmed.

### What the hub now learns (adds to B39)

Which members support acks, and for each clip which device confirmed it and when (so also how long a device took:
a held or locked device is visible as a delay or a missing ack). Not content, not a content hash. The ID is made of
header fields the hub already saw.

## 3. Read before overwrite (Android)

While the helper is gone, or back but its one catch-up read has not returned, an incoming clip is **held**:

1. Helper attaches and reads the clipboard.
2. If that is a new local copy X, send it.
3. Then apply the held clip Y.
4. Last writer wins: X was sent after Y was received, so X is the newer version and is what every device ends on.
   The tablet writes Y (it lands in the clipboard history) and then puts X back. Neither write is echoed.

| Case | Result |
|---|---|
| Device locked (reads return nothing) | write at once |
| No helper within 5 s | write at once; a dead helper never blocks clips |
| Nothing copied in the gap, or the clipboard is empty/unreadable | write Y, nothing sent |
| Newer incoming clip while holding | only the newest is held |
| No helper since the app's service started | no hold (there is nothing to compare a read with) |

Limit: restoring X writes what the helper read, so a styled-text copy comes back as plain text on the tablet.

## 4. `tablet` device kind (B51)

On the wire and on disk a tablet is `"kind":"phone","subkind":"tablet"`, in `hello`, `status_sub.known`,
`roster`, `status_roster` and the hub's `known_devices` file. A reader that does not know `subkind` sees a phone,
so older hubs, members and a rolled-back hub need nothing. Details: `status-protocol.md`.
