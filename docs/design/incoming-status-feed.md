# Incoming-transfer status feed (design, v1)

**Status: BUILT (2026-12-30, branch `feat/incoming-signal`, PR #6) and brought onto today's `main`
with a reader and live checks (2026-12-31, branch `clipsync-incoming-status`); not merged into
`main`, not installed.** meshcore `meshcore/coming.py` (hub, link, node), the daemon's feed
`clipsync/incoming.py`, the reference reader and test client `clipsync/incoming_reader.py`
(`clipsync incoming`), the Android app's announce (`wire/Coming.kt`), Win11Clip's reader
(Win11Clip PR #23). **How to read the feed, and the tools to develop against:**
[`incoming-feed-readers.md`](incoming-feed-readers.md). Records:
`docs/experiments/2026-12-30-incoming-signal.md` (where the code differs from this text: choices C3
to C8, extra reasons `receive_off`, `paused`, `undecryptable`, and `written` on `arrived`) and
`docs/experiments/2026-12-31-incoming-status.md`. Design run:
`docs/experiments/2026-12-25-incoming-feed-design.md`.

Harsh, 25 Dec 04:55 IST: "when devices send images and it takes time... win11clip should make a
fake spot for the incoming image(s, there could be more than one) and show them in the correct
order".

## 0. Example first

The tablet copies three photos within a second. On the laptop, Win11Clip shows three grey tiles
at once, in the order the tablet copied them, each saying "From Tablet". The second photo
finishes first: its tile turns into the photo in place, the other two stay where they are. The
first photo then arrives, then the third. Nothing jumped. If the third never comes, its tile
says "Didn't arrive from Tablet" and can be dismissed.

What the laptop's `clipsync subscribe` prints for that (abridged):

```
{"event":"snapshot","v":1,...,"features":{"incoming":1},"session":"k3f9q2","incoming":[]}
{"event":"incoming","v":1,"id":"1766640000100.0.tablet-1","state":"sending",...,"order":[1766640000100,0]}
{"event":"incoming","v":1,"id":"1766640000400.0.tablet-1","state":"sending",...,"order":[1766640000400,0]}
{"event":"incoming","v":1,"id":"1766640000700.0.tablet-1","state":"sending",...,"order":[1766640000700,0]}
{"event":"incoming","v":1,"id":"1766640000400.0.tablet-1","state":"arrived",...}
{"event":"incoming","v":1,"id":"1766640000100.0.tablet-1","state":"arrived",...}
{"event":"incoming","v":1,"id":"1766640000700.0.tablet-1","state":"timed_out",...}
```

## 1. Where it lives (layering)

| Layer | Adds | Clipboard words? |
|---|---|---|
| `meshcore` (wire, hub, link, node) | Opt-in control frames `coming_sub` / `coming_ready`, `state_coming`, `state_dropped`; a `Node` callback `on_state_coming(key, ver, wire_bytes, mime, phase)` and `on_state_dropped(key, ver, reason)` | **No.** It speaks of "a value for state key K, version V, N bytes, label M is on its way". Generic: a file-sync app gets the same thing for free |
| `clipsync` (engine, daemon, control socket) | Maps those callbacks for key `clipboard` to feed entries, adds kind, sender name, the timers, the end states and the local events | Yes, all of it |
| Win11Clip | Reads the local feed only (`clipsync subscribe`), never clipsync internals | Its own |

This keeps the 2026-12-18 rule (`14-backlog.md` section 0): meshcore stays free of clipboard
logic. The wire names avoid `clip_*` (the old `clip_held` / `clip_ack` names are a known
exception, not a pattern to copy).

## 2. Why a feed needs a wire change at all

A state frame is one WebSocket message. Neither `websockets` (10.4 and 15) nor the Android app
hands a receiver part of a message, so today a laptop learns of an image only when the whole
frame has reached it: too late for a placeholder. Two moments are earlier and both are cheap:

1. **The sender starts uploading.** The sender sends a small `state_coming` text frame just
   before the big binary frame, on the same connection, so the hub always has it first. The
   hub passes it on at once. This covers the slow upload leg (phone Wi-Fi, 1.78x base64 frames).
2. **The hub starts forwarding.** The hub has the whole frame and starts sending it to a
   receiver. The hub sends that receiver `state_coming` with phase `forwarding` first. This
   covers the download leg and **works for senders that do not announce** (today's Android app,
   older laptops), so the Python side alone already gives placeholders for phone images, only
   later in the transfer.

Byte progress (percent) is **not** possible in v1 for the same reason (whole messages). v1 has
coarse progress by phase. See section 9.

## 3. Wire format (meshcore, version 1)

JSON text frames beside `hello`, `status_sub`, `ack_sub` and the rest. Every one has `"v"`.

### 3.1 Opt in

| Frame | Direction | Meaning |
|---|---|---|
| `{"type":"coming_sub","v":N}` | member to hub, after `hello` | "send me `state_coming` / `state_dropped`"; `N` = highest version the member speaks |
| `{"type":"coming_ready","v":M}` | hub to member | `M = min(N, hub's highest)`. No reply: the hub is older; the member never announces to it and expects nothing |

A member announces its own sends only after `coming_ready`. A hub sends the two frames below
only to members that sent `coming_sub`. Old members and old hubs see nothing new (the Python
`Link` of older releases drops unknown text types; the Kotlin app ignores them).

### 3.2 `state_coming`

```json
{"type":"state_coming","v":1,"key":"clipboard","ver":[1766640000100,0,"tablet-1"],
 "wire_bytes":8392012,"mime":"image/png","to":["laptop-1"],"phase":"sending"}
```

| Field | Rule |
|---|---|
| `key` | the state key (the clipboard uses `clipboard`) |
| `ver` | the version the frame will carry, `[wall_ms, counter, author]`, exactly as in the state frame header. This is the clip ID already used by delivery acks |
| `wire_bytes` | length of the state frame the author is about to send (header and ciphertext), so what crosses the wire, not the image's own size |
| `mime` | same value as the frame header's optional `mime`; `null` if the sender leaves it out |
| `to` | same as the frame header's optional `to`; absent = everyone |
| `phase` | `sending` (author to hub; the author is uploading) or `forwarding` (hub to this receiver; the hub has the frame and is sending it now) |

Author to hub: `phase` is always `sending`. The hub checks `ver[2]` equals the sender's hello id
(same author check as state frames) and drops the frame otherwise. It then forwards a copy to
each **connected, subscribed, addressed** member other than the author, with `phase` kept.

Hub to receiver, `forwarding`: sent right before the hub forwards a state frame to that
receiver, for **every** forwarded state frame (announced or not, live or replayed after a
reconnect). The hub fills `wire_bytes` and `mime` from the frame it holds.

### 3.3 `state_dropped`

```json
{"type":"state_dropped","v":1,"key":"clipboard","ver":[1766640000100,0,"tablet-1"],"reason":"superseded"}
```

Hub to the receivers it sent a `state_coming` for, when that version will not come:

| `reason` | When |
|---|---|
| `superseded` | the frame reached the hub older than the value it already holds (another sender's newer clip got there first), so the hub does not forward it |
| `rejected` | the hub refused the frame (too big, bad header, skew over 300 s) |

A sender that disconnects mid-upload produces **no** `state_dropped`: it resends on reconnect
(existing behaviour, `delivery-acks.md`), so the receiver's timer decides (section 5).

### 3.4 Limits and abuse

* The hub keeps at most 32 announced-but-not-received versions per author per key; past that it
  drops the oldest silently. An announce whose frame never comes costs nothing but a receiver
  timer: any member can already send junk frames, it holds the group token.
* A receiver drops `state_coming` and `state_dropped` from a sender it has switched off
  (`receive_from` off) and while paused, the same as the clip itself. Nothing reaches the feed.
* The hub learns nothing new (B39): `ver`, `wire_bytes`, `mime` and `to` are all in the frame's
  clear header already. It learns the moment the upload **started**, a few seconds earlier than
  before.

## 4. The local feed (clipsync, version 1)

### 4.1 Transport: the existing control socket's `subscribe` stream

Decision (CC, 2026-12-25; undo: section 11): incoming entries are **new events on the existing
`subscribe` stream** of the control socket (`$XDG_RUNTIME_DIR/clipsync/control.sock` or
`$CLIPSYNC_CONTROL_SOCKET`, JSON lines). Reasons:

| Option | Verdict |
|---|---|
| **Existing `subscribe` stream** | **Picked.** Already built, tested and live (`status-protocol.md` part 5); backlog item 7 already names it; Win11Clip gets the sender's name and colour from the same snapshot; stdlib only; one socket to secure; `clipsync subscribe` is already the test client |
| `subscribe incoming` (filtered command) | Not in v1: an older daemon answers `4 subscribe takes no arguments`, which is fine, but the filter saves Win11Clip only a few roster lines. Can be added later without a version change |
| A second unix socket | Duplicates permission and lifecycle code for nothing |
| D-Bus signals | Needs a session-bus library (no stdlib D-Bus in Python), a bus name and an interface file; harder to test headless; Win11Clip's Rust side reads a unix socket with std only |
| Localhost HTTP / websocket | A TCP port to choose, guard and authenticate; any local user could connect |
| A JSON file Win11Clip polls | Latency or busy polling; no clean "clipsync went away" signal |

Old daemon, new Win11Clip: the snapshot has no `features.incoming`, so Win11Clip shows no
placeholders. New daemon, old reader: unknown events are ignored by the existing rule.

### 4.2 Snapshot additions

The first line of `subscribe` (and the `status` reply) gains three keys:

```json
{"event":"snapshot","v":1, "...":"existing keys unchanged",
 "features":{"incoming":1},
 "session":"k3f9q2wz",
 "incoming":[ <entries, same shape as the event below, without "event"> ]}
```

| Key | Meaning |
|---|---|
| `features.incoming` | highest incoming-feed version this daemon speaks. Absent = no incoming feed |
| `session` | random 8+ character id made at daemon start. A new value means clipsync restarted |
| `incoming` | every entry still in progress, plus ended entries from the last 60 s (at most 64, newest kept), so a reader that (re)connects can finish its tiles |

### 4.3 The `incoming` event

One line each time an entry is created or changes state:

```json
{"event":"incoming","v":1,"session":"k3f9q2wz",
 "id":"1766640000100.0.tablet-1",
 "from":{"id":"tablet-1","name":"Tablet","kind":"tablet","color":2},
 "order":[1766640000100,0],
 "kind":"image","mime":"image/png","wire_bytes":8392012,"size":null,
 "state":"forwarding","progress":null,
 "started":1766640000180,"updated":1766640003900,"deadline":1766640040000,
 "reason":null,"late":false}
```

| Field | Type | Meaning |
|---|---|---|
| `v` | int | event version, 1 |
| `session` | string | as in the snapshot |
| `id` | string | **stable id**: `"<wall_ms>.<counter>.<author>"` from the clip's version. The same clip always has the same id, across resends, hub changes and clipsync restarts. Treat as opaque; do not parse it (use `order` and `from`) |
| `from` | object | sender: `id`, and `name`, `kind`, `color` from the roster (`null` each if unknown) |
| `order` | `[wall_ms, counter]` | **the sender's order.** Strictly increasing for one sender (its hybrid clock), so clips copied together keep their order even if they finish out of order |
| `kind` | string | `image`, `text`, `file` or `unknown`, from `mime` (`image/*`, `text/*`, `text/uri-list` of local files, else `unknown`). Corrected once the frame is decrypted (state `writing` and later) |
| `mime` | string or null | header mime until decrypted, then the payload's own mime |
| `wire_bytes` | int or null | size on the wire (section 3.2) |
| `size` | int or null | the item's own size in bytes, known only once decrypted |
| `state` | string | section 4.4 |
| `progress` | null | reserved for byte progress (v2, section 9). Always `null` in v1 |
| `started`, `updated` | ms | receiver's clock: first seen, last change |
| `deadline` | ms or null | when it will be `timed_out` if nothing else happens (null once ended) |
| `reason` | string or null | for `failed` and `timed_out` (section 4.5) |
| `late` | bool | `true` on an `arrived` that came after `timed_out` |
| `on_clipboard` | bool | only on `arrived`: `true` (v1 always writes the clip it reports as arrived) |

Nothing carries clip content, and nothing carries a hash of it. Event lines are never logged.

### 4.4 States and their order

```
sending ──> forwarding ──> writing ──> arrived      (final)
   │            │             │
   └────────────┴─────────────┴──────> failed       (final)
   └────────────┴─────────────┴──────> timed_out ──> forwarding / writing / arrived (late)
```

| State | Means | Win11Clip shows |
|---|---|---|
| `sending` | the sender announced; it is uploading to the hub | placeholder, "From Tablet" |
| `forwarding` | the hub is sending it to this laptop | same, can say "Almost there" |
| `writing` | clipsync has it and is putting it on the clipboard (up to about 31 s of retries, B66) | same |
| `arrived` | on this laptop's clipboard now | the real item, in the placeholder's place |
| `failed` | it will not come; `reason` says why | failed tile, dismissable |
| `timed_out` | clipsync gave up waiting (section 5) | failed tile, dismissable |

Rules, all to be tested:

1. A state never goes back, except that a `timed_out` entry comes back to life (same id, same
   tile) if the same version shows up again (a resend, a new hub, a replay after reconnect).
2. `arrived` and `failed` are final. A duplicate of an arrived clip (a resend) makes no event.
3. Any state may be skipped. A short text often goes straight from nothing to `arrived`; a
   clip from a sender that does not announce starts at `forwarding`.
4. A first event for an id can be any state (a reader that missed earlier lines treats it as new).
5. Clips that are dropped before they become an entry (receive-off sender, paused, the
   receiver's own clip echoed back) never appear in the feed.

### 4.5 Reasons

| State | `reason` | When |
|---|---|---|
| `failed` | `superseded` | a newer clip (any sender) is already on this clipboard, so last-writer-wins keeps it and this one is not written; or the hub sent `state_dropped` `superseded` |
| `failed` | `rejected` | the hub refused it (`state_dropped` `rejected`) |
| `failed` | `too_large` | over the text or image limit after decrypt |
| `failed` | `undecryptable` | wrong group key (`dropped_undecryptable`) |
| `failed` | `invalid` | the frame failed validation |
| `failed` | `write_failed` | the clipboard write still failed after its retries (B66) |
| `failed` | `file_copy` | it was a file copy, which clipsync ignores (`06` section 3) |
| `timed_out` | `no_frame` | announced, but the frame never reached this laptop in time |
| `timed_out` | `clipsync_restarted` | used only by readers (section 6), never sent by the daemon |

A reader shows an unknown `reason` as a plain failure.

## 5. Timers (receiver side, clipsync)

Starting values; the build run measures real transfers and tunes them (never invent; record
what was measured):

| Entry is in | Times out after (from entering that state) |
|---|---|
| `sending` | 30 s + 8 s per MB of `wire_bytes` |
| `forwarding` | 15 s + 4 s per MB (the B61 rule for a receiver download, with margin) |
| `writing` | the write's own retry limit (about 31 s, B66), then `failed` `write_failed` |

Never more than 10 minutes in total (the delivery-ack limit). The clock is the receiver's
monotonic clock; the `ms` fields are its wall clock for display only.

## 6. Ordering, restart and reconnect rules

**Order on screen.** Placeholders sort by `order` within a sender. Across senders they sort by
`[order[0], order[1], from.id]`, the same total order last-writer-wins uses for the clipboard.
When an item arrives it replaces its tile **in place**; its own clipboard time does not move it.

**Daemon order.** Events for one id come in state order (section 4.4). Events for different ids
come in the order the daemon learns things, which is not the sender's order: readers sort.

**Reader connects.** Read the snapshot; for each `incoming` entry create or update a tile; drop
tiles whose id is not in the list and are not ended.

**`lagged` event** (the reader fell 256 events behind): reconnect at once for a fresh snapshot.

**clipsync stops or restarts mid-transfer.** The stream ends (EOF). The reader keeps its tiles
as they are for up to 5 s while it reconnects. Then:

* new snapshot with a **different `session`**: tiles in progress that are not in its `incoming`
  list become `timed_out` with `reason` `clipsync_restarted` (shown as "Didn't arrive").
  The restarted daemon reconnects to the hub, which replays its stored value: the latest clip
  shows up again under **the same id**, so its tile comes back to life (rule 1) and then arrives;
* no daemon within 5 s: tiles in progress become `timed_out` `clipsync_restarted`; keep
  retrying the socket (1, 2, 4 ... 30 s back-off, one log line per change of state, no spam).

**Hub restart or failover mid-transfer.** The author resends on reconnect and the new hub
forwards (`delivery-acks.md`), so the entry moves on under the same id. If the new hub got a
newer value first: `failed` `superseded`.

**Two senders at once.** Each has its own `order`; tiles interleave by the total order above.
Last-writer-wins still decides what ends on the clipboard: if the older clip reaches this
laptop after the newer one, it is `failed` `superseded` (section 10, question Q1).

## 7. Win11Clip: link and unlink (clipsync is optional)

clipsync needs no setup for a reader: a reader is just a subscriber (at most 16).

| Win11Clip state | What it does |
|---|---|
| **Not linked** (default, and when clipsync is not installed) | never opens the socket; no placeholders, no send cue, no errors in its log |
| **Link** (one step in Win11Clip) | checks the socket answers `status` with `0` and `features.incoming >= 1`; saves `linked = true` and the socket path in **Win11Clip's own config**. If the socket is missing: say in one line what clipsync adds and offer its installer (Win11Clip's run decides the wording) |
| **Linked, clipsync running** | keeps one `subscribe` stream open and draws tiles |
| **Linked, clipsync stopped** | reconnects with back-off, shows no tiles, pastes as normal (the `ignore-next` rule "paste anyway on any code" stands) |
| **Unlink** (one step) | closes the stream, drops every placeholder (they were never in history), saves `linked = false`. clipsync notices only that a subscriber left |

Placeholders are **never saved to Win11Clip history**; only a real item that arrived is.

**How Win11Clip gets the arrived item.** clipsync writes the clip to the laptop clipboard as
today; Win11Clip's own clipboard watch picks it up as usual. It puts that item in the tile of
the most recent `arrived` event of the same `kind` that it received in the 3 s before (or the 3 s
after) the clipboard change; if none matches, it is an ordinary new item. A user copy that lands
in that window can be mis-matched to a tile; the result is only a tile in the wrong slot, never
a lost item (Q2 offers a stronger match).

## 8. Security

* **Local only.** The socket is a unix socket in `$XDG_RUNTIME_DIR/clipsync/` (directory 0700,
  socket 0600), so only the same user can connect. The build run also checks the connecting
  uid with `SO_PEERCRED` and refuses other uids (defence in depth; add it if missing).
* **Who may read it:** any program of that user, the same as the clipboard itself. The feed
  carries device ids, names, kinds, sizes and timing, never content or a content hash.
* **Nothing is logged** from event lines; daemon logs stay content-free.
* **On the wire** nothing new is exposed to the hub (section 3.4), and a receiver hears only of
  clips addressed to it.

## 9. Versioning and later versions

* Wire: `coming_sub` / `coming_ready` negotiate `1 to 1`. Local: `features.incoming` = 1, every
  event `"v":1`. Readers ignore unknown fields, events, states (show as in progress) and
  reasons (show as failed). A breaking change bumps the number; a daemon that speaks v2 still
  serves v1 to a v1 reader only if a later spec says so (v1 readers check `v` and skip above 1).
* **v2 ideas, not in v1:** byte progress (fragmented WebSocket messages and `recv_streaming`
  on `websockets` 15; the laptop has 10.4, and OkHttp on Android sends one message); a file
  hand-off so a superseded clip can still reach history (Q1); the Android app reading the feed.

## 10. Open questions

| # | Question | Recommended answer | Who |
|---|---|---|---|
| Q1 | Two senders: if the older clip reaches the laptop after the newer one, last-writer-wins drops it (`failed` `superseded`). Should it still go into Win11Clip history (in its order slot) without touching the clipboard? | v1 reports it honestly as superseded. If Harsh wants it kept, v2 hands the item over through a 0600 file in `$XDG_RUNTIME_DIR/clipsync/incoming/` with `on_clipboard:false` | **Harsh** |
| Q2 | Matching an arrived item to its tile by kind and a 3 s window can mis-slot an item if he copies at the same moment. Stronger: an `sha256` of the exact bytes written, local feed only. That breaks the "no hash" rule of the status feed, though only on a 0600 local socket to the same user who can read the clipboard | Start with the window; add the local-only hash in the build run only if Win11Clip can read the raw `image/png` bytes it is offered (not a re-encoded copy) | Win11Clip run, then Harsh for the rule |
| Q3 | The Android app does not announce (`state_coming` `sending`), so phone images show a tile only when the hub starts forwarding | Add announcing to the Kotlin app in its own run (small: one text frame before each state frame after `coming_ready`) | next Android run |
| Q4 | Timer values in section 5 are guesses | Measure in the build run (quiet machine), then set them | build run |
| Q5 | Should short text show a tile at all? Most texts arrive in well under a second | Win11Clip shows a tile only for an entry not ended within 300 ms; the feed reports everything | Win11Clip run |

## 11. Undo

This is a design document; nothing ships. To undo the design: revert the commit that added this
file (`git revert <commit>`), or replace it. To back out the transport choice later: the feed
is only new events and three new snapshot keys, so removing it leaves `subscribe` exactly as in
`status-protocol.md` part 5.

## 12. Test plan

For the build run. Every case is an automated test with fakes first (fake transport, fake clock,
fake clipboard), then a two-process run with separate test instances, ports and a sandbox
`XDG_RUNTIME_DIR`; never the live daemon, the box or the phone.

### 12.1 meshcore (wire, no clipboard words)

| # | Case | Expect |
|---|---|---|
| M1 | member sends `coming_sub` v1 | `coming_ready` v1; a member that did not subscribe gets no new frame |
| M2 | old hub (ignores `coming_sub`) | member never announces; no error |
| M3 | author announces then sends | addressed subscribed receivers get `state_coming` `sending`, then `forwarding`, then the frame, in that order |
| M4 | `ver[2]` differs from the sender's hello id | announce dropped, nothing forwarded |
| M5 | frame with a `to` list | announce goes only to the listed devices |
| M6 | frame older than the hub's value after an announce | receivers get `state_dropped` `superseded`; no frame |
| M7 | receiver reconnects, hub replays its stored value | `state_coming` `forwarding` before the replay |
| M8 | 33 announces with no frames from one author | oldest dropped, hub memory bounded |
| M9 | dependency rule | `meshcore` still never imports `clipsync` (existing test passes) |

### 12.2 clipsync feed (the cases Harsh asked for, and more)

| # | Case | Expect |
|---|---|---|
| F1 | **1 image** | `sending`, `forwarding`, `writing`, `arrived`; one id throughout; `kind` image; `size` set at `writing` |
| F2 | **3 images sent together, finishing out of order** (fake transport delivers 2, 1, 3) | three entries at once with increasing `order`; each ends `arrived`; events for each id in state order; a reader sorting by `order` gets 1, 2, 3 at every step |
| F3 | **big image** (a source of tens of MB, shrunk by the sender to under 6,000,000 bytes, so a frame of about 8 to 11 MB) | `wire_bytes` matches the frame; deadlines scale with size; no `timed_out` on a slow but steady link |
| F4 | **failed** | one test per reason: `superseded`, `rejected`, `too_large`, `undecryptable`, `invalid`, `write_failed`, `file_copy`; each final, no later events |
| F5 | **timed out** | announce, then no frame: `timed_out` `no_frame` at the deadline (fake clock); then a late frame: `arrived` with `late:true` |
| F6 | **two senders at once** | entries from both interleave by `[order, from.id]`; the older one arriving after the newer ends `failed` `superseded` |
| F7 | **clipsync restarts mid-transfer** | new `session`; snapshot has no stale entry; the hub replay brings the same id back and it arrives |
| F8 | hub failover mid-transfer | same id continues on the new hub |
| F9 | sender does not announce (old Android) | entry starts at `forwarding` |
| F10 | receive-off sender, paused, own echo | no entry at all |
| F11 | duplicate resend of an arrived clip | no event |
| F12 | reader connects mid-transfer | snapshot `incoming` lists it; ended entries kept 60 s, at most 64 |
| F13 | slow reader | `lagged`; reconnect gives a consistent snapshot |
| F14 | old daemon | no `features.incoming`; reader shows nothing |
| F15 | another uid connects | refused (`SO_PEERCRED`) |
| F16 | no content in feed or logs | event lines and log lines never contain clip text, image bytes or hashes |

### 12.3 Test client for Win11Clip's run

* `clipsync subscribe` already prints the stream; it will print `incoming` lines too.
* Add `scripts/fake_incoming_feed.py` (build run): serves a control socket at a given path and
  replays scripted scenarios F1, F2, F3, F4, F5, F6 and F7 (EOF, then a new `session`), so
  Win11Clip can test its tiles with no network, no second device and no real clipsync.
* Built 2026-12-31: `clipsync incoming` (the reference reader, printing tiles in order) and
  `scripts/incoming_feed_live_check.py` (the cases with separate daemon processes, and `--serve`).
  See [`incoming-feed-readers.md`](incoming-feed-readers.md) section 7.
