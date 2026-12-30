# Target architecture, gap analysis and roadmap

Written 2026-12-04 on `diag/clipsync-audit-2026-12-04` (base `main` 475b700). Evidence for
every "current state" claim is in `docs/experiments/2026-12-04-audit-and-plan.md`.
Android specifics: `docs/research/android-seamless-clipboard.md`.

## 1. Requirements (from Harsh, condensed)

1. Copy on one device, it shows up on the others. No notification, share sheet or
   button. Both directions, phone ↔ laptop.
2. Text and images now; files and contacts later. Android + Linux (Windows maybe later).
3. Hub = the always-on TV box. Hub off → another device takes over automatically; box
   back → hub moves back.
4. Works with no internet (flight, airport, phone hotspot).
5. Mom has her own group (her laptop + phone) on the same hub; each person configures
   only their own devices.
6. End-to-end encrypted. Installer auto-installs every dependency.

## 2. Target architecture

```
 home LAN 192.168.1.0/24 (+ tailnet when away)          travel: phone hotspot, no internet
 ┌─────────────────────────────┐                        ┌──────────────────────────────┐
 │ rk3188-box  (role = relay)  │  preferred hub          │ laptop (member, will_hub)    │
 │ user: clipsync (no root)    │  serve_groups:          │ becomes hub automatically    │
 │ TCP 48765 on LAN + tailnet  │   - harsh  (token A)    │ phone (member, will_hub=no)  │
 │ UDP 48766 discovery         │   - mom    (token B)    │ found via UDP beacons        │
 │ holds NO group keys         │  never decrypts         └──────────────────────────────┘
 └──────────────┬──────────────┘
        ws://  (WireGuard-wrapped when over Tailscale; payload always Fernet E2E)
   ┌────────────┼──────────────────────┬──────────────────────┐
 laptop (harsh)  old laptop (harsh)    phone A55 (harsh)     mom laptop / mom phone
 xclip backend   xclip/wl backend       Kotlin app:           (group "mom")
 member,         member                 FGS + Shizuku helper
 will_hub=true                          will_hub=false
```

* **One protocol, the existing meshcore one.** WebSocket hub, per-group bearer token,
  per-group Fernet key that the hub never sees, last-writer-wins state channel keyed
  `clipboard` (already on `main`). The phone is "just another member" that never
  volunteers to be hub (`will_hub = false`) and never binds a listener.
* **Hub election (exists):** each member probes the configured `relay` (box) first every
  heartbeat; if it answers, it is the hub (so **failback** to the box is automatic within
  heartbeat + debounce ≈ 10–40 s); otherwise the first reachable device in the
  deterministic order (`perm`, `temp_rank`, id) that is willing becomes hub.
* **Offline:** at home with the internet down, LAN addresses keep working. On a phone
  hotspot the box is unreachable; the laptop becomes hub and the phone finds it by UDP
  beacon (discovery must be turned on for that profile). Tailscale is a bonus path
  when away from home, never a requirement.
* **Groups:** the box runs one relay process with two `serve_groups` entries (harsh,
  mom). Each group has its own token (hub admission) and its own E2E key (only on that
  family's devices). Each person's devices only list their own peers.
* **Security decision (mine, flagged in decisions as FYI):** no TLS. Content is already
  E2E with Fernet (AES-CBC + HMAC), and over Tailscale the link is WireGuard. The real
  weakness of H15 is that the **bearer token crosses `ws://` in cleartext**, so anyone on
  the same LAN who sniffs it can join the hub: they still cannot read or forge clips
  (no E2E key) but can see metadata and spam/DoS. Fix: replace the bearer header with a
  challenge-response (hub sends nonce, member answers `HMAC(token, nonce)`). Same
  config, no certificates, no CA, works offline. TLS with self-signed pinning stays an
  option if ever exposed beyond LAN/tailnet (it should not be).
* **Ports:** move the defaults off 8765/8766. 127.0.0.1:8765 is taken by `mcpproxyd` on
  **both** the laptop and the box, and Tailscale serve owns TCP 8766 (and 443) on the
  box's tailnet address. Proposal: TCP **48765** (hub), UDP **48766** (discovery). Plus a
  startup preflight that names the process holding the port.
* **Installer:** `install.sh` per device kind. Laptop: `python3 -m venv` +
  pinned `websockets==15.0.1`, `cryptography` wheels, `xclip` via apt if missing
  (with a clear sudo prompt), systemd **user** unit. Box: apt `python3-websockets`
  (15.0.1) + `python3-cryptography` (43.0.0) (both exist for armhf in trixie, verified),
  dedicated `clipsync` system user, system unit with `User=clipsync`, hardening
  (`NoNewPrivileges`, `ProtectSystem=strict`, `MemoryMax=128M`). Android: APK + the
  one-time ADB/Shizuku steps printed by the installer.

## 3. Gap analysis (current `main` vs requirements)

| Requirement | Current state | Gap | Size |
|---|---|---|---|
| Laptop clipboard read/write | Done: xclip auto-selected on GNOME Wayland, owner-verified 2026-10-30 (H31) | None for text; image via xclip untested on real desktop | S |
| Hub on TV box | Relay role + `serve_groups` done in code and tests | **Breaks on the box's libraries**: code uses pre-14 websockets API (`extra_headers=`, `process_request(path, headers)`); Debian trixie ships 15.0.1 → every network test fails under 3.13 + ws 15.0.1 (verified, see run record). Port 8765 taken by the gateway. Nothing installed. | M |
| Auto failover + failback | Done in code (preferred relay probed each heartbeat; deterministic order) and loopback smoke (`FAILOVER-OK` 1.76 s, 0 retries) | Never run across real machines (H21/H29) | S (test) |
| No lost copy during attach/handover (H24) | **Fixed in code**: LWW + HLC state channel merged (644e6e6) and wired into the daemon (`MeshStateTransport`); smoke shows `TEXT-RETRY 0`, `FAILOVER-RETRY 0` | Real-device validation (H29). The relay's register is memory-only: if the box restarts, the latest value comes back from the first member that re-attaches (by design) | S (test) |
| Offline / hotspot | LAN addressing + UDP discovery done (off by default) | Hotspot/broadcast never tested on hardware (H21); phone side missing | S (test) |
| Mom's separate group on shared hub | Done in code/tests (groups, isolated registers) | Example config only; no install | S |
| E2E encryption | Done (meshcore Fernet per group; hub never sees key; non-loopback bind refuses without `e2e_key`) | Duplicate crypto stacks (`clipsync/crypto.py` legacy codec vs `meshcore/crypto.py`) | S |
| Transport security (H15) | Bearer token in cleartext over `ws://` | Challenge-response auth (above) | M |
| Installer with auto deps | None (`pip install -e .` by hand; units written, never installed) | Installer per device kind; port preflight; version pinning | M |
| Android client | **Missing.** `docs/archive/android-side.md` is UNTESTED and predates meshcore | Kotlin app: meshcore client, Fernet, state channel, FGS; Shizuku helper for phone→laptop | L |
| Images | Protocol supports png/jpeg/webp/gif up to 8 MiB raw (~6 MiB through mesh); laptop daemon handles them | Android image read (URI) and write (FileProvider); real-desktop image test | M |
| Files, contacts | Missing | Later: files need chunking (not the 8 MiB state frame); contacts = vCard text, small | L |
| Windows | Missing | Later: clipboard backend + service wrapper; protocol is portable | M |

### Dead / duplicated code (verified with Gortex usages + reading)

* Legacy single-relay path: `clipsync/relay_server.py` (37-line shim over `HubServer`,
  loopback-only), `clipsync/relay_transport.py` (shim over `Link`), `clipsync/relay_cli.py`,
  `clipsync/peer.py`, `clipsync/daemon.build_transport` and `build_codec`. Only used when
  a config has no `peers`, no `relay` and role ≠ relay (`DaemonConfig.uses_meshcore`), and
  by tests. Keep until the Android client exists, then delete the legacy branch together
  with ~40 legacy tests.
* `clipsync/mesh_transport.py::NodeTransport` (event channel) is superseded by
  `state_transport.MeshStateTransport` in the daemon; only two tests use it.
* Two Fernet wrappers (`clipsync/crypto.py`, `meshcore/crypto.py`).
* Branch `integration/relay` (7 commits not on `main`) is superseded by
  `integration/relay-micro` + meshcore; safe to archive (not deleted in this run).

## 4. TV box feasibility (read-only, verified 2026-12-04 09:05 UTC)

| Fact | Value |
|---|---|
| Kernel / arch | `6.18.66-kiui-test21`, armv7l, 4 cores (NEON, VFPv3) |
| OS | Debian 13.8 (trixie), systemd 257.13 |
| Python | 3.13.5; `websockets` and `cryptography` **not installed** |
| apt candidates | `python3-websockets 15.0.1-1`, `python3-cryptography 43.0.0-3+deb13u1` (armhf, trixie/main) |
| Memory | 2021 MiB total, ~1.9 GiB available, no swap |
| Disk | `/` on mmcblk1p10: 4.4G, 887M used, 3.4G free |
| Network | `end0` 192.168.1.11/24 (Ethernet), `tailscale0` 100.102.147.28, `usb0` down |
| Listening | 22 (sshd), **127.0.0.1:8765 `mcpproxyd`**, **100.102.147.28:8766 + :443 + :60182 tailscaled** (serve/funnel), 5355 (resolved), UDP 41641 (tailscale) |
| Users | no `clipsync` user yet |

Verdict: **feasible.** The relay is a single Python process holding per-group state in
memory (≤ a few MiB per group); CPU is irrelevant at clipboard rates. Blockers are
software, not hardware: (1) the websockets ≥14 API port, (2) the port clash.

### Deployment plan that cannot disturb the gateway

1. Everything is prepared and tested on the laptop first, with a Python 3.13 venv
   pinned to the box's exact versions (`websockets 15.0.1`, `cryptography 43.0.0`;
   this run showed how: `uv venv --python 3.13`).
2. On the box (needs Harsh's yes, see decisions): `apt-get install --no-install-recommends
   python3-websockets python3-cryptography`. These are leaf Python libraries; apt
   restarts no services for them. No pip, no compiler.
3. `useradd --system --home /var/lib/clipsync --shell /usr/sbin/nologin clipsync`; code
   in `/opt/clipsync` (root-owned, read-only), config `/etc/clipsync/relay.toml`
   (`root:clipsync 0640`).
4. System unit `clipsync-relay.service`: `User=clipsync`, `Restart=on-failure`,
   `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes`,
   `MemoryMax=128M`, `CPUQuota=50%`, `After=network-online.target`. No `Before=`/`Wants=`
   on anything the gateway uses. Bind `192.168.1.11` and `100.102.147.28` on TCP 48765,
   UDP 48766; preflight refuses to start if the port is taken.
5. Never touch `mcpgw`, `tailscaled`, Tailscale serve/funnel config, or reboot. Rollback
   = `systemctl disable --now clipsync-relay` + `apt-get remove` the two packages.
6. Add `TimeoutStopSec=5` so the unit can never contribute to the box's known shutdown
   stall.

## 5. Roadmap (in recommended order)

Each phase is small, shippable and ends with a real-device check. Order rationale: the
Android phone→laptop path is the riskiest unknown, and the laptop can be the hub
meanwhile, so the box waits until the phone proves out. Fixing the two blockers first is
cheap and unblocks everything else.

| Phase | What | Size | Real-device test |
|---|---|---|---|
| **P0** | Port websockets usage to the ≥13 asyncio API (`websockets.asyncio.server/client`, `additional_headers`, `process_request(connection, request)`), keep a tiny compat shim only if Ubuntu's 10.4 must still work (recommend: no, use a venv); change default ports to 48765/48766; port-in-use preflight with process name; make L8 use port 0; fix README/NEEDS_HUMAN stale items. Gate: full suite green on 3.12+ws15 **and** 3.13+ws15.0.1+crypto43 venvs | S–M | Laptop daemon starts next to `mcpproxyd`; T2 from the research doc (scrcpy probe) |
| **P1** | **Android v0, laptop→phone**: Kotlin app, foreground service, meshcore client (hello/roster/state channel, Fernet), writes incoming text to the phone clipboard; QS tile "send clipboard" as manual phone→laptop. Laptop = hub. Wire-format spec extracted from `meshcore-state.md` + golden test vectors generated by the Python side | L | Copy on laptop → paste on phone with no tap; app survives swipe-away and screen off 1 h |
| **P2** | **Phone→laptop hands-free**: Shizuku UserService clip listener → app → hub. "Helper down" notification. Try the start-on-boot fork | M | Copy in 5 different phone apps → appears on laptop ≤ 2 s; kill app; reboot + re-arm; battery drain over 24 h ≤ 2 % |
| **P3** | **Box hub + installer**: `install.sh` (laptop venv + user unit; box apt + system user + system unit), deploy relay on the box per §4 | M | Box hub: laptop ↔ phone sync; unplug box → laptop takes over ≤ 40 s; plug back → hub returns to box; gateway untouched (`systemctl --user status mcp-gateway` as mcpgw unchanged, `ss` diff) |
| **P4** | Images both ways (phone URI read; FileProvider write; xclip image targets on laptop) | M | Screenshot on phone → paste in GIMP; copy image in Chrome on laptop → paste in phone Messages |
| **P5** | Offline/hotspot profile: discovery on, phone `will_hub=false`; challenge-response auth (replaces cleartext bearer) | M | H21 on hotspot with mobile data off; Wireshark/tcpdump shows no token on the wire |
| **P6** | Mom's group: second `serve_groups` entry, her laptop install, her phone (QS tile only, or Shizuku if she accepts the setup) | S | Mom copies → her phone; nothing crosses to Harsh's devices |
| **P7** | Cleanup: delete legacy single-relay path and duplicate crypto, archive merged branches | S | Suite green; smoke green |
| **P8** | Later: files (chunked, separate channel), contacts (vCard), Windows backend | L | — |
