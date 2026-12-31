# Peer to peer or hub on small networks

Research of 2026-12-31 (record: [`../experiments/2026-12-31-p2p-vs-hub.md`](../experiments/2026-12-31-p2p-vs-hub.md)),
from Harsh's question of 2026-12-25 16:36 IST: is peer to peer better and faster than the hub when there are only a few
devices, and does the TV box hub "unpack and repack" what it relays? Code measured: `meshcore/` as on `main` `555e929`
(what the box, the main laptop and the old laptop run since 2026-12-24; `meshcore/` is unchanged up to this branch),
with websockets 15.0.1 and Python 3.13 (what Debian trixie on the box ships).

Status label (handbook section 4): **TESTED in the network lab**, not on real devices. Peer to peer is a **prototype in
the lab only** (`tests/netlab/benchnode.py`); nothing in the daemon or the app changed.

## Answer in short

1. **The box hub does not unpack and repack the clip.** It forwards the sender's exact bytes: all 552 lab clips
   arrived with the sender's SHA-256, through the relay and through a member hub. The re-packing Harsh remembers was
   real until 2026-12-18: the hub compressed every frame again for every receiver (permessage-deflate), removed by D9.
   What remains: the hub **stores the whole clip before it sends it on** (it does not stream), and on the real box every
   byte passes **Tailscale's user-space WireGuard** (decrypted and encrypted again on a 2012 ARM CPU).
2. **Text: direct is never slower, and the difference is too small to notice** (home Wi-Fi 0 ms, away from home
   6 ms; a laptop as hub doubles it for the others, 4 to 8 ms and 33 to 65 ms).
3. **Images, the box as it really is (slow): direct wins every time on home Wi-Fi up to 5 devices**, 5.2x faster at 2
   devices and 3.4x at 5 (2 MB image: 0.67 s direct vs 3.46 s through the box; 2.50 s vs 8.50 s at 5). The lab's slow
   box is calibrated to the real one: 3.46 s in the lab, 3.2 to 3.6 s measured through the real box on 2026-12-18.
4. **Images, a fast hub (a wired box that keeps up with the Wi-Fi): the hub wins from 3 devices**, 24 % faster at 3
   and 37 % at 5, because the sender uploads once; at 2 devices it is a tie (on Wi-Fi a direct packet also goes through
   the access point).
5. **Away from home (tailnet, phones on 4G): direct wins only at 2 devices** (22 % faster: no store and forward); from
   3 devices the box on fibre wins clearly (37 % at 3, 63 % at 5), because a 4G uplink cannot carry 2 to 4 copies.
6. **A laptop as hub (the box away) is never better than direct**: the same time for images, twice the time for text.

## The rule (recommended)

1. **One receiver: direct**, on any network, when a direct connection answers; else the hub.
2. **Several receivers on the home LAN: direct** to every receiver that answers on its LAN address, **while the box is
   the slow path it is today**. If the hub path becomes fast (the box also listening on the LAN after B4, or a faster
   hub), images to 2 or more receivers go through the hub again (from 3 devices).
3. **Several receivers away from home (the sender reaches them only over the tailnet): through the hub.**
4. **Text and other small items: whatever path is up**; never wait for a better one.
5. **No relay box at all: direct to everyone (full mesh) up to 5 devices** instead of electing a member as hub, once a
   phone can accept a connection (Part 1c); until then a phone connects out to the laptops, as today.
6. **Always:** a direct send that fails falls back to the hub at once (B69: two devices on the same home access-point
   radio cannot reach each other), and the hub stays the record keeper (delivery status, the stored latest clip for a
   device that joins later), as backlog 1 already says.

In one line: **direct below 3 devices everywhere; on the home Wi-Fi direct up to 5 while the box is slow; through
the hub from 3 devices when the sender is away from home.** The choice is made per clip from the receivers it goes to
(backlog 1: the share-to and receive-from lists), not from how many devices are on the network.

Undo: this is a recommendation, nothing is built. To keep today's behaviour, do nothing (everything through the hub).

## 1. Does the box hub unpack and repack what it relays?

**In the code: no, not any more.** What the hub does with a clip (`meshcore/hub.py`, `_handler`, the state frame branch):

1. reads the whole WebSocket message (the `websockets` library unmasks the client's frame: XOR, C speedups on the box,
   `speedups.cpython-313-arm-linux-gnueabihf.so` is in trixie's `python3-websockets` 15.0.1-1);
2. parses only the clear header (`decode_state_frame_ex`: magic, length, a small JSON object) to learn the key, the
   version, the author, `to` and `mime`. That makes two in-memory copies of the frame (`bytes(frame)` and the body
   slice), a few milliseconds for 10 MB on the box;
3. **cannot decrypt**: the box has no group key (role relay); the body stays the sender's Fernet token;
4. stores the frame bytes as the group's latest value (`StateRegister.merge`, for devices that connect later);
5. puts **the very same bytes object** on each receiver's queue (`other_queue.put_nowait(payload)`); each receiver's
   sender task writes it as one WebSocket message.

What Harsh remembered was real until 2026-12-18: the hub agreed **permessage-deflate** with every client, so it
**compressed every frame again for every receiver**, one after the other: about 1.76 MB/s per receiver on the box, so
about 8 s per receiver for an 8 MB photo, for almost no gain (encrypted bytes do not compress; ratio 0.76 on the base64
text). That was turned off by D9 (`a587bef`, `compression=None` in `ws_serve`, `2026-12-18-fix-run.md`), merged into
`main` and on the box since 2026-12-24.

**In the lab: confirmed.** Every receiver's frame had the same SHA-256 as the sender's (`identical` in every row below,
relay and member-hub included), and no connection negotiated an extension (`Sec-WebSocket-Extensions` empty). The relay
spends about 4 ms of CPU per MB for the first receiver and about 0.6 ms per MB for each further receiver on this
laptop's i7 (section 3.4); the sender and each receiver spend 3 to 4 times that (Fernet and base64).

**What is still unpacked and repacked on the box, and cannot be removed by clipsync:** the transport. The box hub
listens only on its tailnet address (`11` section 4, until B4), so every clip to or from the box goes through
**Tailscale's WireGuard in user space** (`wireguard-go`, checked on tailscale.com/blog/throughput-improvements): the box
decrypts every packet coming in and encrypts it again for each receiver, on a 2012 ARM Cortex-A9. With direct peer to
peer the box is not in the path at all. The 2026-12-18 numbers (8 MB image: about 13 s through the box, about 1.1 MB/s
end to end, both directions) are consistent with that, but they also include the phones' own Tailscale; separating the
two needs one read-only look at the box while a clip passes (NEEDS_HARSH in the record).

## 2. The lab

`tests/netlab/` (README there): one network namespace per device, made without sudo through `rootlesskit`; a bridge as
the switch; `tc netem` for the links; kernel WireGuard for the tailnet. Every device is a real Python process with the
real meshcore hub and link and real clipsync frames (base64 image inside JSON, Fernet, state frame).

| Profile | Model | Why these numbers |
|---|---|---|
| `lan` | home Wi-Fi: **one shared airtime of 100 Mbit/s** for all Wi-Fi devices, both directions (an `ifb` with one netem rate), 1.5 ms per air pass; the box on a cable | infrastructure Wi-Fi: a packet from one Wi-Fi device to another goes up to the access point and down again, so it uses the air twice; Wi-Fi 5 gives about 100 Mbit/s of real airtime in a home |
| `lan-wifibox` | the same with the box on Wi-Fi too | how the box is connected at home is not recorded |
| `tailnet` | every device somewhere else: own access link **10 Mbit/s up, 40 down, 15 ms** (4G); the box at home on fibre **100 / 100, 3 ms**; WireGuard between every pair | the case where the tailnet matters: away from home |

Topologies (all with one sender, `m0`, and every other member as receiver):

* **relay**: everyone uses the box (no key), today's normal case. Sender to box, box to each receiver.
* **member-hub**: a member that is not the sender is the hub (today, when the box is away and a laptop is elected).
* **p2p**: full mesh; each device runs its own hub and connects to every other device's hub, so the sender hands its
  clip to every receiver itself. Built from the existing `HubServer` and `Link`, no new wire.

Payloads: text of 100 characters (641-byte frame), images of 2 MB and 5.5 MB of random bytes (photos do not compress;
frames 3.56 MB and 9.78 MB, the same 1.78x as in the daemon). Times: from the sender's "copy" (before building the
frame) to the receiver's decrypted, hash-checked clip, on one monotonic clock.

## 3. Results

Medians of the time until the **last** receiver has the clip, in seconds (text in milliseconds). 4 clips per image cell,
15 per text cell, after one warm-up clip. Full tables with first receiver, throughput and CPU:
[`../experiments/2026-12-31-p2p-vs-hub.md`](../experiments/2026-12-31-p2p-vs-hub.md); raw data:
`docs/experiments/2026-12-31-p2p-vs-hub-results.jsonl`.

### 3.1 Home Wi-Fi (`lan`): box on a cable, fast

| | 2 devices | 3 devices | 5 devices |
|---|---|---|---|
| text, relay / member-hub / direct (ms) | 4.1 / 4.0 / 4.1 | 4.0 / 8.0 / 4.1 | 4.3 / 8.0 / 4.1 |
| 2 MB image, relay / member-hub / direct | 0.67 / 0.67 / 0.67 | **0.97** / 1.33 / 1.28 | **1.58** / 2.55 / 2.50 |
| 5.5 MB image, relay / member-hub / direct | 1.82 / 1.82 / 1.81 | **2.66** / 3.62 / 3.48 | **4.31** / 6.93 / 6.81 |

### 3.2 Home Wi-Fi with the box as it really is (`lan-slowbox`, box capped at 18 Mbit/s each way)

| | 2 devices | 3 devices | 5 devices |
|---|---|---|---|
| text, relay / direct (ms) | 5.5 / 4.1 | 5.5 / 4.1 | 6.3 / 4.1 |
| 2 MB image, relay / direct | 3.46 / **0.67** | 5.12 / **1.28** | 8.50 / **2.50** |
| 5.5 MB image, relay / direct | 9.48 / **1.81** | 14.20 / **3.48** | 23.26 / **6.81** |

Direct is the same measurement as 3.1 (the box is not in its path). Calibration: the real box moved a 2 MB image in
3.2 to 3.6 s and an 8 MB one in about 13 s on 2026-12-18 (`2026-12-18-fix-run.md`); the lab's slow box gives 3.46 s.
Whether the box or the phones' own Tailscale is what is slow is not proven (NEEDS_HARSH in the record).

### 3.3 Home Wi-Fi with the box on Wi-Fi too (`lan-wifibox`, relay only; taken under load)

| | 2 devices | 3 devices | 5 devices |
|---|---|---|---|
| text, relay (ms) | 8.1 | 8.7 | 7.5 |
| 2 MB image, relay (direct from 3.1) | 1.45 (0.67) | 2.10 (1.28) | 3.15 (2.50) |
| 5.5 MB image, relay (direct from 3.1) | 3.81 (1.81) | 5.24 (3.48) | 8.80 (6.81) |

A box on Wi-Fi uses the air twice per receiver more, so direct wins at every size.

### 3.4 Away from home (`tailnet`: devices on 4G, 10 up / 40 down Mbit/s, 15 ms; box on fibre; WireGuard)

| | 2 devices | 3 devices | 5 devices |
|---|---|---|---|
| text, relay / member-hub / direct (ms) | 38.8 / 31.9 / **32.0** | 38.7 / 66.7 / **33.5** | 39.0 / 64.8 / **33.5** |
| 2 MB image, relay / member-hub / direct | 4.09 / 3.20 / **3.19** | **4.10** / 6.63 / 6.47 | **4.62** / 12.75 / 12.55 |
| 5.5 MB image, relay / member-hub / direct | 11.00 / 8.74 / **8.73** | **11.03** / 17.42 / 17.39 | **12.50** / 34.66 / 34.49 |

### 3.5 CPU (seconds per clip, on this laptop's i7; the box's 2012 Cortex-A9 is much slower per core, not measured)

| | sender | relay hub | each receiver |
|---|---|---|---|
| text | 0.001 | 0.000 to 0.001 | 0.000 to 0.001 |
| 5.5 MB image, home Wi-Fi, 2 / 5 devices | 0.11 / 0.11 | 0.038 / 0.057 | 0.14 / 0.17 |
| 5.5 MB image, tailnet, 2 / 5 devices (WireGuard counted in) | 0.11 / 0.18 | 0.17 / 0.34 | 0.19 / 0.37 |
| 5.5 MB image, direct, 5 devices: the sender sends 4 copies | 0.14 (home) / 0.22 (tailnet) | none | 0.16 / 0.43 |

The hub's own work (header parse, copies, WebSocket framing) is small; the big costs are the sender's and receivers'
base64 and Fernet, which are the same in every topology. On the tailnet, WireGuard's encryption makes every hop cost
CPU, the hub's hops included: that is the "repacking" that remains, and on the real box it runs in user space.

### 3.6 Why

* **Direct sends one copy per receiver from the sender.** On Wi-Fi every copy crosses the air twice (up to the access
  point, down to the peer); on 4G the 10 Mbit/s uplink carries every copy. So direct grows with the receivers.
* **The hub takes one copy and fans out,** from a wired or fibre link. But it **stores the whole frame first** (a
  WebSocket message is forwarded once it is complete), so at 2 devices on a slow link it adds the second hop's time
  (3.19 s direct vs 4.09 s on the tailnet). And it is only as fast as the box: the real one is the slowest link today.
* **A member hub** has the sender's problem (its own Wi-Fi or 4G uplink carries every copy) plus the extra hop.

## 4. The losing options, kept

* **Always direct (full mesh) with a fast hub available:** loses from 3 devices for images, 24 to 37 % at home and
  37 to 64 % away from home (tables 3.1, 3.4), and costs the sender one connection and one upload per peer (5 devices:
  4 copies, 0.22 s CPU per 5.5 MB clip on the tailnet). Kept as the rule's "no box" case and for one receiver.
* **Always through the hub (today):** loses at 2 devices away from home (22 %), on home Wi-Fi with today's slow box at
  every size (3.4 to 5.2x), and with a box on Wi-Fi at every size. It is still the only path that works when two
  devices cannot reach each other (B69, a phone without a server) and it keeps the delivery record, so it stays as the
  fallback and the record keeper.
* **A member as hub (laptop elected when the box is away):** never better than direct in the lab (tables 3.1, 3.4).
  It stays until phones can accept connections (Part 1c), because a phone cannot be reached directly today.
* **Not measured, so not ruled out:** a hub that streams frames on instead of storing them (would remove the 2-device
  penalty; a wire change), and the box listening on its LAN address (removes Tailscale from the home path; needs B4).


## 5. What this does not cover

* Real devices. The lab is a model: one fast CPU for every device, kernel WireGuard instead of Tailscale's user-space
  one, no Wi-Fi retries or rate changes. The real-device check is in the record's NEEDS_HARSH and in Part 1b's
  real-device matrix.
* The TV box's own CPU. In the lab the hub runs on the i7; on the box the same work is slower (Python on a Cortex-A9,
  plus Tailscale's user-space WireGuard). That only makes the hub slower, so it moves the rule further towards direct.
* Phones as peers: the Android app has no server today (`15-build-plan.md` Part 1c), so a phone cannot accept a direct
  connection yet; direct from a phone means the phone connects out to the laptop, which the prototype also does.
