# 04. Coordination: hub, ranking, naming service, panel, routing

Source of truth for the formal contract: `docs/design/coordination-v2.md` (decided
2026-10-28), `meshcore-groups.md`, `meshcore-lan.md`, `meshcore-state.md`. This file
explains the same design in plain words, adds how it was reasoned out in the two design
chats, and states what is built versus designed. Where this file and `coordination-v2.md`
disagree, `coordination-v2.md` plus the code win and this file must be fixed.

## 1. The problem in plain words

With several devices, who forwards the clipboard? One device is the **hub**. Every other
device connects to it. If the hub dies the others must agree on a new one **without a
vote**, without two devices both thinking they are in charge forever, and without an
untrusted device stealing the job. And when the old hub returns it should get the job back,
but only if it stays up for a while.

## 2. The ordering ("who is next in line")

Every device announces a **hello**: `{device_id, name, perm?, temp_rank?, will_hub}`.
Everyone sorts the known devices with the same key, so everyone computes the same list:

```
(has_perm ? 0 : 1,  perm ?? 0,  has_temp ? 0 : 1,  temp_rank ?? 0,  device_id)
```

| Layer | Source | Unique? | Exists when |
|---|---|---|---|
| perm | the naming service | always | the device has reached it |
| temp_rank | user-set locally (config or the hub's local panel) | no, can collide between fragments | no perm yet |
| unranked | nothing | n/a | brand new device |

Rules: perm always sorts before temp; a temp rank of 0 never beats a perm; `device_id` (a
persisted UUID that never changes) is only the last tiebreak, so the order is always strict
and total. Duplicate temp ranks are NOT renumbered; the tiebreak picks one and the panel
warns the loser. A preferred hub (the TV box) is simply the lowest rank in config, or the
configured `relay`.

**Why not renumber/shift on collision** (Harsh's earlier idea: a newcomer takes number 1 and
everyone else shifts): analysis showed that lets a typo'd or untrusted newcomer rewrite the
hierarchy. With the sort above, the newcomer simply loses the tie and becomes a client.
Harsh's compatible rule kept: **a device with no perm never outranks one with a perm; a
newcomer goes to the back.**

## 3. Hub = first reachable, willing device

* Hub = the first device in the order among devices I can currently reach with
  `will_hub = true`. If every reachable device has `will_hub=false`, the first reachable one
  is **forced** and the user is notified.
* `will_hub=false` removes a device from the election outright. No offer/decline dialog,
  because an offer round trip would add a timeout and a "nobody becomes hub" failure mode.
  Harsh's use case: the phone must never be hub (battery).
* A device can step down mid-session by flipping `will_hub` to false and re-announcing; the
  same debounce hands over.
* Preferred relay: members with `relay = {address}` try it first on every heartbeat; if it
  answers, it IS the hub (this is how failback to the box works).
* Detection: heartbeat 10 s, 3 missed pongs (about 30 s). Election: probe top-down with 2 s
  timeout each; first responder is hub; nobody answers means I am hub. Debounce 30 s.
  Since 2026-12-24 (decision 28 in `10`): a device that is its own hub with no other device
  attached checks every 2 s and leaves its hub without the debounce.
* Any device may be asked "who is your hub?"; there is no central "current hub decides".
  A returning old hub just announces its rank; everyone re-sorts; after 30 s of stability it
  takes over and the interim hub demotes. This replaces the earlier idea of a "claim" message.
* Split brain is accepted. Two hubs during a partition; when the wall lifts, the sort merges
  them (one hub survives, the other demotes). App data converges through the LWW register;
  only the current clipboard matters, so divergence is harmless. We deliberately did not use Raft/Paxos.

## 4. What was reasoned in the design chats (so nobody re-opens it blindly)

The original chats (see `12`) debated, with Harsh pushing and DeepSeek/Claude responding:

1. **Detecting a dead hub.** Heartbeat + 3 missed. Added by Harsh: the hub should publish
   which devices are online so others can skip dead ones; any device can be asked who its
   hub is; a returning old hub announces itself.
2. **A dead next candidate.** Probe top-down with a timeout, skip dead ones.
3. **Firewall splits (2v2).** Both sides elect locally; merge by the sort. Harsh's merge
   rules over time: the bigger network wins; newcomers with clashing numbers "go to the back";
   a control panel/website is the arbiter when fragments meet. Result after analysis: **the sort
   key is the merge**. "Larger fragment is the reference" is NOT implemented, because it
   needs fragment membership, which the pure core does not have; revisit only if real use
   shows a need (OPEN decision 2 in `coordination-v2.md`; phase 2).
4. **Internet for the panel/website.** Harsh first required the hub to have internet for merges,
   then dropped it: only the optional naming service needs it. No internet forwarding via
   a phone ("keep it simple").
5. **Two sources of truth.** Early spec said both "priority lives on the device" and "the
   website assigns priority". Resolved: perm comes only from the naming service (device
   treats it as a cache while offline, never writes it); temp rank is local and can be set
   offline through the hub's panel; device_id is the floor. **Three layers: perm, then temp,
   then device_id.** Offline devices never get a perm; an offline "next number" is a temp rank.
6. **Promotion order.** When several temp devices reach the naming service together the
   promotion is one **batch** (`/promote`) in the order the user already had, so the hub
   does not flip. Fallback if not batched: accept a flip, covered by the 30 s debounce plus a
   "you are now perm N" notification.
7. **Consensus.** Not needed: the answer is a deterministic function of a shared order
   and "who is answering".
8. **Agreeing with whoever pushed last.** DeepSeek flipped its answer three times; so the
   scenarios were turned into executable tests on the pure sort/election function. Rule
   for agents: tests decide, not who argues last.

## 5. Naming service and panel (DESIGNED ONLY)

Two different things that must not be confused:

| | Panel | Naming service |
|---|---|---|
| What | UI: devices, order, routing matrix, events; lets you reorder | Hands out perm numbers; holds the priority table; authority |
| Who runs it | The hub, as part of the app | The user, as separate infrastructure |
| Where | `http://<hub tailnet ip>:8766` (the URL moves with the hub; bookmark another device's) | Anywhere: TV box, Pi, free-tier cloud |
| Hosting question | none | yes, see below |

**Open-source model (decided in chat): ship it, don't host it.** The project does not run
a central instance (trust, cost, abuse). Ship a `naming-service/` directory later:
single binary (Go or Rust, about 400 lines), SQLite, Dockerfile, three deployment options
in the README (own hardware, free-tier cloud, **skip it entirely**).

**Skipping it is a first-class option.** Without it every device is unranked or temp-ranked and everything still works; you
lose perm numbers, remote reordering while the hub is offline, and the lock-while-offline guarantee.
Prefer hosting it on a device that is NOT the hub (if it sits on the box it is down whenever the box is, including transit): OPEN decision 1.

Naming service table: `device_id (pk), name, perm, locked_until, pending_perm, last_seen`
plus a `roster_version` counter (+1 per roster change).

| Endpoint | Does |
|---|---|
| `POST /join` | one new device gets `max+1` |
| `POST /promote` | batch: ordered list of temp devices; atomic, append after current max, idempotent |
| `POST /heartbeat` | clears `locked_until`, returns `pending_perm` and `roster_version` |
| `POST /reorder` | 409 if the device is locked; panel offers "queue for reconnect" (`pending_perm`) |
| `GET /roster` | roster + `roster_version` |

Rules: **frozen when unreachable** (a device uses its cached perm order filtered to
reachable members and never writes a perm; local edits are temp); **lock** (an offline
device with a perm cannot be reordered or reassigned); **roster_version** (a reconnecting
device adopts the highest version it can reach). Say "naming service reachable", not
"internet". If the naming service lives on the tailnet, the hub does not need public
internet to reach it. When a device returns it asks for the current list; if its own position is intact it just adopts the list (it does not broadcast its stale cache); if its position changed it goes to the back.

**Panel view (design):** reachable devices vs "heard about, not reachable" (so it never
claims to show what it cannot verify), per-device rank/hub/ping, pending changes, a Routing
tab (matrix, conflicts, per-device toggles), an Events tab, and buttons Reorder / Force hub /
Export roster. The panel is not a merge authority and not required for sync.

## 6. Routing preferences (DESIGNED ONLY, not in code)

* Each device owns two lists: `send_to` and `receive_from` (`*` or device ids), optionally with a
  mode per entry: `always` or `near`.
* Announced in `hello`; the hub **caches** them only to draw the panel and warn about
  mismatches (for example "IPHONE sends to SAMSUNG but SAMSUNG refuses"). Nothing routing-related lives on the naming service, and nothing is persisted at the hub (cache rebuilt from hellos on a hub change).
* The **sender** attaches the recipient list (`to`) because only it can measure its own
  proximity. The hub forwards to the listed addresses and never filters. Offline recipients:
  state channels exchange the current value on reconnect (event channels use the hub outbox).
* **Delivery = sender wants AND receiver accepts.** No third party decides.
* Proximity (a send rule, not a core feature): `Always / Same network / Proximity / Never`
  (ship Always/Never first). Same network = tailscale reports a direct LAN path or private
  subnets match. Proximity = BLE RSSI (about -70 dBm as "near"), needs a permission and costs battery.
  Failure policy: check my own adapter first: adapter off or permission missing = user choice,
  **fail closed** (do not override a user turning Bluetooth off); scan error = broken sensor,
  **fail open**; OS-suspended = grace period then fail closed with a notification; healthy =
  near if the peer advertised in the last 30 s.
* Example Harsh gave: at college, phone to home laptop = `near` (work copies must not travel
  home) while home laptop to phone = `always`.

## 7. Events and announcements (DESIGNED ONLY; from the design chat, not in repo docs before)

Rule: **every state transition the user cannot see is announced; every one they can see is not.**
Derived from transitions already happening; no new protocol; hub attaches its last 10 events to the roster broadcast;
dedup by event id; stored in `~/.local/state/clipsync/events.jsonl` (cap 2,000 lines) on the laptop and app-private storage on Android.

| Tier | Behaviour | Examples |
|---|---|---|
| 0 | log only, never surfaced | clipboard_sent/applied/skipped, heartbeat_ok, resort_no_change |
| 1 | passive (silent) | device_joined/left/unreachable/reconnected, order_changed, temp_mode_entered/exited |
| 2 | heads-up | hub_changed, became_hub, stepped_down, **your own device renumbered**, priority conflict, partition/merge detected, website unreachable, shizuku_down, config_error, willingness_changed |
| 3 | persistent until resolved | auto_sync_paused (Shizuku dead or no hub), became_hub_forced |

Anti-fatigue: coalesce within 10 s; never repeat the same subject unless the value changed;
Tier 0 hidden by default. Android: one ongoing status notification whose text changes (not a
stream), one silent channel plus one default-importance channel for Tier 2. Laptop:
`clipsync events [--follow]`, `clipsync status`. Event log problems never affect sync.
Carried by the **event channel** (hub outbox, ttl, receiver dedup) once built.

## 8. LAN and offline discovery (BUILT, loopback-tested; not tested on real hardware)

* A peer can carry several addresses of kinds `tailnet`, `lan`, `hotspot`, `static`, tried
  in that fixed order; the last address that completed a real authenticated handshake is
  remembered per peer (host:port only, in `~/.local/state/meshcore`) and tried first.
* Opt-in UDP discovery (`discovery = true`): authenticated beacons every 5 s; discovery only
  supplies addresses for devices already in `peers`; it never adds a device or changes ranks.
* Limits: client isolation on public Wi-Fi/airports blocks broadcast and multicast; a hotspot works only if it does not isolate clients; two devices on different networks with no
  internet cannot reach each other. The beacon is unencrypted metadata.
* Real test still owed: phone hotspot, mobile data off, laptop connected; confirm sync and a hub failover (`scripts/lan_check.py`, README "Testing without internet").
* Not implemented in Kotlin yet.

## 9. Built vs designed (coordination)

| Piece | State |
|---|---|
| Sort key, hub pick/probe, 30 s debounce, `will_hub`, forced hub | BUILT, TESTED (loopback) |
| No debounce and 2 s checks while alone on one's own hub (2026-12-24) | BUILT, TESTED (loopback, `tests/test_failback_alone.py`); measured with `tests/measure_netdrop_clip.py` |
| Preferred relay with automatic failback | BUILT, TESTED (loopback) |
| Groups, per-group isolation, relay-only role | BUILT, TESTED |
| LAN addressing + discovery | BUILT, TESTED, not on hardware |
| State channel (LWW + HLC), hub register | BUILT, TESTED (S1 to S14) |
| Perm numbers, naming service, `/promote` | DESIGNED ONLY (build later, only if needed) |
| Panel | DESIGNED ONLY |
| Routing preferences (`send_to` / `receive_from`, modes) | DESIGNED ONLY |
| Event channel and the announcement tiers | DESIGNED ONLY |
| Fragment-membership merge rule ("larger network is the reference") | NOT BUILT, deliberately deferred |
| Android hub failback and discovery | DESIGNED ONLY (Android stub tries a fixed list) |
