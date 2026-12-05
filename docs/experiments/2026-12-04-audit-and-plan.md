# Run record: audit + research + plan (2026-12-04)

| Field | Value |
|---|---|
| Date | 2026-12-04 |
| Start | 14:32:32 +05:30 |
| End | 14:54 +05:30 (≈22 min) |
| Model | Claude Opus 5.5 (`claude-opus-5-5`), effort high, Claude Code desktop |
| Prompt | CC-clipsync-audit-and-plan |
| Branch | `diag/clipsync-audit-2026-12-04`, created from `main` @ `475b7001f57ec05aac6e7e5dd549a8f1802654c0` |
| Laptop env | Ubuntu, Python 3.12.3, websockets 10.4, cryptography 41.0.7 |
| Rules kept | no merge to main, no push, no branch deletion, no real clipboard, no daemon on real clipboard, read-only on TV box, phone/tablet untouched, no secrets printed |

## Counts (exact)

| What | Result |
|---|---|
| Test suite, laptop env (`env -u PYTHONPATH python3 -m pytest -q -p no:cacheprovider`) | **421 collected: 419 passed, 2 failed**, 61.30 s wall |
| The 2 failures | `test_l8_discovery_default_off_opens_no_socket` (binds fixed 127.0.0.1:8765, which `mcpproxyd` holds on this laptop) and `test_g7_clean_shell_has_no_logging_noise` (re-runs the suite in a subprocess, so fails because L8 fails). One root cause, environmental, but it exposes bug B1 |
| Smoke `scripts/smoke_two_processes.py` | **PASS**, 1.88 s (1.91 s wall): `TEXT-RETRY 0`, text after 0.29 s, `FAILOVER-RETRY 0`, failover delivery after 1.76 s |
| Box-equivalent env (Python 3.13.17 venv, websockets 15.0.1, cryptography 43.0.0) | Subset of 7 files: **14 failed, 83 passed** (2.33 s): every networked relay test fails. Full suite: first failure A8 at 9.2 s (`hub_id` = `['n0','n1','n2']`, each node elects itself); full run then hung >10 min in reconnect loops logging `BaseEventLoop.create_connection() got an unexpected keyword argument 'extra_headers'`; stopped by me |
| Branches | 21 local + 21 remote (excluding this diag branch). **20 of 21 are fully merged into `main`** (0 commits ahead). Only `integration/relay` is unmerged (7 ahead, 155 behind) and is superseded |
| Code size | 21,141 Python lines total; 8,595 in `clipsync/` + `meshcore/` + `scripts/` |
| Gortex graph | 89 files, 3,800 nodes, 17,279 edges, indexed in 1.0 s |

## Feature audit

| Feature | Status | Evidence | Branch | On main? |
|---|---|---|---|---|
| Wire protocol (text + png/jpeg/webp/gif, 1 MB text, 8 MiB image) | done | `clipsync/protocol.py`, `tests/test_protocol.py` | integration/prototype | yes |
| Two-way engine (echo, dedup, ordering, outbox) | done | `clipsync/engine.py`, `tests/test_engine.py` | integration/prototype | yes |
| Laptop clipboard: xclip on GNOME Wayland, auto-select | done, owner-verified on real laptop for text (H31, 2026-10-30) | `clipsync/clipboard.py`, `tests/test_clipboard_auto.py`, ffc337c | feat/backend-auto | yes (475b700) |
| Laptop image clipboard | done-but-untested-on-real-devices | xclip image targets in `clipboard.py`; only fakes in tests | feat/xclip-backend | yes |
| Resilient daemon (backoff, never dies on clipboard errors) | done | `clipsync/daemon.py`, `tests/test_resilience.py`, `test_clipboard_robustness.py` | integration/resilience, feat/xclip-backend | yes |
| Meshcore hub + link (WebSocket, token auth) | done on websockets 10.x; **broken on websockets ≥14** (B2) | `meshcore/hub.py`, `meshcore/link.py`; ws15 run above | integration/hub-election | yes |
| Hub election, failover, failback to preferred relay | done-but-untested-on-real-devices | `meshcore/election.py` (preferred probed every heartbeat), `coordination.py`; smoke `FAILOVER-OK` | integration/coordination, hub-election | yes |
| Groups (mom's group on same hub), relay role, E2E in meshcore | done-but-untested-on-real-devices | `meshcore/config.py` `serve_groups`, `meshcore/crypto.py`, `tests/acceptance/test_meshcore_groups.py` | integration/groups | yes |
| LAN addressing + UDP discovery (offline/hotspot) | done-but-untested-on-real-devices (H21) | `meshcore/addressing.py`, `discovery.py`, `scripts/lan_check.py` | integration/lan | yes |
| State channel (fix for H24 lost-copy window) | done-but-untested-on-real-devices (H29) | `meshcore/node.py publish_state`, `clipsync/state_transport.py` used by `daemon.main` in mesh mode; S1–S14 pass; smoke 0 retries | integration/state-channel (644e6e6) | yes |
| Transport security (H15) | missing: bearer token in cleartext over `ws://`; no `ssl` anywhere | `grep ssl` → none | — | — |
| systemd units | partial: written, never installed; port 8765 clashes on both hosts | `deploy/` | integration/deploy | yes |
| Installer with auto-deps | missing | — | — | — |
| TV box hub | missing (code ready except B1/B2) | §4 of the design doc | — | — |
| Android client | missing; `docs/android-side.md` is untested and predates meshcore | — | — | — |
| Files, contacts, Windows | missing | — | — | — |

## README vs NEEDS_HUMAN: contradictions resolved

* README "300 tests": stale. Now 421.
* README "phone side and TV box not implemented": **true** (confirmed).
* NEEDS_HUMAN H8, H11, H13, H14, H18, H19, H22, H30 ("merge X into main"): **all already
  done**; `git branch --no-merged main` lists only `integration/relay`. These items are
  stale, not open.
* H24 says the state channel is a design "implementation is a separate later run": stale.
  It is implemented, merged (644e6e6) and wired into the daemon. What remains is H29
  (two real devices).
* H28 (approve S8 test edit): effectively approved by the merge of 644e6e6 into main.
* H6/H23 (test `wl-paste` on the real desktop): superseded by H31 (xclip default, verified).
* H25 (TV box facts): answered by this run (design doc §4).
* H3/H4/H9 describe the old single-relay + ClipCascade path; superseded by the meshcore
  plan and the Android research.
* README test count and H-item status were **not edited** in this run (STATUS.md tracks
  them; P0 fixes the docs).

## Bugs and risks found

| ID | Severity | Finding | Evidence | Fix (phase) |
|---|---|---|---|---|
| **B1** | High (blocks real use) | Default hub port 8765 is already taken by `mcpproxyd` on 127.0.0.1 on **both** the laptop and the TV box. Every member binds its hub listener at start (`meshcore/node.py` ~L291), so a laptop member with defaults fails to start or cannot become hub. Tailscale serve also holds TCP 8766 (and 443) on the box's tailnet IP; UDP 8766 (discovery) is free but confusing | `ss -ltnup` on both hosts; L8/G7 test failures | Defaults → TCP 48765 / UDP 48766 + preflight (P0) |
| **B2** | High (blocks the box) | meshcore uses the pre-14 websockets API: `websockets.connect(..., extra_headers=...)` (`meshcore/link.py:67,368`), `process_request(path, request_headers)` (`hub.py:437`), `ws.request_headers` (`hub.py:517`), deprecated `websockets.server.WebSocketServer` / `websockets.client.WebSocketClientProtocol` imports. Debian trixie (the box) ships 15.0.1; `pyproject.toml` leaves `websockets` unpinned | 3.13 + ws15.0.1 venv run above | Port to `websockets.asyncio` API, pin version (P0) |
| B3 | Medium | Test L8 binds a fixed port (8765) instead of 0, so the suite fails on any machine where that port is used | test log | P0 |
| B4 | Medium | Bearer token cleartext on `ws://` (H15). Content stays safe (Fernet E2E, hub never has key) but a LAN sniffer can join the hub, see metadata, spam | `meshcore/link.py`, no `ssl` | Challenge-response auth (P5) |
| B5 | Low | Relay state register is memory-only: box restart loses the latest clip until a member re-attaches and re-pushes (by design; members do push on attach) | `docs/design/meshcore-state.md` §4 | Accept |
| B6 | Low | Duplicate code: legacy single-relay path (`relay_server.py`, `relay_transport.py`, `relay_cli.py`, `peer.py`, `daemon.build_transport/build_codec`), `mesh_transport.NodeTransport`, two Fernet wrappers | Gortex usages: `RelayServer` only reached from `relay_cli.build_server` + tests | P7 |
| R1 | Risk | `docs/android-side.md` describes paths (own relay client, ClipCascade, KDE Connect) that predate meshcore; following it now would build against the legacy relay | doc content | Rewrite with P1 |
| R2 | Risk | H24 window is closed only on loopback; real clock jumps (laptop suspend/NTP) untested (H29) | S tests are in-process | P3 test |

## What I changed

* New branch `diag/clipsync-audit-2026-12-04`; commits listed by
  `git log --oneline main..diag/clipsync-audit-2026-12-04`.
* New files: `docs/experiments/2026-12-04-audit-and-plan.md` (this),
  `docs/experiments/STATUS.md`, `docs/research/android-seamless-clipboard.md`,
  `docs/design/target-architecture-and-roadmap.md`, `.mcp.json` (Gortex, project scope).
* **No code changes.** No edits to README / orchestrator docs.
* Outside the repo (machine state, not in git):
  * `~/.local/bin/gortex` v0.64.12 (release tarball, SHA256 verified against
    `checksums.txt`; cosign not installed so signature not checked). No shell rc edits,
    no `gortex install` (that would write user-wide `~/.claude` hooks/skills).
  * Gortex daemon started detached (`~/.gortex/`), repo tracked. Uses a unix socket, no
    TCP ports. Telemetry: disabled (default).
  * Two sandboxes: `/tmp/w11c-sandbox.TmufLU` (download; removed by its trap) and
    `/tmp/w11c-sandbox.yhLvNh` (Python 3.13 venv + uv cache, left for reuse; delete
    any time).
* TV box: read-only commands only (`hostname uname python3 systemctl ps free df nproc
  cpuinfo apt-cache ss ip id getent uptime ls date`, `python3 -c import`).

### Revert

```bash
git checkout main && git branch -D diag/clipsync-audit-2026-12-04
```
(nothing was merged or pushed, so this removes every change in git). Commits on the branch: 32035bc (.mcp.json), 4b7af35 (research), dd21f2c (design), 8b17e7b (run record + STATUS), plus the commit that adds this line. To drop only one: `git revert <hash>`. Gortex:
```bash
gortex daemon stop; gortex untrack "/home/harsh/Documents/GITHUB PROJECTS/clipsync-lab"; rm ~/.local/bin/gortex
```

## Gortex verdict

Worked. Install, daemon, track (1.0 s index) and project-scope MCP registration
(`claude mcp add --scope project`) all succeeded; first `track` raced the daemon's store
opening and needed `--loading-wait`. The `.mcp.json` server shows "Pending approval": Harsh
approves it once when he next runs `claude` in this repo. Real queries: `query usages
RelayServer` (qualified id) instantly showed the legacy relay is only reached from
`relay_cli.build_server` and tests, and `query callers _on_link_connected` gave the
hub-attach call chain in 0.27 s; both fed the dead-code section. `analyze --kind dead_code`
returned 4 false positives (signal handler, pytest fixtures). Net: useful for "who
uses X" on this ~9k-line core, modest savings at this repo size.

## Could not verify

* Anything on the phone/tablet (by rule): the research test plan T0–T8 covers it.
* Protection level of `READ_CLIPBOARD_IN_BACKGROUND` (core manifest too large to read).
* Gortex cosign signature (cosign not installed; SHA256 matched).
* Real Wayland image copy, real two-machine failover, hotspot discovery (H21/H29).

## Decisions for Harsh

See the final message / STATUS.md "Decisions pending". Recorded here for traceability:
D1 Android approach (Shizuku helper, re-arm after reboot), D2 own app vs ClipCascade,
D3 permission to apt-install two packages + create a `clipsync` user on the box,
D4 mom's phone setup level. FYI (my call unless he objects): no TLS, challenge-response
auth instead; new default ports 48765/48766.
