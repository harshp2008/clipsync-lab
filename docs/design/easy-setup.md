# Easy setup: join, approve, device list, revoke

Written 2026-12-24, before the code. Status of each part: see the last section.
Sources: [`../project/12-sources-and-provenance.md`](../project/12-sources-and-provenance.md), section 4e.

**Goal.** Adding a device is one step: one command (or one tap) on the new device and one approval on a
device that is already in the group. Nobody copies a key, a token or a config file.

```
new device                                   any device of the group
$ clipsync join                              $ clipsync approve K7QX-M2PA
  Code: K7QX-M2PA  (10 minutes)                Let "old-laptop" (laptop) join family-a? [y/N] y
  waiting for approval ...                     old-laptop is in the group.
  Joined family-a. Sync is running.
```

## 1. What comparable tools do

| Tool | How a device is added | What it gets right | What we take |
| --- | --- | --- | --- |
| KDE Connect | Both sides hold a certificate; pairing shows a short key made from both public keys, to compare | Per-device keys; the user sees who asks | An own key pair per device |
| Syncthing | Device IDs are certificate hashes; an "introducer" passes its device list on, removals included | One approval is enough for the whole cluster | The device list travels to every device |
| Tailscale | Login or a one-off auth key; optional "device approval" by an admin | One command on a headless box; an approval step on a trusted device | One command plus one approval |
| Magic Wormhole | A short one-time code feeds SPAKE2; one guess per code | A short code is enough because it cannot be guessed offline | One-time code, few tries, both sides prove the code |
| Signal, WhatsApp | The new device shows a QR code, the phone scans it | No typing. But attackers send victims a QR code that links the attacker's device (Google, 2025-02-19) | The approver always sees the device's name and must confirm |
| LocalSend | Multicast discovery, certificate fingerprint, optional PIN | Works with no server on a LAN | LAN discovery as one way to find each other |
| Harsh's MCP gateway | `pair` prints an 8-character code, 10 minutes, one use, 5 wrong tries | Alphabet with no look-alikes; the approval prompt | Code format, limits, the approval idea |

## 2. Decisions

| # | Question | Pick | Undo |
| --- | --- | --- | --- |
| E1 | Who shows the code | The new device. The trusted device types or scans it. One direction only, so there is one protocol to check | Add an invite direction with the same key schedule |
| E2 | Key exchange | Ephemeral P-256 ECDH, authenticated by the code (section 3) | `alg` in every message: a real PAKE can be added beside it |
| E3 | Rendezvous | Every hub of the new build brokers on the path `/pair`: the box, or any member's own server | Remove the path; nothing else uses it |
| E4 | Finding a hub | `--hub`, else the Tailscale peers of this device, else existing LAN beacons. No new UDP message | - |
| E5 | Device list | A signed, append-only log. It is also the catch-up log for devices that were offline | Delete `members.*.json`: back to the shared token only |
| E6 | Revoke | Removes the device and replaces the group token and the e2e key. The new ones are sealed to each remaining device | - |
| E7 | Old builds | Keep working with their manual config until the first revoke. New messages are new control types, which old builds ignore | - |
| E8 | Applying a new key | The node saves it, closes its connections and opens them again with the new one (about a second, the program keeps running). The first plan, re-executing the daemon, was dropped: this works for any app on meshcore | - |
| E9 | Setup | `scripts/install.sh`, then `clipsync join` or `clipsync setup`. `clipsync doctor` explains problems | The manual config stays supported |
| E10 | Finding a hub from the app | The person types the hub's address, once. The app cannot read the Tailscale app's device list, and hubs listen on the tailnet, so a LAN search would rarely find one | Add a finder in `JoinActivity` |

## 3. The pairing exchange ("meshcore pair 1")

J is the new device, A the approving one, H the hub in between. H is not trusted.

The code has 8 characters from an alphabet of 31 without look-alikes (39.6 bits). It is made on J, shown
only on J's screen, valid for 10 minutes, for one join, and burnt after 5 wrong tries.

| Step | Message | Content |
| --- | --- | --- |
| 1 | J to H `pair_open` | room id, J's one-time public key, `info`: proposed id, name, kind, role, addresses, J's two long-term public keys |
| 2 | H to members `pair_waiting` | who is waiting: room, key, `info`. No code |
| 3 | A to J `accept` | A's one-time public key, `mac_a` |
| 4 | J to A `confirm` | `mac_j`, J's signature over the transcript. Or `reject` with the tries left |
| 5 | A to J `grant` | sealed: group id, token, e2e key, J's final id, the device log (J is in it already), hub addresses |
| 6 | J to A `done` | J has saved it |

```
T    = SHA-256( lp("meshcore-pair-1") lp(room) lp(pkJ) lp(pkA) lp(info) )      lp = 4-byte length + bytes
S    = PBKDF2-HMAC-SHA256(code, salt = T, 600 000 rounds)
K_x  = HKDF-SHA256( ECDH(J, A) || S, salt = T, info = "meshcore-pair-1 " + x )   x: mac-a, mac-j, seal-j
mac  = HMAC-SHA256(K_mac-x, T)         grant = AES-256-GCM(K_seal-j, aad = T)
```

What this gives, and what it does not:

- Someone who only listens learns nothing about the keys: that needs breaking ECDH, code or no code.
- A new device joins only if a person types its code, and A sees its name first. A wrong or replayed code
  fails, because the transcript contains both one-time keys and the room.
- J checks A before it accepts anything, so J cannot be pulled into a stranger's group.
- **It is not a PAKE.** A hub that actively sits in the middle gets one `mac_a` and can test codes against it
  offline. It has the 30 s that A waits. At 600 000 rounds each and 2^39.6 codes that is about 5e17
  SHA-256 rounds in 30 s, and a code that is cracked later opens nothing (one-time keys). With the QR code
  the gap is closed: it carries a hash of J's one-time key, which A checks.
- SPAKE2 was considered. `cryptography` has none, `python3-spake2` would be a third dependency, and writing
  one by hand in Python breaks the "no home-made crypto" rule. The app's SPAKE2 is only for adb pairing.
- A relay (`clipsync join --relay`) gets the token but never the e2e key.

P-256 and not X25519: Android has X25519 key agreement only from API 33, the app supports API 29.

## 4. The device log

One log per group, held by every device and by the hub (`meshcore/members.py`; the node's part is
`meshcore/membership.py`). Each entry is signed and names the hash of the entry before it.

| Entry | Content |
| --- | --- |
| `create` | the first device, SHA-256 of the group token. Beside it a proof that the writer holds the e2e key |
| `add` | the new device |
| `remove` | the id, SHA-256 of the new token, and for each remaining device `{token, e2e key}` sealed to its key |

A device record is `id, name, kind, role, sign key, box key, addrs, will_hub`. Relays are not listed: they
have no say, and the hub needs only the hash of the token. Entries travel as the base64 of the exact JSON
bytes plus an ECDSA P-256 signature, so no canonical form is needed.

- An entry counts only if its number is the last one plus 1, its `prev` matches, and its signer is in the
  group at that point. So the hub cannot add devices or hand out a key of its own.
- A device without a log accepts a first one only with the proof of the e2e key, which the hub does not have.
- The hub lets in whoever holds the token whose SHA-256 is newest in the log. It needs no new secret.
- With an empty log a hub accepts a log that contains the hash of its own configured token.
- Two devices that change the list at the same time: the hub takes the first and sends it to the second,
  which redoes its change on top.
- Two logs that grew apart (two hubs that did not meet): the member goes over to the hub's log, unless a
  device was removed on its own side or the tokens differ. A device missing there asks to be added again.
- A token changed by hand in the config wins: the old log and its key are put aside (`*.old`).

| Message | From, to | Content |
| --- | --- | --- |
| `group_sub` | member to hub | I know logs; my newest entry is `head` |
| `group_head` | hub to member | the hub has the same log, or none |
| `group_log` | both ways | the whole log (at most 500 entries) |
| `group_hello` | member to hub to members | a device with a manual config asks to be listed, with a proof of the e2e key |

They mention no clipboard. The first device of a new build that meets an empty hub starts the log.

**Offline during a change.** The device comes back with the old token and gets 403. It then opens the path
`/group`, signs the hub's random challenge with its own key, and receives the log. If it carries a key for
the device, it goes on with that. If the device was removed, it gets the log only up to its removal, says so
and stops. The same path takes a longer log from a device, for a hub that was off during the change.

**Devices with a manual config** list themselves with `group_hello` as soon as they run a new build; nobody
has to do anything. Old builds cannot: `clipsync devices` shows them as "manual config". A revoke names
them first, because they will be cut off and need `clipsync join`. An old build can be revoked too: then
only the key changes, which shuts it out all the same.

**When revoke is refused.** If the hub is an old build (it would keep letting the old token in), and if the
group has a relay that is not reachable now (it would not learn of the change).

**What revoke cannot do.** It does not erase what the device already received, and an offline device that
has not caught up yet keeps the old key until it does. A relay cannot be revoked: it never had the key;
stop its service.

**Joining again.** `clipsync join --again` keeps the old config aside (`*.old-<time>`) and joins with a new
code. The device keeps its id, because its signing key is the same.

## 5. Files

In the state directory (`~/.local/state/meshcore`), all mode 0600:

| File | Content |
| --- | --- |
| `identity.json` | this device's two private keys |
| `group.<id>.json` | token and e2e key of the last change; they win over the config's |
| `members.<id>.json` | the log (no secrets) |

Written by `clipsync join`, all mode 0600: `~/.config/clipsync/config.toml` (no secret; `mesh = true`, the ids,
the relay and peers from the grant, `will_hub = false`, `bind = "127.0.0.1"`), and next to it `config.token`
and `config.key`. A relay's config holds the group token, as before, and never the key.

## 6. Setup by device type

| Device | New device | Approve on any device of the group |
| --- | --- | --- |
| Laptop | `scripts/install.sh` | `clipsync approve CODE` |
| Headless relay | `scripts/install.sh --relay` | the same |
| Phone, tablet | app, "Join a group", type the hub's address | the same |
| First device of all | `clipsync setup --new-group NAME` | - |

`install.sh` installs what is missing (apt with sudo, a venv for the Python packages), then runs
`clipsync join`, which writes the config and installs the systemd unit. It can run again without harm and
has `--dry-run`. `clipsync doctor` prints each problem with its fix.

## 7. Bluetooth seam (not built)

`meshcore/enroll.py` takes a list of candidate addresses from "finders" (Tailscale peers, LAN beacons, the
`--hub` option). A Bluetooth finder would be one more function that yields addresses. The exchange needs only
a channel that carries small messages, so it could also run over Bluetooth itself.

## 8. Limits and later work

- A real PAKE behind `alg`.
- An invite direction (code made on the trusted device) for a new device nobody is sitting at.
- In the app: approving or removing another device, and a camera scanner. A laptop of the group does it.
- A tile used while background sync is off does not fetch a new group key; turning sync on does.
- A joined laptop does not become the hub (`will_hub = false`, listening on loopback): safe by default, but
  it does not take over when the box is off. To let it: `clipsync join --bind <its Tailscale address>` and
  `will_hub = true` in the config.
- Merging two logs with a removal on each side. The devices then stay on their own log, and the warning is
  in the daemon's log.
- The token still travels in clear over `ws://` on a LAN without Tailscale (B4).
