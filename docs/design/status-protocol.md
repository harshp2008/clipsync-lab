# Status feed, routing rules and pause (protocol v1)

This is the shared brain for the future device-graph UI. The daemon, the hub and the
protocol carry everything a UI needs; **no UI is built yet**. Part 1 to 5 are implemented
(Python, in this repo). Part 6 is what the Android app must implement. Part 7 is a design
only. Part 8 is the visual spec the UI must follow.

Nothing in the feed ever carries clip content, and nothing carries a hash of it. A flow
event says *that* something of some type and size moved between two devices, never what.

## 1. The known-device roster

The hub remembers every device it has seen in a group.

| Field | Meaning |
|---|---|
| `id` | the device id (1 to 128 characters) |
| `name` | its display name, from its hello |
| `kind` | `phone`, `tablet`, `laptop`, `relay` or `other` |
| `color` | identity colour, a palette index 0 to 5 |
| `online` | live; true while it has a connection to the hub (not stored) |
| `last_seen` | ms since the epoch on the hub's clock; for an online device it is now |

**Tablets.** On the wire (hello, `status_sub.known`, `status_roster`) and in the roster file a
tablet is `"kind":"phone","subkind":"tablet"`. A peer that predates tablets ignores `subkind`
and shows a phone; a peer that knows it reads `tablet`. `subkind` is only read next to
`kind:"phone"`, and an unknown value is ignored. The daemon's local feed (part 5) says
`"kind":"tablet"`. The Android app calls itself a tablet from 600 dp smallest width up.

`kind` comes from an optional `kind` in the member's hello. A member that does not say
(an older Android app) gets a guess from the words in its id and name (`phone`, `pixel`,
`laptop`, `relay`, `tv box` ...), else `other`. A kind a member sends is never replaced by a guess.

The hub keeps the roster in `known_devices.<group>.json` in its state directory (mode
0600, replaced atomically, at most 64 devices; the least recently seen is dropped past that).
A relay keeps one per group. A member also keeps a copy of what the hub tells it, so that
when it becomes the hub it hands out the same colours.

### Identity colours

The wire carries a palette **index**. Each UI maps the name to a colour in its own theme;
this document defines names, not hex values.

| Index | Name |
|---|---|
| 0 | purple |
| 1 | teal |
| 2 | coral |
| 3 | pink |
| 4 | crimson |
| 5 | brown |

Rules, all covered by tests:

* assigned by the acting hub the first time it sees a device, then **never changes**;
* distinct while a slot is free (the lowest unused index), then the least used index
  (so the seventh device shares with one of the first six);
* never blue, green, yellow/amber or grey: the UI reserves those four for the current
  device, the "I send" lane, the "I receive" lane and the hub / no-hub states (part 8);
* when two copies of the roster disagree (a new hub vs a member's cache) the colour that
  was **assigned first** wins, so every copy converges on the same colour;
* only the hub that is acting assigns colours. A standby hub does not observe itself
  until it actually becomes the hub.

## 2. Messages on the websocket (version 1)

All three are JSON **text** frames, so they sit beside `hello`, `roster` and the rest of the
control frames. Every one has `"v": 1`.

**Opt in.** A member sends `status_sub` after its hello. Until it does, the hub sends it
nothing new, so a client that predates this feed sees no change at all.

```json
{"type":"status_sub","v":1,"known":[{"id":"phone-1","name":"Pixel","kind":"phone","color":0,"last_seen":1765000000000,"color_at":1765000000000}]}
```

`known` is optional: the roster the member remembers, for a hub that has lost its own.

**Roster.** Sent to each subscribed member when it subscribes and whenever the roster, the
hub or its role changes.

```json
{"type":"status_roster","v":1,"time":1765000100000,"you":"phone-1",
 "hub":{"id":"tvbox","name":"TV box","role":"relay"},
 "devices":[
  {"id":"phone-1","name":"Pixel","kind":"phone","color":0,"online":true,"last_seen":1765000100000},
  {"id":"laptop-1","name":"Laptop","kind":"laptop","color":1,"online":false,"last_seen":1764990000000}]}
```

`hub.role` is `relay` (the TV box: forwards only, has no clipboard) or `device-hub` (a
member that took over). `hub` is `null` when nobody is acting.

**Flow.** Sent only to the device the event is about, and only to subscribed members. A device
never hears about other pairs' traffic.

```json
{"type":"status_flow","v":1,"dir":"out","to":["laptop-1","tablet-2"],"mime":"text/plain","bytes":212,"time":1765000100500}
{"type":"status_flow","v":1,"dir":"in","from":"laptop-1","mime":"image/png","bytes":48213,"time":1765000100700}
```

`mime` is the content type from the frame header (`null` if the sender did not say).
`bytes` is the size of the encrypted body the hub saw, not the clip's own size. `to` lists
who the hub actually forwarded to.

**Arrival.** With delivery acks (`delivery-acks.md`, opt-in, versions 1 to 1) the feed also says
what really arrived. These are additions to flow v1 that older readers ignore:

* `out` to an ack-capable author carries `clip` (the ID, `[wall_ms,counter,"author"]`) and
  `confirms` (which of `to` will confirm). For the others in `to`, forwarding is all anyone knows.
* `{"type":"status_flow","v":1,"dir":"arrived","to":["phone-1"],"clip":[...],...}` goes to the
  author when one device has written the clip to its clipboard.
* `in` goes to an ack-capable receiver only when it has confirmed; to others at forward time.

### What the hub learns (unchanged threat model, one more item)

The hub already saw who talks to whom and when. It now also records the **content type and
encrypted size** it reports in flow events (`mime` and `to` are in the frame's clear header).
It still cannot read content: the body is encrypted with the group key, which the hub never has.
A group that does not want the hub to see even the content type leaves `mime` out; the
feed then reports `null`.

### Versioning and compatibility

* A reader ignores a `v` it does not know, and ignores fields it does not know.
* **Old client, new hub:** it never sends `status_sub`, so it gets nothing new. The hub's
  `roster` control frame is unchanged.
* **New client, old hub:** the old hub ignores the unknown text type; the client simply
  never receives a roster. (The Python `Link` of an older release raises on an unknown
  type and drops the frame; the Kotlin app ignores unknown text frames.)
* The state-frame header gains two optional keys, `to` and `mime` (part 3). An old receiver
  ignores keys it does not know and an old hub forwards the frame to everyone, so a client
  that does not know `to` still works. It just cannot be targeted, and it would receive a
  frame meant for others from an old hub (the new hub does not send it).

## 3. Routing: the `to` list

A state frame header may carry `"to": ["id", ...]` (at most 32 ids).

* **No `to`** (or a hub that does not know it): everyone in the group, as before.
* **With `to`:** the hub forwards the frame to those ids only; it also uses `to` when it replays
  its stored state to a device that connects later, so an excluded device does not get it later either.
* **The receiver checks too.** A device that is not in `to` drops the frame even if a hub
  forwarded it (an old hub, or a bug), and a device drops clips from a sender it has switched off.
* The sender sets `to` from its own rules (part 4): every known device except itself and the
  devices it has switched off. With nothing switched off it sends **no** `to` at all, which is the
  old frame byte for byte, so unaddressed traffic is unchanged.

Limitation: `to` can only list devices the sender has heard of. A device that joins later and
that the sender never saw is not in the list, so while any device is switched off, a brand
new device does not get that sender's clips until the sender learns of it (the roster it
receives updates this). Legacy transports (the relay `RelayTransport`) cannot address
clips, so on them send rules do not apply and only receive rules and pause do.

## 4. Rules and pause

Two switches per other device, **default on**, plus one global pause. They live in
`<state_dir>/clipsync-rules.json` (mode 0600), not in `config.toml`, and survive a restart.

| Rule | Effect |
|---|---|
| `send_to[device] = off` | this device does not send its clips to that device |
| `receive_from[device] = off` | this device drops clips whose sender is that device, whatever the hub did |
| `paused` | sends nothing, ignores everything incoming; clips copied during the pause are forgotten, not sent when it ends |

A rule for a device never seen yet is simply "on". At most 256 rules are stored.

Turning every known device off for sending sends nothing at all (not an empty `to`).
`clipsync send` while paused is refused (`paused: nothing is sent`).

## 5. The control socket

The unix socket (mode 0600, `$XDG_RUNTIME_DIR/clipsync/control.sock` or
`$CLIPSYNC_CONTROL_SOCKET`). One request line per connection, reply `<code> <message>`.
`ignore-next` and `send` are unchanged.

| Command | Reply |
|---|---|
| `status` | `0 <one JSON line>`: the snapshot below |
| `rules get` | `0 <JSON>`: `{"paused":false,"send_to":{"id":false},"receive_from":{}}` (only the switched-off ones are listed) |
| `rules set send\|receive <id> on\|off` | `0 changed` or `0 unchanged` |
| `pause on\|off\|status` | `0 paused` or `0 running` |
| `subscribe` | no single reply: a stream of JSON lines until the client hangs up |

Same commands from the shell: `clipsync status`, `clipsync subscribe`,
`clipsync rules get|set ...`, `clipsync pause on|off|status`.

**Snapshot** (the `status` reply and the first line of `subscribe`):

```json
{"event":"snapshot","v":1,"time":1765000100000,
 "you":{"id":"laptop-1","name":"Laptop","kind":"laptop"},
 "connected":true,"paused":false,
 "hub":{"id":"tvbox","name":"TV box","role":"relay","self":false},
 "devices":[{"id":"phone-1","name":"Pixel","kind":"phone","color":0,"online":true,
             "last_seen":1765000100000,"self":false,"send":true,"receive":true}],
 "rules":{"paused":false,"send_to":{},"receive_from":{}}}
```

`send` and `receive` on each device are the effective switches. `self` marks this device.

**Events after the snapshot** (each a JSON line):

| `event` | When | Fields |
|---|---|---|
| `roster` | the roster, the hub or colours changed | as the wire roster, with `self`, `send`, `receive` added to each device |
| `flow` | one of this device's own clips moved | `dir` (`out`, `in` or `arrived`), `to` or `from`, `mime`, `bytes`, `time`; with acks also `clip`, and `confirms` on `out` |
| `hub` | the hub, its role or this device's connection changed | `connected`, `hub` (or `null`) |
| `rules` | a rule or the pause changed | `paused`, `send_to`, `receive_from`, and `changed` (`direction`, `device_id`, `allowed`) for a rule change |
| `lagged` | the reader was too slow | `dropped`: how many events were lost (the queue holds 256) |
| `incoming` | a clip from another device is on its way or ended (feature `incoming` 1; branches `feat/incoming-signal` and `clipsync-incoming-status`) | `id`, `session`, `from` (`id`, `name`, `kind`, `color`), `order`, `kind`, `mime`, `wire_bytes`, `size`, `state` (`sending`, `forwarding`, `writing`, `arrived`, `failed`, `timed_out`), `reason`, `late`, `started`, `updated`, `deadline`; `on_clipboard` and `written` on `arrived`. Full rules: [`incoming-status-feed.md`](incoming-status-feed.md) |

With the incoming feed the snapshot also has `"features":{"incoming":1}`, `"session"` (new on
every daemon start) and `"incoming"` (the entries still on their way and those ended in the last
60 s, at most 64). The socket refuses a peer of another uid (`SO_PEERCRED`). `clipsync incoming`
prints these entries as placeholder tiles in the sender's order (the reference reader; how to
read the feed: [`incoming-feed-readers.md`](incoming-feed-readers.md)).

A device that is itself the hub also gets `roster` and `flow` events (from its own hub
code), so a laptop acting as the hub shows the same feed as a member.
At most 16 subscribers at once; a seventeenth gets `4 too many subscribers`.

## 6. What the Android app must implement later

The Kotlin app today sends hello, ignores unknown text frames and unknown header keys, and
sends and receives state frames. To join the graph it needs, in this order:

1. (Done: the hello now says phone or tablet, part 1.) Send a `status_sub` after the hello (then parse `status_roster`
   and `status_flow` as in part 2; ignore any `v` above 1 and any unknown field).
2. Remember the roster it was last given, and send it as `known` in `status_sub`, so a phone
   that becomes the hub keeps everyone's colours.
3. Read an optional `to` and `mime` from the state header; drop a frame whose `to` does not
   contain its own id.
4. Keep the two switches and the pause per device in its own storage, apply them as in part 4,
   and put `to` in the header it sends when something is switched off.
5. Draw the graph (part 8) from `status_roster` and `status_flow`.

`urls` in the debug configuration already accepts several addresses (whitespace or comma
separated) and the client cycles through them, so no change is needed to reach both the box and the laptop.

## 7. Hub view (design only, not built)

A read-only page the hub could serve so that any browser on the tailnet can look at the graph.

* One extra HTTP route on the hub's existing port: `GET /view?token=...` is **not** acceptable (tokens
  in URLs end up in logs); use `Authorization: Bearer <view token>` or a cookie set by a first
  `POST /view/login` with the token in the body.
* A **separate view token**, never the group token and never the e2e key. It can read the roster
  and flows of the group and nothing else: no frames, no rules, no pause, no sending.
* The same JSON as part 5, over `GET /view/status` (snapshot) and a websocket or server-sent
  events stream at `/view/events`.
* From a viewer that is not a member the hub sends the roster and the hub-level flows only
  (`from`, `to`, `mime`, `bytes`, `time` for every pair), which is a wider view than any single
  device gets. That is why it needs its own token and is off by default.
* Off by default; the token is generated on first enable and stored 0600 next to the group tokens.

## 8. Graph visual spec

For the UI that will draw this feed. The wording is normative.

**Layout**

* The hub is the **biggest node, in the centre**, with a slowly pulsing halo.
* When the hub is a device and not the relay, that device moves to the centre and an
  **amber banner** says it is acting as the hub. Handing back moves it out again.
* With no hub the centre is an **empty dashed ring** and every line is dotted.
* The other devices sit on a **ring** around the centre, joined to the hub by a **radial spoke**.
  Past 8 devices a **second, outer ring** is used. Labels go outside the ring.
* The current device has a **blue outline**.
* Every node has a thin ring in its **identity colour** (part 1).
* An **offline** device is dimmed with a dashed outline, has **no spoke**, and its label reads
  "last seen ..." (relative: "3 min ago", "yesterday").
* A device that is connecting has an **animated dashed** spoke.

**Lanes.** Each spoke has two thin lanes, drawn from the current device's point of view:

* **green**, arrow toward the device: *I send to it*;
* **yellow**, arrow toward the hub: *I receive from it*.

A lane **disappears** when its rule is off (`send` or `receive` false). The current device's own
spoke has no lanes and is plain **grey**.

**Packets**

* A packet is a dot. Its colour is the **other** device's identity colour (the receiver's when
  I send, the sender's when I receive).
* A clip sent to two devices travels to the hub and **splits there into two dots**.
* The target node **ripples once** on arrival.
* **Only flows that involve the current device are animated**, because that is all the feed carries.

**Accessibility**

* **Never rely on colour alone:** lanes carry arrowheads and a legend, offline is dashed as well as
  dimmed, the current device has a label ("you") as well as the outline.
* With **reduce motion** on, dot movement is replaced by a **flash of the lane**; the halo does not pulse
  and the ripple becomes a single brief outline change.

## 9. Open points

* The hub assigns colours, so two groups that share a device give it two colours; fine, they are separate rosters.
* A device that left the group stays in the roster until pushed out by the 64-device limit; there is no forget command yet.
* `to` cannot address a device the sender has never heard of (part 3).
