# 07. Technology stack

Every technology in use or chosen, what it does, and why. "Does not do" is listed because
reliability comes from layers covering each other's failures; no part claims to solve everything.

## 1. Languages and runtimes

| Tech | Where | Notes |
|---|---|---|
| Python >= 3.11 (tested on 3.12 and 3.13) | `meshcore/`, `clipsync/`, scripts | stdlib-heavy; hub on the TV box runs Python 3.13.5 |
| Kotlin 2.0.20 (Android SDK 36, build-tools 35.0.0, JDK 17 to 21; **JDK 25 fails**, 2026-12-24) | `android/` | Own app (D2). Gradle 8.11.1 project; 204 unit tests (2026-12-24) |
| AIDL | `IClipHelper`, `IClipSink` | Between the app and the Shizuku helper |
| TOML | daemon/relay config | `examples/` |
| systemd units | `deploy/` | Written, never run under systemd |
| Bash | install notes | An installer script is not written yet |

## 2. Libraries and versions

| Library | Version rule | Used for | Notes |
|---|---|---|---|
| `websockets` | `>=10.4,<16` | Hub and link transport | Ubuntu laptop has 10.4 (Py 3.12); the box would have 15.0.1 (Py 3.13). Both are supported since P0 (B2). The code originally used the pre-14 API (`extra_headers=`, `process_request(path, headers)`), which broke on 15 |
| `cryptography` | `>=41` (box: 43.0.0) | Fernet E2E | Lazy import in `meshcore/crypto.py` (frozen A10 test allows only websockets in hub/link) |
| Pillow | `>=9.1`, optional (`python3-pil`) | Shrinking oversize images | Without it oversize images are not sent |
| pytest | `>=7` | Tests | |
| Gortex code graph | project MCP | Navigation aid used by agents | Harsh must approve it on next `claude` start in the repo |

## 3. Platform tools

| Tool | Role | Does NOT do |
|---|---|---|
| **Tailscale** | Discovery layer and secure path: stable 100.x addresses, NAT traversal, WireGuard; `tailscale status --json` shows who is online and whether a path is direct; DERP relay fallback (about 200 to 900 ms; fine for clipboard; Malaysia to Singapore DERP about 200 to 300 ms) | Does not work with no internet at all (key exchange); Android allows only one VPN. Key expiry default 180 days; CGNAT on many Malaysian ISPs forces DERP. Funnel has a 1 GB/month free cap |
| **Shizuku** | Gives the helper shell privileges | Needs a restart after reboot (wireless debugging); not 100% |
| **scrcpy 5.0.1** | Proved background reads work from a shell uid (test T2 idea) | Not part of the product |
| **xclip** (XWayland) | Default laptop clipboard backend on GNOME Wayland | Cannot serve images of about 1 MiB or more |
| **wl-clipboard** (`wl-copy`, `wl-paste`) | Large image writes; fallback backend | Polling under GNOME flickers and can hang |
| **adb** | Install, debug intents, `phone_configure.py` | |
| **systemd** | Run the hub/member services | Units not yet run |
| **GNOME Shell / Mutter** | The laptop desktop | No data-control protocol |

## 4. Crypto and encoding details

* **Fernet**: AES-128-CBC + HMAC-SHA256; token = url-safe base64 (with padding) of
  `0x80 | time u64 | IV16 | ciphertext | HMAC32`. The group `e2e_key` **is** the Fernet key (32 bytes url-safe base64). No passphrase/KDF on the mesh path
* **HMAC-SHA256** for discovery beacons (token as key).
* **SHA-256** content hash with the prefix `clipsync/1\0`.
* **HLC** timestamps for ordering; injected wall clock for tests.
* **Android Keystore** wraps token and key on the phone.

## 5. Process tooling (how the project is built)

| Tool | Role |
|---|---|
| Claude Code (CC) | Builds features and runs tests; each run recorded in `docs/experiments/` |
| Claude chat | Reviews CC reports, writes prompts, decides next steps (does not run tests) |
| dsh + DeepSeek / agy (Gemini) | Built Oct 2026 phases with a GATED workflow: write contract + frozen acceptance tests, commit, run one big job, then gate (frozen-test diff empty, review, merge, full suite) |
| `docs/orchestrator/` | PLAN, DECISIONS (D1 to D49), REPORT, NEEDS_HUMAN from those runs |
| Project tracker | `~/Documents/project-tracker.md` on Harsh's main laptop (all projects) |

## 6. Why these and not others (short)

* **Own relay over ClipCascade/KDE Connect:** per-device routing, Win11Clip integration,
  own E2E and protocol; ClipCascade's Android background path conflicts with start on boot.
* **Hub over pure mesh:** the TV box is always on and the LWW register merges identically in
  both; hub vs mesh is a deployment choice, not an architecture choice (a mesh later does not need a rewrite). Mesh costs N squared test pairs and lets any device inject.
* **Tailscale over Syncthing transport / WebRTC:** already in use, stable addresses.
* **Shizuku over root/accessibility:** only mechanism that is reliable without root.
* **LWW + HLC over message streams / Raft:** the clipboard is a single current value; divergence heals on reconnect.
* **No TLS (for now):** payload is E2E Fernet; WireGuard under Tailscale; the real weakness is the cleartext token (B4), planned fix is challenge-response, not certificates.
* **UniClipboard-style `contentId` dedup** was considered as a future fix for image re-encode hash drift.

## 7. Ports and addresses

| What | Value |
|---|---|
| Hub WebSocket | TCP **48765** (the older default 8765 clashed with `mcpproxyd` on 127.0.0.1 on both laptop and box) |
| LAN discovery | UDP **48766**, multicast group 239.255.76.67 (box also has Tailscale serve on TCP 8766 and 443, hence 48766) |
| Box | rk3188-box, Debian 13.8 trixie, armv7l, 4 cores, ~2 GB RAM, LAN 192.168.1.11, tailnet 100.102.147.28; never reboot it, never touch `mcpgw`, `tailscaled`, or Tailscale serve/funnel config |
| Test hub (laptop) | bound to 192.168.1.32 during phone tests |
