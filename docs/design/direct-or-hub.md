# Direct or hub per item (meshcore, plan Part 1b-d)

Built 2026-12-31 (`docs/experiments/2026-12-31-direct-or-hub.md`), from the research of the same day
([`../research/p2p-vs-hub.md`](../research/p2p-vs-hub.md)). **Not deployed yet**; see "Deploy plan" below.

## What it does

Each item (a clip) a laptop sends goes either straight to each receiver ("direct", one hop) or through the hub (the
TV box, or an elected member: two hops), chosen per item. The hub stays the record keeper either way: it stores
every item, so a device that joins later still gets the newest clip from it.

## The setting

| Where | Key | Values | Default |
|---|---|---|---|
| clipsync daemon config (TOML, top level) | `route` | `"auto"` (the rule below), `"hub"` (everything through the hub, the behaviour before 2026-12-31) | `"auto"` |
| same | `hub_is_fast` | `true` when the hub is a fast wired machine, not the TV box | `false` |
| meshcore `MeshConfig` (library) | `route`, `lan_direct_max`, `hub_is_fast` | as above; `lan_direct_max` is the LAN limit while the hub is slow | `"hub"`, 5, `false` |

The library default is `"hub"`: another app built on meshcore gets direct sends only when it asks for them. clipsync
asks for `"auto"`.

**Undo:** `route = "hub"` in `~/.config/clipsync/*.toml` and restart the daemon. Nothing else changes: the other
devices keep sending as they like, and the hub forwards whatever reaches it.

## The rule (`meshcore/route.py`, pure)

Per item, with N = the number of devices in the group (sender plus receivers):

1. `route = "hub"`, or no receiver can be reached directly: everything through the hub.
2. Small items (64 kB or less, so every text clip) go direct only over a link that is **already open**; they never
   wait for a new connection (the research found no gain worth having for text).
3. One receiver: direct (direct wins below 3 devices everywhere: one air path instead of two).
4. Every receiver on the LAN: direct while N is at most `lan_direct_max` (5); 2 when `hub_is_fast`.
5. Any receiver only on the tailnet: direct only when N is at most 2; else through the hub.

A receiver is "on the LAN" when the address that answers for it is private, loopback or link-local and not in
Tailscale's 100.64.0.0/10 or fd7a:115c:a1e0::/48 (or `.ts.net`); an address `kind` written in the config wins.
Devices that cannot be reached directly (phones, which have no server yet; old daemons) get the item through the hub
in the same plan.

## How a direct send works

* Every laptop member already runs its own `HubServer`. A peer link (`meshcore/peers.py`) is a client connection to
  the receiver's server at the address from the `[[peers]]` config, LAN addresses first. Connect timeout 1.5 s on
  the LAN, 4 s on the tailnet.
* Success is the receiver server's `held` (ack version 2), not the clipboard write.
* The direct copy is addressed `to: [receiver]`. The hub copy carries `"direct": [ids]` in its header: the hub
  stores it and forwards it to every receiver **not** in that list, so nobody gets it twice.
* When some receivers need the hub, the hub copy goes first; when all are direct, it goes when the direct sends
  are done.
* **Fallback (B69):** a direct send that fails (no address answers, the link drops, no `held` in 3 s plus 2.5 s per
  MB) marks that receiver failed for 60 s and sends the hub copy at once without it in `"direct"`. If the hub copy
  had already gone, a top-up goes: the hub sends the item only to the devices it has not sent it to yet.
* Each result is a status event `{"event": "direct", "to", "ok", "why", "net", "item", "seconds"}` on the local feed.
* Idle peer links close after 120 s; links to devices that left the roster close at once.

## Compatibility

* Direct is used only when the hub speaks ack version 2 (this build). An old hub (the box before this deploy) gets
  everything, so it never forwards an item a receiver already had.
* A device says `"direct": 1` in its hello when it accepts direct items. Old daemons and the Android app do not, so
  they get everything through the hub.
* The new header fields (`direct`, `ch`, `ttl`) are ignored by old decoders: Python `decode_state_frame_ex` on
  `main` and the Android `StateFrame.decode` read only the keys they know (checked 2026-12-31).
* Ack version 2 renames `clip_held` / `clip_ack` to `held` / `ack`; the version is agreed per connection
  (`ack_sub` / `ack_ready`), so the Android app (version 1) keeps the old names.

## Limits (known, not bugs)

* Phones neither receive nor send directly until the app has a server (plan Part 1c).
* If the sender dies after its direct sends and before the hub copy (all-direct case), devices that join later get
  the older clip from the hub until the next one.
* The read-only box check (CPU of `tailscaled` and the hub while a 2 MB clip passes) is still open; the
  "box is the slow path" assumption is the research's model (NEEDS_HARSH 6 in the plan).

## Tests

* `tests/test_route.py`: the rule table and `network_of_host` (27 tests).
* `tests/test_direct_route.py`: a relay and members on loopback (6 tests): direct to two with the hub keeping the
  record and a late joiner, fallback through an unreachable port (B69), hub-only, small items, to-one, a peer that
  stops and comes back.
* `tests/netlab/test_netlab_route.py` (needs `CLIPSYNC_NETLAB=1`): the scenario table in a fresh lab per test, with
  the real `Node` (`tests/netlab/routenode.py`, `route_lab.py`). Results in the run record.

## Deploy plan (for the next run or the easy-setup merge, item 83)

Order matters: direct needs an ack-version-2 hub, so with an old box nothing goes direct.

1. Merge this branch (via `docs/clipsync-plan`) into `main` with the usual rule: 3 clean suite runs on Python 3.12 and
   3.13.
2. **Box hub first.** Build the bundle with `scripts/box_bundle.sh`, copy, back up `/opt` and install as in
   `deploy/box/README.md` and `2026-12-24-deploy-main.md`; `scripts/box_check.py` must pass. The members still send
   everything through it until they are updated (their `route` default is `"auto"`, but direct needs a peer that
   says `"direct": 1`).
3. **Old laptop, then main laptop** daemons: update the detached worktrees (`~/.local/share/clipsync-live-main` and
   the old laptop's) and restart `clipsync-daemon`. Each laptop's `[[peers]]` must list the other with its LAN and
   tailnet addresses (it already does for the election).
4. Check: copy an image on one laptop; the other gets it; the local feed shows `"event": "direct"` with
   `"ok": true`; the tablet still gets it through the box. Then with the old laptop's daemon stopped: an image still
   reaches the tablet (fallback).

**Undo,** fastest first:
1. `route = "hub"` in the laptop configs, restart the daemons (no code change).
2. Laptops: check out the previous commit in the live worktree, restart.
3. Box: `ssh root@100.102.147.28 'systemctl stop clipsync-relay && tar -C /opt -xzf /root/<backup>.tar.gz &&
   systemctl start clipsync-relay'` with the backup made in step 2.
