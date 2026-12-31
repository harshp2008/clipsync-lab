# 15. Build plan: sync library, network tests, PixelBoard, device graph, TUI

Written 2026-12-25 by the planning run (`docs/experiments/2026-12-25-build-plan.md`) from Harsh's brief of
2026-12-25 14:21 IST, the handbook, `docs/design/status-protocol.md`, `docs/design/coordination-v2.md`,
`14-backlog.md`, the open draft PRs #1 to #4, branch `feat/easy-setup`, and **the code on `origin/main` `132b448`**.
Status labels are the handbook's (README section 4). Nothing in this file is built; each part is its own run with its
own record.

---

## 1. What Harsh asked for (his brief, in short)

1. **Device graph on every device:** the current hub in the middle; coloured lines to the other devices on the same
   network or tailnet; **two lines per device, one for sending and one for receiving**; a **yellow packet** that moves
   from the sender to the hub and on to the receiver every time something is sent.
2. **Choose per device** whom you send to and whom you receive from, and **others can see** that you are not listening
   to them. Choose who is the hub.
3. **Hard network tests:** the hub dies (does the phone become the second hub?), the hub comes back, a network split
   (and how to show it), hotspot, LAN and tailnet.
4. **The sync technology is its own module**, reused later for notification sync, file sync and, in the end, a
   replacement for every part of KDE Connect (screen mirroring later).
5. **A real UI** on Android (today it is "a text box to set up the process") and on the laptop; **Windows later**.
6. **A TUI** for screenless boxes like the TV box, easy and good-looking.
7. **PixelBoard**: a smallest-possible patch with placeholders for slow incoming items, so sending works away from Wi-Fi
   without wireless debugging or Shizuku. Win11Clip's loading tile tested end to end.
8. Later in the same message: memory grows over days somewhere (find it); a January installer for all his projects.

## 2. What is really built today (code and tests, 2026-12-25)

Full evidence table: the run record, section "What is really built". The points that shape this plan:

| Area | State |
|---|---|
| Sync layer (Python) | `meshcore/` is separate from `clipsync/` in code (test-enforced), but clipboard words are in its wire (`clip_held`, `clip_ack`, `clip_id`) and it only knows "one latest value per key". No event channel. TESTED |
| Sync layer (Android) | inside the app (`wire/`, `net/HubClient.kt`, `SyncState` mixes wire state and clipboard echo rules). Not a module |
| Hub failover | Python only: election, debounce, failback, alone-failback in 2 s. TESTED on loopback. PR #2 adds hub-death, comeback and split tests (pass, not merged). **Two real machines never** |
| Phone as hub | **impossible today**: the app is a client only and its hello always says `will_hub=false` |
| Android status feed (`status-protocol.md` part 6) | **not built** beyond the phone/tablet kind in the hello |
| Rules and pause | laptop daemon only (`clipsync rules`, `pause`). The hub does not know anyone's receive rules, so nobody can see "X is not listening to you" |
| Android UI | main screen is platform Views with no Material (PR #3 G4); Compose BOM `2025.09.00`, dynamic colour |
| Laptop UI | none; CLI only |
| Easy setup | built on `feat/easy-setup` (join with a code, approve, signed device list, revoke, `install.sh`, Android join screen), not merged |
| LAN / hotspot | Python discovery TESTED on loopback; never on a real hotspot; Android has no discovery |
| Win11Clip loading tile | the tile works (fake feed 3/3) but **never shows for a real image**: clipsync sends no early signal. Win11Clip live check 20/20 on `origin/main`. Details in the run record |
| Security page | none |
| TUI, Windows | none |

Python suite on `origin/main`: 755 passed (2026-12-25, 3.12). Kotlin: 204 tests, 0 failed, 2 skipped (2026-12-24).

## 3. Rules every part follows

1. **Library rule** (decision 25): networking goes in the sync library, never in clipsync; clipboard logic never goes
   in the library. Each part says which side it touches.
2. **Backend before UI** (queue rule 3): every UI part starts with its backend, edge cases and tests.
3. **Mobile UI is Material 3 Expressive, strictly** (Harsh, 2026-12-25 01:24 IST), with **UScreen Pro's green** as the
   brand colour instead of blue: seed `#047857` (light `primary`), `#34D399` (dark `primary`), containers `#DCEDE3` /
   `#183F2C` (from UScreen's `Theme.kt` and `index.css`). Library: `androidx.compose.material3:material3` **1.5.0**
   (stable, 2026-11-18): the expressive theme (`MaterialTheme.materialExpressTheme`, `expressiveLightColorScheme`),
   `MaterialTheme.motionScheme`, `ButtonGroup`, `SplitButton`, `FloatingToolbar` and toggle-button shape morphing are
   stable there; `LoadingIndicator` and `MaterialShapes` are still experimental. Every deviation goes in the part's
   record with its reason. Recheck m3.material.io and the release page at the start of Part 3.
4. **Undo and redo follow who did what** (Harsh, 2026-12-25 11:41 IST). How it applies in Part 3 (the design to
   build and test, not today's behaviour): you pick the tablet as hub (your step) and the group hands over to it (the
   automatic follow-up). Undo 1 hands the hub back; Undo 2 clears your pick. Switching "receive from laptop" off is
   one step; a clip the laptop sent while it was off was skipped, and Undo does not fetch it back: the undo says
   plainly "clips skipped while it was off can't be brought back" and switches receiving on again. Anything you asked
   the app to do as one action (for example "pause everything for an hour") is one Undo. Redo mirrors the same steps.
   A test for each case.
5. **Tests decide** (decision 16). Network claims need the network lab (Part 1b) or a device; "works" needs a date.
6. **Nothing live is replaced without a backup and a way back**: the live laptop daemon, the box hub, the A55, the
   tablet, Win11Clip's install, Harsh's Gboard. Each device step names its backup and its undo.
7. Each part: its own branch from `main`, draft PR, run record in `docs/experiments/`, handbook files updated (`08`,
   `09`, `10`, topic file), README current.

## 4. The parts, in order

Sizes: **S** = under half a run (about 2 h of agent time), **M** = one run (4 to 6 h), **L** = two or three runs,
**XL** = four or more. "Model" is the one to start with; Opus 5.5 for wire, concurrency, Kotlin networking and patching,
Sonnet 5.6 for docs, UI polish and straightforward code. Antigravity (agy) only for small docs once agy-mcp works.

| # | Part | Delivers | Tested by | Size | Model | Needs Harsh or a device |
|---|---|---|---|---|---|---|
| P | Merge what is waiting | PR #2 and `feat/easy-setup` in `main` (their records say how to resolve the conflicts) | the gate on the merged result | S | Opus 5.5 | **Harsh's merge word** for both |
| 0 | Incoming signal and Win11Clip end to end | clipsync's `incoming` feed event (PR #4 design), Win11Clip's `--slow` check made real, a loading tile for a real image | meshcore and feed tests from PR #4's plan; Win11Clip live check with the slow image | M | Opus 5.5 | none to build; Harsh installs the Win11Clip build when he likes |
| 0b | Security page | `docs/security.md`: plain words, every claim linked to the code and the test that backs it, and what is **not** protected | review against the code; a test list per claim | S | Sonnet 5.6 | none |
| 1a | Sync library cut (**Python side built 2026-12-31**, branch `clipsync-direct-or-hub-rule`, `2026-12-31-direct-or-hub.md`; Kotlin module still to do) | the library with no clipboard words (wire aliases, versioned), a state channel and an **event channel** (queue, ttl), a Kotlin `:meshcore` Gradle module split out of the app, shared test vectors | Python and Kotlin unit tests; cross-language vectors; the whole suite unchanged | L | Opus 5.5 | none |
| 1b | Network lab and hard tests (**started 2026-12-31**: `tests/netlab/` lab, profiles lan / tailnet, first use the direct-or-hub research, `2026-12-31-p2p-vs-hub.md`) | a rootless network lab (namespaces, bridges, `netem`) and the scenario suite in section 5.1b; fixes for what it finds; F2 fixed | the lab itself, then the real-device matrix | L | Opus 5.5 | real-device matrix: box off at the plug, tablet hotspot, mobile data + tailnet |
| 1b-d | Direct or hub per clip (research done 2026-12-31: `docs/research/p2p-vs-hub.md`; **built 2026-12-31**, laptops only, not deployed: `docs/design/direct-or-hub.md`) | the rule of that page: direct below 3 devices everywhere, direct on the home LAN up to 5 while the box is the slow path, hub from 3 devices away from home; fallback to the hub on a failed direct send; the hub keeps the delivery record | the lab's `p2p_bench` cases as tests, then one real run (box path measured, NEEDS_HARSH 6) | M | Opus 5.5 | ~~Harsh: yes to the rule~~ (yes, 2026-12-31 06:03); one read-only look at the box during a clip; the deploy |
| 1c | Phone can be the hub | a Kotlin hub (WebSocket server, election, forwarding, roster, status feed) in `:meshcore`; the phone takes over when the box dies and hands back | Kotlin unit tests on the shared election vectors; Python nodes against the Kotlin hub in the lab; tablet as hub | L | Opus 5.5 | **Harsh: may a phone be hub on battery?** Tablet and A55 runs |
| 2 | PixelBoard bridge | the clipsync bridge service with placeholders, one Morphe patch for PixelBoard, a rebase-and-build action | bridge unit tests; an emulator test keyboard; the patch applied in CI; a real phone with PixelBoard | L | Opus 5.5 | **Harsh supplies his Gboard APK** and installs on his phone; route check (section 6) |
| 3a | Graph backend | Android part 6 (`status_sub`, roster, flows, `to`, rules, pause); **published rules** so others see "not listening"; group-wide flows; hub choice | Python and Kotlin tests; lab scenarios with three devices | M | Opus 5.5 | none |
| 3b | Android app UI | Compose, Material 3 Expressive, green: the graph screen, per-device send/receive, hub choice, setup without a text box, undo/redo | Compose UI tests, screenshot tests, TalkBack and reduce-motion checks, the tablet | L | Opus 5.5 for the graph, Sonnet 5.6 for screens | tablet run; Harsh's look on the A55 |
| 3c | Laptop UI | a GTK 4 / libadwaita app (Python) over `clipsync subscribe`: the same graph, switches, hub choice | unit tests on the view model; a nested GNOME Shell run like Win11Clip's harness | M | Sonnet 5.6 | Harsh's look |
| 4 | TUI for screenless boxes | `clipsync setup --tui`: join with a code (QR in the terminal), device list, approve, revoke, rules, hub state, a text graph, doctor | snapshot tests of the screens; a run over SSH on a Debian armv7 chroot or the box (copy, not the live hub) | M | Sonnet 5.6 | one run on the box over SSH (a second instance, not the live hub) |
| 5 | Memory growth | a soak harness (RSS and `tracemalloc` over hours) for the daemon, the hub and the app; the leak fixed | the soak itself, measured last (queue rule 11) | M | Opus 5.5 | a long run on the box or a spare machine |
| 6 | Windows | a Windows daemon and later a UI | later | XL | later | later |

Rough total for P to 5: about 12 to 16 runs, which matches Harsh's "one week, maybe two".

**Why this order, and where it differs from the suggested one:** the suggested order was 1, 2, 3, 4, 5. The code says:
(a) the Win11Clip tile is one small feature away and its design is done, so it goes first as Part 0; (b) "phone as
second hub" is not a test but a whole Kotlin hub, so Part 1 splits into 1a, 1b, 1c; (c) the graph needs backend work
(published rules, group flows, hub choice) before any drawing, so Part 3 splits into 3a, 3b, 3c; (d) PR #2 and
`feat/easy-setup` touch the same files as Part 1, so they are merged first (Part P). PixelBoard (2) can run in
parallel with 1b and 1c because it touches only the app's bridge and a separate patch repo.

## 5. The parts in detail

### P. Merge what is waiting

* PR #2 (`fix/small-bugs-failure-tests`): removes the single-relay mode, adds the hub-failure tests, fixes B6, B15, B28,
  B31, B34, B76. PR #1, #3, #4 are docs only and can merge any time.
* `feat/easy-setup`: join with a code, device list, revoke. Its record names the conflicts with PR #2 (`README.md`,
  `config.py`, `daemon.py`, two docs).
* Gate: three clean runs on 3.12 and 3.13, Kotlin tests. Deploy stays separate (`11`).

### 0. Incoming signal and Win11Clip end to end

**Delivers.** The `incoming` event on the control-socket feed and the meshcore `state_coming` / `state_dropped`
messages from `docs/design/incoming-status-feed.md` (PR #4), with generic names (library rule). The Android app
announces its sends (PR #4 Q3). Win11Clip's harness gets the `--slow` check from this run's record as a real check.

**Tests.** PR #4's plan (9 meshcore cases, 16 feed cases). End to end: Win11Clip's live harness with a 5.9 MB image
must show the tile within 1 s of the copy and replace it with the image. The probe of 2026-12-25 is the baseline (no
tile, record section "Win11Clip loading tile").

**Also:** F2 (an image over 1 MB on a pure X11 session without the image helper sticks the clipboard) is fixed in
Part 1b or here if it is small: refuse with a clear error, or serve through the helper.

### 0b. Security page

One page, `docs/security.md`, in plain words. Every claim names the code and the test that back it. It says what is
protected (clips encrypted end to end per group with Fernet; the hub has no key; join codes with ECDH and a slow hash;
revoke with a new key, from easy-setup once merged) and what is not (no secret filtering by design; the token crosses
`ws://` in clear without TLS, B4 open; the hub sees who talks to whom, sizes and content types; a removed device keeps
old clips; PixelBoard's signing key was once exposed upstream). Linked from the README.

### 1a. Sync library cut

**Delivers.**
1. Generic wire names beside the old ones: `held` / `ack` / `item_id` accepted and sent with a version bump; old peers
   keep working (the hub translates for a device that did not say the new version). Clipboard words leave
   `meshcore/` (backlog section 0 lists every spot).
2. The app interface of `coordination-v2.md` section 2: `state_channel(name)` (today's behaviour) and
   `event_channel(name, ttl)` (delivered once, queued at the hub for offline devices, expires). The event channel is
   what notification sync and file sync need.
3. Android: a Gradle module `:meshcore` (no Android clipboard code in it) with the wire, the client and the delivery
   tracker; `SyncState`'s echo rules stay in the app.
4. Shared test vectors (`tests/vectors/`) for every message, run by both languages.
5. Decision to record: the library stays in this repo until the first second app starts (coordination-v2 open point 4).

**State (2026-12-31, `2026-12-31-direct-or-hub.md`).** Items 1, 2, 4 and 5 are built on the Python side: ack version 2
(`held`, `ack`, `item`) with version 1 kept per connection for the app; `state_channel` and `event_channel`
(`meshcore/channels.py`); the hub's event outbox (queued for offline devices, ttl); library vectors in
`tests/vectors/clipsync_wire_v1.json`. The library stays in this repo (item 5). Item 3, the Kotlin `:meshcore` module,
is not done: the app keeps working through version 1.

**Tests.** The full suite must pass unchanged (wire compatibility), plus new channel tests and the Kotlin module's own.

### 1b. Network lab and hard tests

**Delivers.** `tests/netlab/`: a rootless lab built from user and network namespaces, veth pairs, bridges and `tc
netem` (checked on this laptop 2026-12-25: veth, bridge, netem and nested namespaces all work without sudo). Each
device is a namespace running a real daemon or hub with a fake clipboard. Marked `netlab`, run on its own, one at a
time (queue rule 12).

**Scenarios** (each a test with an expected result written first):

| Scenario | Expected |
|---|---|
| hub dies mid-transfer, stays dead | another device takes over; nothing lost, nothing twice (PR #2 does this on loopback; the lab adds real packet loss) |
| hub comes back | one hub again, newest clip wins, no split brain |
| planned handover (box restart) | under the debounce, no clip lost |
| phone becomes hub (after 1c) | box dies, the phone is hub, laptop and tablet follow, box returns, hand back |
| network split, both halves copy | two hubs, each half syncs inside; heal: one hub, newest clip everywhere (PR #2's rule, now with real namespaces) |
| split shown in the feed | each half's roster marks the others offline with last seen; the UI rule in 3a |
| hotspot, no internet | phone namespace is the access point; LAN discovery finds the hub; no tailnet route |
| client isolation (airport Wi-Fi) | bridge ports isolated: discovery fails, tailnet path still works, the UI says why |
| LAN and tailnet both, LAN drops | the tailnet address takes over within one probe |
| IP change (new DHCP lease) | reconnect within one probe, no restart |
| packet loss 5 % / 20 %, delay 300 ms | clips arrive, acks hold, no resend storm |
| slow link (2 Mbit/s) with an 8 MB image | the `incoming` tile shows, the image lands, a newer text does not wait behind it |
| one-way loss (asymmetric) | detected as dead within the silent-link check |
| flapping link (up/down every 5 s) | no hub flapping (debounce), no lost clip |
| laptop sleeps (SIGSTOP) and wakes | it rejoins and gets the newest clip (B68 rule) |
| clock skew of 10 min on one device | HLC still orders correctly |

Then the **real-device matrix** (needs Harsh or a device run): box unplugged; tablet hotspot with the laptop, no
internet; A55 on mobile data with the built-in Tailscale; airport-like isolated Wi-Fi if one is at hand.

**State (2026-12-31).** The lab exists: `tests/netlab/` (README there). It enters a user namespace through
`rootlesskit`, because Ubuntu 24.04 and later block plain `unshare -U` (AppArmor); one namespace per device, a
bridge, netem, an `ifb` for shared Wi-Fi airtime, and a kernel WireGuard mesh for the tailnet profile. Its first use was
the direct-or-hub research (next section). The scenario table above is still to be written as tests.

### 1b-d. Direct or hub per clip (research 2026-12-31)

Harsh asked (2026-12-25 16:36 IST) whether peer to peer is faster on small networks and whether the box "unpacks and
repacks" what it relays. Answer and numbers: [`../research/p2p-vs-hub.md`](../research/p2p-vs-hub.md); record:
`2026-12-31-p2p-vs-hub.md`.

* The box forwards the sender's exact bytes (552 of 552 lab clips); the per-receiver re-compression was removed by D9
  on 2026-12-18. It does store each clip whole before forwarding, and on the box Tailscale's user-space WireGuard
  decrypts and encrypts every packet.
* Text: no difference worth having (0 ms at home, 6 ms away).
* Images on home Wi-Fi with the box as slow as measured on 2026-12-18: direct is 3.4 to 5.2 times faster at 2 to 5
  devices. With a fast wired hub the hub wins from 3 devices (24 to 37 %).
* Away from home (4G): direct wins at 2 devices (22 %), the box on fibre from 3 (37 to 64 %).

**Delivers (when Harsh says yes):** backlog 1 built with that rule: a direct link per receiver beside the hub link (the
lab's `benchnode.py` mesh mode shows the pieces exist: each device runs its `HubServer` and links to its peers), the
choice per clip from the share-to and receive-from lists and the path each receiver answers on, an immediate fallback
to the hub (B69), the hub keeping the delivery record. Depends on 1a (the library cut) and, for phones receiving
directly, 1c (a server in the app).

**State (2026-12-31).** Built for laptops on branch `clipsync-direct-or-hub-rule` (record
`2026-12-31-direct-or-hub.md`, feature page `docs/design/direct-or-hub.md`): `meshcore/route.py` (the rule),
`meshcore/peers.py` (peer links), the hub copy with a `direct` list so the hub keeps the record and forwards to the rest
only, fallback with a top-up (B69), and the setting `route = "auto" | "hub"` (clipsync default `"auto"`). Tested on
loopback and in the network lab with the real `Node` (`tests/netlab/test_netlab_route.py`). Not deployed: the deploy
plan (box hub first) is on the feature page. The box check stayed open: the box refused this laptop's key.

### 1c. Phone can be the hub

**Delivers.** A hub in Kotlin inside `:meshcore`: a WebSocket server (library choice at the part's start: Ktor CIO
server or Java-WebSocket; record the choice and its size), hello and token check, roster, forwarding with `to`, the
stored latest value, the status feed, delivery acks; the election from `meshcore/election.py` and
`coordination.py` on the same vectors. The hub runs inside the existing foreground service and listens on Wi-Fi, the
hotspot and the built-in Tailscale (tsnet) interface.

**Rules.** `will_hub` becomes a setting. The relay (box) stays preferred; the phone is a fallback hub. Recommendation
for the battery question (NEEDS_HARSH 2): "only while charging or above 50 %", off on mom's phone.

**Tests.** Kotlin unit tests; Python nodes against the Kotlin hub in the lab; on the tablet: box off, tablet becomes
hub, laptop follows, box back, hand back.

### 2. PixelBoard bridge

**What PixelBoard is** (checked 2026-12-25 on its repository, `github.com/Akshayykadam/PixelBoard`, GPL-3.0): not a
keyboard written from source but a **Morphe (ReVanced-family) patch bundle** applied to the user's own Gboard APK
(PixelBoard 1.4.2 is based on Gboard 18.8.3; `build.sh` takes the APK the user supplies; no root). So "one new file
plus a couple of hook calls" means **one extra Morphe patch** (Kotlin and Smali) with fingerprints on Gboard's
clipboard code.

**Why it removes Shizuku and wireless debugging:** since Android 10 only the app in front and the **default input
method** may read the clipboard. A keyboard is the default input method all the time, on any network, so it can read
copies without the helper (which needs wireless debugging, which needs Wi-Fi). To verify on One UI 8 in this part.

**Delivers.**
1. In clipsync (backend first): a bound service (AIDL) any keyboard can use: `onLocalCopy(item)`,
   `incomingItems()` (id, type, size, from, state: arriving, ready, failed) and `fetch(id)`. Only a keyboard the user
   approved may bind: package name plus signing-certificate fingerprint pinned on an approval screen.
2. The PixelBoard patch, in its own repo (`pixelboard-clipsync-patch`): hooks Gboard's "clip added" and "show clip
   list" code; sends local copies to the bridge; shows incoming items, with a **placeholder chip** for an item still
   arriving that turns into the item when it lands, or "didn't arrive".
3. A GitHub Action that, for every PixelBoard release, applies PixelBoard's patches plus ours with `patcher.jar` and
   fails loudly when a fingerprint stops matching. **We never publish a patched Gboard APK**, only the patch (same as
   PixelBoard's own route), because Gboard is Google's.
4. Fallback if the fingerprints break too often: the same bridge with a source keyboard (HeliBoard, GPL-3.0). Only if
   Harsh agrees (NEEDS_HARSH 3).

**Tests.** Bridge unit tests (approval, wrong signer refused, placeholder states). An instrumented test with a tiny
test keyboard in the emulator. The patch applied in CI to a Gboard APK in a private cache (never committed). Real phone:
copy in three apps with Wi-Fi off and mobile data on; an incoming 8 MB image shows the placeholder first.

### 3a. Graph backend

**Delivers.**
1. Android part 6 steps 1 to 4 (`status-protocol.md`): `status_sub` with the remembered roster, parse `status_roster`
   and `status_flow`, read `to`, the two switches per device and the pause, `to` on what it sends.
2. **Published rules** (new, wire v2 of the status feed): each device tells the hub its own `receive_from` offs and its
   pause; the hub adds to each roster entry what that device does about **you**: `listening: false` when it does not
   receive from you, `paused: true`. That is how "they'll also be able to know that this person is not listening".
3. **Group-wide flows** (new): today a device only sees its own flows (part 8 "only flows that involve the current
   device"). Harsh wants to see every packet, so members of a group get every pair's flow events (who, to whom, type,
   size, time; never content). Choice made here, with an off switch per group (NEEDS_HARSH 4 to confirm; undo: the
   switch, or drop the feature).
4. **Hub choice**: a device sets its own preference (`temp_rank`, `will_hub`) from the UI; a request to make another
   device the hub goes hub to that device, which stores it and re-announces (`coordination-v2.md` section 9).
5. **Split view**: devices last seen on another hub, or known but unreachable, show "not reachable, may be on another
   network" with last seen; when two hubs merge the feed sends one `hub` event.
6. Laptop daemon: the same additions on `subscribe` so 3c and Win11Clip can use them.

**Tests.** Python and Kotlin units; lab scenarios with three namespaces (block, unblock, split, heal, hub choice).

### 3b. Android app UI

**Delivers.** The app rebuilt in Compose on Material 3 Expressive (1.5.0), green brand:
* **Graph screen** (part 8 of `status-protocol.md`): hub in the centre with a slow halo (springs from
  `MaterialTheme.motionScheme`), devices on a ring, two lanes per spoke (send and receive), packets as dots
  that split at the hub, ripple on arrival, offline dashed with "last seen", "not listening to you" badge, no-hub
  dashed ring, amber "acting as hub" banner, reduce-motion fallbacks, never colour alone.
* **Device sheet:** send to / receive from switches (M3 switches), "make hub" (button group), last seen, kind.
* **Setup without a text box:** join with a code or QR (from easy-setup), hotspot and Tailscale steps as cards.
* **Undo / redo** on every switch and hub choice, following rule 4 of section 3.
* Colour mapping to record as decisions: send lane = `primary` (the green), receive lane = a custom yellow role
  harmonised to the scheme, "you" = a "you" label plus an outline in a custom blue role (decision 20 keeps blue for
  the current device), identity colours as six custom roles. The custom roles are a **deviation** (M3 has no such
  roles); the reason is decision 20.

**Tests.** Compose UI tests, screenshot tests in light and dark, TalkBack labels, reduce motion, 600 dp tablet layout;
a tablet run.

### 3c. Laptop UI

**Delivers.** `clipsync-graph`, a GTK 4 / libadwaita app in Python (PyGObject, which Ubuntu ships), reading the
control socket only (like Win11Clip). The same graph, switches and hub choice, the green as accent. GNOME's own
guidelines apply on the laptop; the M3 rule is for mobile apps. A text graph in `clipsync status --graph` for the
terminal, reused by Part 4.

**Tests.** View-model unit tests from recorded feeds; a run in a nested GNOME Shell with screenshots.

### 4. TUI for screenless boxes

**Delivers.** `clipsync setup --tui` over SSH: welcome, join with a code (QR in the terminal from `clipsync/qr.py`),
or start a new group; device list with approve and revoke; send and receive switches; hub state and the text graph;
`doctor` checks with fixes. Library: Textual if Debian trixie packages it for armv7 (check at the part's start), else
stdlib `curses`. Record the choice.

**Tests.** Snapshot tests of every screen; a full run in an armv7 Debian chroot (qemu-user) and once on the box as a
second instance on another port, never the live hub.

### 5. Memory growth

**Found already (2026-12-31):** B81, every member kept every received clip in its link's inbox; fixed on
`clipsync-p2p-research`. The soak still has to show whether anything else grows.

**Delivers.** A soak harness that runs the daemon, the hub and two members for hours in the lab and samples RSS,
`tracemalloc` top allocations and open descriptors every minute; the leak found and fixed; the same for the app on the
tablet (`dumpsys meminfo` over time). Measured last, with the QUIET file set (queue rule 11), load noted.

### 6. Windows (later)

A Windows clipboard backend for the Python daemon, then a UI. Not before Parts 1 to 4.

### Later, not in this plan's order (from `14-backlog.md`)

Hybrid direct or hub per device (backlog 1; researched, now Part 1b-d), laptop as the main hub while awake (3), hotspot roles and Bluetooth
pairing (4a to 4c), the catch-up log (4d), a smaller binary wire format that lifts the phone's 9 MB limit (6),
notification sync and file sync on the event channel, the KDE Connect replacement, the January installer.

## 6. NEEDS_HARSH (each blocks only its own part)

1. **Merge** PR #2 and `feat/easy-setup` (Part P). Everything else can start from `main` as it is, with more conflicts.
2. **Phone as hub on battery** (Part 1c): recommended "only while charging or above 50 %", never on mom's phone.
3. **PixelBoard route** (Part 2): the Morphe patch on his own Gboard 18.8.3 APK (recommended, his choice), with HeliBoard
   as a fallback only if the patch breaks too often. He supplies the Gboard APK; we never publish a patched APK.
4. **Group-wide flows** (Part 3a): every member sees who sent what type and size to whom (never content). Built on by
   default with an off switch; he can say no.
5. **Device runs:** real-device matrix (1b), tablet as hub (1c), PixelBoard on his phone (2), his look at the UI
   (3b, 3c), one run on the box (4).
6. **Direct or hub** (Part 1b-d): ~~yes or no to the rule~~ (yes, 2026-12-31 06:03; built the same day); still open:
   one read-only look at the box (CPU of `tailscaled` and the hub while a 2 MB clip passes) to confirm that the box,
   not the phones' Tailscale, is the slow part of today's path. The 2026-12-31 run's one try was refused
   (`Permission denied (publickey)`: this laptop's key is not on the box for root).

## 7. How to change this plan

Each part's run updates its row (state, link to the record). A part that changes order says why here, with the date.
