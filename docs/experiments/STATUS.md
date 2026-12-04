# clipsync STATUS (running list)

Every run updates this file: move items between sections, add the date and the run
record that changed them. Oldest history stays at the bottom.

Last updated: 2026-12-04 by `2026-12-04-audit-and-plan.md` (branch
`diag/clipsync-audit-2026-12-04`, base main 475b700).

## DONE (on main)

* Protocol, engine, resilient daemon, xclip auto-backend (text verified on real laptop
  2026-10-30, H31).
* Meshcore: hub, election with failover/failback to preferred relay, groups (mom's group
  possible), LAN discovery, LWW state channel closing the H24 lost-copy window. All
  loopback/in-process tested only.
* Tests: 421 collected, 419 pass on the laptop; the 2 failures are bug B1/B3 (port 8765).
* Smoke: PASS 1.88 s, 0 retries, failover 1.76 s (2026-12-04).
* Gortex code graph installed + project MCP registered (2026-12-04).

## TO-DO (roadmap order; see docs/design/target-architecture-and-roadmap.md §5)

- [ ] P0 websockets ≥14 API port, default ports → 48765/48766 + preflight, L8 port 0,
      fix stale README/NEEDS_HUMAN (B1, B2, B3)
- [ ] Harsh: run Android test plan T0–T8 (docs/research/android-seamless-clipboard.md),
      **T2 first**
- [ ] Harsh: approve the Gortex MCP server on next `claude` start in this repo
- [ ] P1 Android v0 laptop→phone (Kotlin, meshcore client, Fernet)
- [ ] P2 phone→laptop hands-free (Shizuku helper)
- [ ] P3 installer + relay on TV box (needs decision D3)
- [ ] P4 images both ways
- [ ] P5 hotspot/offline profile + challenge-response auth (B4)
- [ ] P6 mom's group
- [ ] P7 delete legacy relay path, duplicate crypto; archive merged branches
- [ ] P8 files, contacts, Windows

## BUGS (open)

| ID | Found | Summary | Where it started |
|---|---|---|---|
| B1 | 2026-12-04 | Default TCP 8765 taken by `mcpproxyd` on laptop **and** box; members always bind it | defaults in `meshcore/addressing.py:28`, `meshcore/config.py:155`, `clipsync/config.py:83,360` since integration/hub-election / integration/lan |
| B2 | 2026-12-04 | Pre-14 websockets API (`extra_headers`, old `process_request`); fails on Debian trixie's 15.0.1 | `meshcore/link.py`, `meshcore/hub.py` (integration/hub-election); `pyproject.toml` unpinned |
| B3 | 2026-12-04 | Test L8 binds fixed port 8765 | `tests/acceptance/test_meshcore_lan.py:963` (integration/lan) |
| B4 | 2026-10-28 (H15) | Bearer token cleartext over `ws://` | `meshcore/link.py` |
| B5 | design | Relay state memory-only (accepted) | meshcore-state design |
| B6 | 2026-12-04 | Legacy single-relay path + duplicate crypto still present | `clipsync/relay_*`, `peer.py`, `crypto.py` |

## Decisions pending (Harsh)

* D1 Android approach: Shizuku helper (re-arm after phone reboot) — recommended.
* D2 Own Android app vs ClipCascade — recommended: own app.
* D3 OK to apt-install `python3-websockets` + `python3-cryptography` and add a `clipsync`
  system user on the TV box in a later run — recommended: yes.
* D4 Mom's phone: tile/share only vs full Shizuku setup — recommended: tile first.

## Stale items in docs/orchestrator/NEEDS_HUMAN.md (resolved by evidence 2026-12-04)

H8, H11, H13, H14, H18, H19, H22, H30 already merged; H24 implemented (H29 remains);
H28 effectively approved by merge 644e6e6; H6/H23 superseded by H31; H25 answered.

## History

* 2026-12-04 audit + plan run: created this file.
