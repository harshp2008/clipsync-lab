# 02. Architecture

## 1. The layers

```
 apps:     clipsync (clipboard)      notifications, settings sync, files (later)
              | state channel            | event channel
 -----------------------------------------------------------------------------
 meshcore: channels API | E2E encryption | routing | hub election + ordering
           roster/hello | transport + discovery | [optional: naming service] [optional: panel]
 -----------------------------------------------------------------------------
 links:    tailnet (Tailscale) | LAN (UDP beacons / last known IP) | hotspot | any IP link
```

**Dependency rule (enforced by a test):** `meshcore/` never imports `clipsync/` (or any app).
Apps import meshcore. meshcore never looks inside a payload. Only `hub.py` and `link.py`
may import `websockets`; only `crypto.py` may import `cryptography` (lazily); every other
meshcore file is standard-library only.

## 2. Deployment picture

```
 home LAN 192.168.1.0/24 (+ tailnet when away)           travel: phone hotspot, no internet
 +-----------------------------+                         +-----------------------------+
 | rk3188-box  (role = relay)  |  preferred hub          | laptop (member, will_hub)   |
 | system user clipsync        |  serves groups:         | becomes hub automatically   |
 | TCP 48765 on LAN + tailnet  |   - harsh  (token A)    | phone (member, will_hub=no) |
 | UDP 48766 discovery         |   - mom    (token B)    | found via UDP beacons       |
 | holds NO group keys         |  never decrypts         +-----------------------------+
 +--------------+--------------+
         ws:// (WireGuard-wrapped over Tailscale; payload always Fernet end to end)
   +-------------+------------------+---------------------+
 laptop (harsh)  old laptop (harsh)  phone A55 (harsh)    mom laptop / mom phone (group "mom")
 xclip backend   xclip/wl backend    Kotlin app:          (own token + key)
 member          member              service + Shizuku
 will_hub=true   will_hub=true       helper, will_hub=false
```

* **One protocol:** the meshcore WebSocket hub protocol with a bearer token per group and a
  Fernet key per group that the hub never sees. The clipboard is one state channel keyed
  `clipboard`.
* **The phone is "just another member"** that never volunteers as hub and never opens a
  listening port (today).
* **TV box:** not deployed yet (needs Harsh's yes to apt-install `python3-websockets` and
  `python3-cryptography` and add a `clipsync` system user; see `10`).

## 3. Components (code map)

### 3.1 `meshcore/` (about 4.3k lines Python, generic networking)

| Module | Job |
|---|---|
| `config.py` | `MeshConfig`, `PeerConfig`, `GroupConfig`, `RelayConfig`; strict validation; stdlib only |
| `coordination.py` | Sort key, hub pick/probe, debounce tracker, HLC clock, `StateVersion`/`StateRegister`; pure logic |
| `messages.py` | `Hello`, roster, leaving, state frame codec (`STATE_MAGIC`), data envelope |
| `election.py` | Drives probing of the preferred relay and peers, debounce, `on_hub_changed` |
| `delivery.py` | Delivery acks v1: messages and the retry state of the latest own clip; stdlib only (`docs/design/delivery-acks.md`) |
| `hub.py` | `HubServer`: per-group forwarder, token to group mapping, state register per group, snapshots on `state_sync`, author check, skew check |
| `link.py` | `Link`: client side, reconnect loop, hello after every connect, `on_connected`, `probe_hub` |
| `node.py` | `Node` facade: roles member/relay, hub or client, publish/publish_state/on_state, security gate |
| `addressing.py` | `Address`, `ordered_addresses`, `LastGoodStore` (remembers last working host:port per peer) |
| `discovery.py` | UDP beacons (HMAC-authenticated), expiry, `create_udp_socket` |
| `crypto.py` | `GroupCipher` (Fernet), P-256 keys, sealed boxes, HKDF; lazy import of `cryptography` |
| `pairing.py` | Joining with a code: both sides of the exchange, message by message (2026-12-24, `docs/design/easy-setup.md`) |
| `rendezvous.py` | The hub's `/pair` meeting point for a device that has no token yet |
| `enroll.py` | The new device's side over the network: find a hub, wait for the approval, catch up on a new key |
| `members.py` | The group's signed device list, this device's two long-term keys, the group's current token and key |
| `membership.py` | The list on a running node: follow it, add, remove, change to a new key |

### 3.2 `clipsync/` (the clipboard app, about 4.2k lines Python)

| Module | Job |
|---|---|
| `protocol.py` | Frame format, validation of untrusted frames, content hash |
| `engine.py` | `SyncEngine`: reads local clipboard, sends, applies remote, echo/dup/stale rules, outbox |
| `clipboard.py` | Backends: `FakeClipboard`, `WlClipboardBackend` (wl-paste/wl-copy), xclip backend, `FileClipboardBackend` (tests only), auto-selection, large-image write via `wl-copy` |
| `imagefit.py` | Shrinks images over 6,000,000 bytes (PNG first, then JPEG falling quality, then smaller); needs Pillow |
| `state_transport.py` | `MeshStateTransport`: engine to meshcore state channel adapter |
| `transport.py` | `Transport` interface, in-memory and file fakes, `FrameTooLarge` |
| `config.py` | TOML loader for the daemon, includes group, relay, peers, discovery, mesh tuning |
| `daemon.py` | `ClipboardDaemon` loop, backoff, signals, `clipsync` CLI (relay role is the same command) |
| `setup.py`, `qr.py` | `clipsync join`, `approve`, `devices`, `revoke`, `setup`, `doctor`; the QR code in the terminal (2026-12-24) |
| `crypto.py`, `relay_*.py`, `peer.py`, `mesh_transport.py` | **Legacy** single-relay path and old event adapter, kept until the Android client is proven, then deleted (B6) |

### 3.3 `android/` (Kotlin, built, run on one phone)

See `05-android.md` for the full picture. Parts: `wire/` (Fernet, frames, versions, loop prevention), `clip/`
(blob, image fit/codec, item picking), `net/HubClient.kt` (stub hub client), `mesh/` (joining and the device
list, the Kotlin side of `meshcore/pairing.py` and `members.py`; no clipboard code), `JoinActivity`, `helper/`
(Shizuku user service and shell-identity URI reads), `SyncService` (foreground service, boot
receiver), `Tiles` (Send/Get), `Clipboard`, `ConfigStore`, `MainActivity`, debug-only
`DebugClipActivity` and `DebugConfigActivity`.

### 3.4 Other

* `clipsync/control.py` (control socket and the `ignore-next` / `send` client, stdlib only) and
  `clipsync/cli.py` (light entry point), added on `feat/recopy-dedupe` (`11` section 7).
* `scripts/`: `gen_secrets.py` (token + key), `smoke_two_processes.py` (real-process smoke),
  `lan_check.py` (hand test for discovery), `android_interop_check.py`,
  `gen_wire_vectors.py`, `phone_configure.py`.
* `deploy/`: `clipsync-relay.service`, `clipsync-member.service` (written, only `systemd-analyze verify` run, never run under systemd).
* `examples/`: `relay.toml`, `member-laptop.toml`, `member-phone-placeholder.toml`, two-groups note.
* `tests/`: about 556 Python tests plus Kotlin unit tests and a cross-language wire vector file `tests/vectors/clipsync_wire_v1.json`.

## 4. Roles inside a group

| Role | Runs | Is member? | Has key? | Can be elected hub? |
|---|---|---|---|---|
| member | clipboard + node, listens on a port | yes | yes | yes if `will_hub=true` |
| relay | hub only, serves one or more groups | no | **never** | is the preferred hub |
| Android member | service + helper | yes | yes | no (`will_hub=false`), no listener |

## 5. Wire protocol (summary; exact bytes in `docs/design/android-wire-format.md`)

* Transport: WebSocket `ws://host:48765/`, header `Authorization: Bearer <group token>`.
  Unknown token gets HTTP 403. A hello with the wrong `group_id` is closed with 1008.
  Max message 11,193,004 bytes (1009 above that). No TLS (see B4).
* **Text frames = control:** `hello`, `roster`, `leaving`, `state_sync`; opt-in: `status_sub`/`status_roster`/`status_flow`, `ack_sub`/`ack_ready`/`clip_held`/`clip_ack`.
  Hello: `{device_id, group_id?, name, perm?, temp_rank?, will_hub}`.
* **Joining and the device list (2026-12-24, additive; old builds ignore them):** `pair_*` and `group_*` control
  messages, and two paths that need no token: `/pair` (join with a code) and `/group` (get the new key after a
  removal, by signature). Exact steps: `docs/design/easy-setup.md`.
* **Binary frames = data.** State frame:
  `00 6D 63 32 73 00 | u32be header_len | header JSON {v:1,key,hlc:[wall_ms,counter],author} | Fernet token`.
  Header is clear so the hub can compare versions without the key. Old event frames start with `\0mc2d\0` and are ignored by new clients.
* **Plaintext inside the Fernet token** (clipsync frame): JSON
  `{content_hash, created_at, id, origin, payload, seq, v:1}`. Payload is text
  (`text/plain|html|uri-list`) or image (`png|jpeg|webp|gif`, base64). `content_hash` =
  SHA-256 of `"clipsync/1\0" + kind + "\0" + mime + "\0" + body`.
* **Versions:** total order `(wall_ms, counter, author)`; the greatest wins. A publish uses
  `max(now_ms, last_wall)`, counter rule as in HLC. Frames more than **300 s ahead** of the
  receiver's clock are rejected (per frame, never a ban).
* **Limits:** text 1,000,000 bytes; image protocol limit 8 MiB; through the mesh about 6.29 MB, so
  both apps shrink above **6,000,000 bytes**; state value 8 MiB; max 16 keys per group (only `clipboard` is used).
* **Encryption:** Fernet; `e2e_key` is the Fernet key (32 bytes url-safe base64). The hub
  never has it. A node refuses to start on a non-loopback address without a key unless
  `allow_insecure=true`.
* **Discovery beacon (UDP 48766, multicast 239.255.76.67):**
  `{v,group,device_id,port,ts,mac}`, mac = HMAC-SHA256 with the token, 30 s replay window.

## 6. The state channel in one page

* The clipboard is **one value** per group, not a stream. Newer version wins everywhere.
* `publish_state` is local-first: it writes the node's own register, then tries to send. It
  never blocks and never fails because the node is offline. **The register is the outbox.**
* On **every** connection the client sends `hello` then `state_sync`; the hub replies with its
  stored value; the client pushes its own latest value. Duplicates are harmless because only
  versions are compared.
* The hub keeps one ciphertext per key per group **in memory only**. A hub restart empties it;
  members re-push on attach and everyone converges. If everyone restarts, each daemon's first
  poll re-seeds from its own local clipboard.
* The hub rejects a frame whose `author` differs from the sender's hello id.
* Applying a received state never mints a version and never re-publishes (no echo loops).
* Details and the 14 frozen acceptance tests (S1 to S14): `docs/design/meshcore-state.md`.

## 7. Security model

* **Group = account.** No passwords or user accounts. A group is `(group_id, token, e2e_key)`.
* **Hub operator sees:** group ids, device ids, roster, state key names, authors, versions,
  ciphertext sizes, timing. Never payloads.
* **Token crosses `ws://` in cleartext** (B4). Someone sniffing the LAN could join the hub and see metadata
  or spam, but cannot read or forge clips. Planned fix: challenge-response (`HMAC(token, nonce)`),
  no certificates. Until then use a tailnet or trusted LAN only.
* **Joining (2026-12-24):** the new device shows a one-time code (10 minutes, 5 tries), a device of the group types
  it; the token and key travel sealed to the new device. Not a PAKE: see the limits in `docs/design/easy-setup.md`.
* **Revocation (2026-12-24):** `clipsync revoke DEVICE` removes the device from the signed list and gives every other
  listed device a new token and key. What the device already received stays on it. A device on an old build is not in
  the list and must join again after a revoke.
* **Wrong-key member:** can publish ciphertext the hub cannot validate; honest members drop it
  (`dropped_undecryptable`). Documented limitation.
* **Android:** token and key wrapped with the Android Keystore, backups off, setup screen blocks
  screenshots; clip content is never logged.
* **No secret filtering** on any device: whatever is copied is synced, passwords included.
* **Helper process** (shell uid) only reads and forwards; no network, no keys.
