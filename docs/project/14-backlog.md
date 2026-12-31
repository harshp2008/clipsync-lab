# 14. Backlog (ideas and next steps, nothing here is built)

Written 2026-12-18 during the fix run (`docs/experiments/2026-12-18-fix-run.md`), from Harsh's
messages of 2026-12-18 03:42 to 04:04 IST. Each item keeps his reason. Nothing here is decided
in detail or built; each becomes its own run with its own record.

---

## 0. Design rule for everything below (Harsh, 2026-12-18 04:01 IST)

> "keep the technology that we're developing separate ... the hub syncing could be used more
> than just clip sync ... notification sync and other things. File sync as well ... the
> technology should be abstracted in a way such that it could be easily implemented for the
> projects."

* The mesh, hub and sync layer (`meshcore/` on the laptop and box, the matching wire code in the
  Android app) is its **own reusable library**. A future notification-sync or file-sync app must
  be able to use it without clipsync.
* It must not import or depend on anything clipboard-specific. Clipboard logic (types, PNG
  copies, echo rules, notices, Win11Clip) stays in `clipsync/` and the app's `clip/` code.
* Every item in sections 1 to 6 belongs in that layer, not in clipsync.
* Where today's code already breaks the rule (found 2026-12-18, not refactored yet):
  1. `meshcore` never imports `clipsync` (checked by test), so the **code** rule holds.
  2. Clipboard words are in the **wire format** and API of `meshcore`: the control messages
     `clip_held` and `clip_ack` (`meshcore/messages.py:26-27`), `clip_id` / `encode_clip_*`
     (`meshcore/delivery.py`), the `"clip"` field of hub flow events (`meshcore/hub.py:535`).
     Renaming them changes the wire, so every device must update at once.
  3. The model is "one latest value per key" (the hub stores the latest frame; `DeliveryTracker`
     follows one clip at a time). Right for a clipboard; notification and file sync need a queue
     or history of items. The library will need both modes.
  4. On Android the wire code lives inside the clipsync app (`wire/`, `net/HubClient.kt`), not in
     a separate module, and `SyncState` mixes wire state with clipboard echo rules
     (`isKeyboardRepost`, `isSameImage`).
  5. `meshcore/addressing.py:51` names clipsync in an error message (cosmetic).

## 1. Hybrid topology: direct or hub, per device

Harsh: "There is a difference between the number of devices in a network and the number of
devices available for you to copy or receive from."

* Each device has its own **share-to** and **receive-from** lists. The choice between sending
  directly and going through the hub is made from **those lists**, not from how many devices are
  on the network.
* Few targets: send directly (peer to peer). More: send to the hub, which fans out **in
  parallel** (one upload, many downloads).
* The hub still tracks **delivery status** for every clip, direct or not.
* Example: 6 devices on the network, but the phone shares only with the laptop: the phone sends
  to the laptop directly. The laptop shares with all 5 others: it sends once to the hub.

## 2. Hub failure must "just work"

Harsh: "we haven't tested a hub failure handover ... What happens when a hub dies, but then it
comes back later? ... this needs to be robust so that no matter what, it just works."

Tests to build (only simulated so far):
* The hub dies mid-transfer and stays dead: another device takes over, nothing is lost or sent
  twice.
* The hub comes back later: one hub again, no split brain, the newest clip wins.
* A planned handover (failover) with real devices, not only in the simulator.

## 3. Laptop as main hub while it is awake

* The laptop is much faster than the box. Use it as the hub when it is awake, the box when it
  sleeps. Depends on section 2 being solid.

## 4. No-network mode (Harsh's plane example)

Harsh: 2 or 3 devices on a plane, no Wi-Fi, no mobile data; "they need to coordinate with each
other ... seamless and robust".

### 4a. Hotspot and roles
* One device hosts a hotspot; the others join it. Devices decide together **who hosts the
  Wi-Fi** and **who is the hub** (same device or separate).

### 4b. Bluetooth LE for finding and pairing only (Harsh, 03:54 IST)
* Bluetooth is for **announcing, discovery and pairing**, not for data.
* Devices announce and swap **public keys** only. The hotspot name and password then travel over
  that secure channel, so nothing secret is broadcast. Data goes over Wi-Fi or the hotspot.

### 4c. Hotspot details handed out while online (Harsh, 03:56 IST)
* While devices are online, the hub gives each **trusted** device the hotspot details it will
  need when the network drops. Offline, Bluetooth only has to spot which **known** devices are
  nearby (plus pair new ones).
* Harsh asked "I don't know how secure that is". Security notes:
  1. Use **one clipsync group hotspot password**, never each device's own Wi-Fi password.
  2. The hub sends it **encrypted to each device's public key**.
  3. Each device keeps it in the **OS keystore** (Android Keystore, libsecret on Linux).
  4. **Removing a device changes the password** and pushes the new one to the remaining
     devices, so a lost device stops working.

### 4d. Catching up devices that were offline (Harsh, 03:58 IST)
Harsh: a device that was offline when the password changed after a removal must be caught up
when it wakes ("here's the password, here's this, here's that"), and a secondary hub must also
know which offline devices still need updates.

Design note:
1. Group state (members, revocations, hotspot password) is a **versioned log copied to every
   trusted device**, not only the hub. A backup hub, or any peer, already has it.
2. A device coming back says the last version it saw. Whoever answers sends the newer entries,
   **encrypted to that device's public key**, and **never to a removed device**.
3. A device that missed a password change can still catch up over the internet path or over
   Bluetooth with its known key. Only its hotspot join fails until then.

Tests to plan:
* A device that was offline during a removal.
* A hub that changed while the device was away.
* Two hubs that each made changes (merge of the log).

### 4e. Trust model
* **In or out**, one level: "Do I know you or do I not know you?" A joined device can read the
  clipboard anyway, so finer levels add little.
* Joining needs an **approval prompt**, like the MCP gateway's device/session approval (the case
  study to copy). **Revoking** must be easy.
* Open question: limited or temporary devices (Harsh leans to in/out only).

## 5. Bluetooth as a slower secondary data transport (ON HOLD)

* Same architecture, Bluetooth as a fallback data path when there is no Wi-Fi at all. Harsh:
  "Bluetooth thing I'll hold on."

## 6. Smaller wire format

* Today a frame is about **1.78x** the image (inner base64, Fernet's own base64, JSON). Sending
  the encrypted bytes in a binary frame would make it about 1.0x and lift the phone's 9 MB limit
  (OkHttp refuses one message over 16 MiB). All devices must update at once.

## 7. Win11Clip integration (Win11Clip repo, after the fix run)

* Its own step in the Win11Clip repo: a **loading tile** while an image is on its way, and a
  **failure signal**; later, which device an item came from.
* Win11Clip reads a **small local status feed** from clipsync (the existing `clipsync subscribe`
  stream), never clipsync internals, so each app keeps working without the other.
* **Designed 2026-12-25:** `docs/design/incoming-status-feed.md` (wire frames, local `incoming`
  events, states, restart rules, link and unlink, test plan). **Built 2026-12-30** on
  `feat/incoming-signal` (record `docs/experiments/2026-12-30-incoming-signal.md`). **Brought onto
  `main` 2026-12-31** on `clipsync-incoming-status` with the reader `clipsync incoming` and the live
  check (record `docs/experiments/2026-12-31-incoming-status.md`). Left: send the announce before the
  node encrypts (50 to 115 ms earlier for a 6 MB image); byte progress (v2); B86 (a copy lost when a
  synced clip is written within one poll of it: read the clipboard once more just before writing an
  incoming clip, and keep the local copy if it changed).
* Also Win11Clip's own B59: it keeps every image as PNG base64 in memory and in one JSON file
  (crashed at 863 MB). The fix run's 12.6 MP cap on the PNG copy only limits what clipsync
  offers; noisy photos can still give large PNGs.

## 8. PixelBoard keyboard as an optional clipboard source

Harsh: PixelBoard is an open-source copy of Gboard (unlocks Rambler on any phone); upstream
updates about every 2 days, so additions must be very light.

* Removes the need for Shizuku, the helper and wireless debugging on Android.
* clipsync publishes a small **bridge** (a bound service or AIDL interface in the clipsync app)
  that any keyboard can implement.
* The PixelBoard patch is **one new file plus a couple of hook calls** in its clipboard manager:
  send local copies to the bridge, insert incoming clips. No changes to its core code.
* The patch lives as a branch **rebased onto each upstream release** by a script or GitHub
  Action, built automatically; it flags a conflict only when a hook moves.

## 9. Paste checks that need Harsh

* Samsung Keyboard clipboard history: does a synced image show and paste?
* A PNG-only app on the phone: does it get the PNG?

## 10. The review's nice-to-haves (N1 to N7)

See `docs/experiments/2026-12-18-image-sync-review.md`, section "Nice to have".
