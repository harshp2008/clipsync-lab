# Code layout

A map of the repository: which folder holds what, and where to look before changing something. How the system
works (hub, groups, election, wire format) is in [`project/02-architecture.md`](project/02-architecture.md) and
[`project/03-how-it-works.md`](project/03-how-it-works.md); this file is only about the code.

Written 2026-12-30 from `main` at `132b448` (the cleanup run). Open PRs add or remove modules; the PR descriptions
say which.

## Top level

| Path | What it is |
|---|---|
| `meshcore/` | The reusable networking library: identity, groups, hub election, the WebSocket hub and client link, the state channel, discovery, delivery acks, status roster. **Never imports `clipsync`** (rule in `project/13-agent-rules.md`) |
| `clipsync/` | The clipboard application on top of meshcore: config, daemon, sync engine, clipboard backends, control socket |
| `android/` | The Android app (Kotlin, Gradle) and `android/tsbridge/` (Go, built-in Tailscale through tsnet) |
| `tests/` | Python tests (pytest). `tests/acceptance/` is the frozen gate (S1 to S14 and the other acceptance suites); `tests/vectors/` holds the wire test vectors shared with the Kotlin tests |
| `scripts/` | Tools run by hand: secrets, phone setup, box checks, wire vectors, smoke and LAN checks, the `clipsync-cli` wrapper |
| `deploy/` | systemd units and the TV-box installer (`deploy/box/`) |
| `examples/` | Commented configs that load through the real loader |
| `docs/` | Handbook (`project/`), designs (`design/`), research, run records (`experiments/`), archive |
| `conftest.py`, `tests/conftest.py` | Test-wide fixtures: hermetic state directories, closed log handlers, per-test timeout |

## `meshcore/` (library)

| Module | Purpose |
|---|---|
| `config.py` | Data classes for a node's config (`MeshConfig`, `GroupConfig`, `PeerConfig`, `RelayConfig`) and their checks |
| `addressing.py` | Address kinds and their order (tailnet, lan, hotspot, static), last-good address store |
| `messages.py` | Envelope and Hello frames, state frames, encode and decode with strict checks |
| `crypto.py` | Per-group Fernet encryption of payloads |
| `coordination.py` | Pure logic: HLC clock, last-writer-wins state register, device order, hub pick |
| `election.py` | Drives the election over time (debounce, failover, failback) |
| `hub.py` | The WebSocket hub server: attaches devices, forwards frames per group, keeps the state register |
| `link.py` | The WebSocket client link to a hub, with reconnect and the attach handshake |
| `node.py` | Facade that ties hub, election and link together; what an application uses |
| `discovery.py` | Opt-in LAN UDP beacons (HMAC-signed) that fill in `lan` addresses |
| `delivery.py` | Delivery acknowledgements, version 1 |
| `status.py` | Known-device roster and status messages |

## `clipsync/` (application)

| Module | Purpose |
|---|---|
| `daemon.py` | `ClipboardDaemon` and the `clipsync` command (`python3 -m clipsync.daemon`) |
| `cli.py` | Light entry point for the control commands (`scripts/clipsync-cli` runs it) |
| `config.py` | TOML loader and schema for the daemon |
| `engine.py` | Two-way sync engine: echo guard, dedupe, ordering, re-copy rules |
| `protocol.py` | Clip wire format and validation of untrusted frames |
| `clipboard.py` | Clipboard backends (xclip, wl-clipboard, file, fake) and auto-selection |
| `xowner.py` | Holds the X clipboard to offer one image in several formats |
| `imagefit.py` | Shrinks an image until it fits the transport (B17) |
| `notices.py` | "Syncing image..." desktop notices and the announce frame |
| `control.py` | Control socket between the daemon and the `clipsync` commands |
| `status.py` | Status feed (snapshots and events) for UIs |
| `rules.py` | Per-device send/receive rules and the global pause |
| `state_transport.py` | Transport over meshcore's state channel (the current path) |
| `transport.py` | Transport interface and the in-memory and file fakes used by tests |
| `mesh_transport.py`, `relay_server.py`, `relay_transport.py`, `relay_cli.py`, `peer.py`, `crypto.py` | The legacy single-relay path (B6/P7). Open PR #2 removes them |

## `android/app/src/main/java/app/clipsync/android/`

| Package | Purpose |
|---|---|
| (root) | `MainActivity`, `SyncService` (the foreground service), `Clipboard`, inbound clip handling, Quick Settings tiles, config store, small state helpers |
| `net/` | `HubClient`: the WebSocket client to the hub |
| `wire/` | Wire format shared with Python: frames, Fernet, state sync, delivery acks, announce |
| `clip/` | Reading and writing clips: blobs, image codec and fit, paste types |
| `helper/` | The helper process that runs as the shell user and reads the clipboard |
| `embedded/` | The built-in helper: pairing, adb launch, the helper state machine, diagnostics; `embedded/ui/` its screens |
| `adb/` | A minimal adb client: TLS, pairing (SPAKE2), keys, shell |
| `tailnet/` | Built-in Tailscale (tsnet through `tsbridge.aar`) and its setup screen |

`android/app/src/debug/` holds debug-only activities (config, clip, helper, tailnet) that are not in release builds.
`android/app/libs/tsbridge.aar` is built by `scripts/build_tsbridge.sh` (needs Go) and is not in git.

## Tests

| Command | What |
|---|---|
| `.venv-3.12/bin/python -m pytest -q` | Full Python suite (3.12, websockets 10.4, Pillow) |
| `.venv-3.13/bin/python -m pytest -q` | Same on the box-like env (3.13, websockets 15.0.1, no Pillow) |
| `./android/gradlew -p android testDebugUnitTest` | Kotlin unit tests (JDK 21, `ANDROID_HOME`) |

Counts and gates: [`project/11-operations-testing-and-deploy.md`](project/11-operations-testing-and-deploy.md), section 5.

## Big files (candidates for a split later)

These files hold several concerns. They are not split yet because open PRs (#2, #6) change them; splitting them now
would conflict with that work. Proposed splits are in the cleanup record
[`experiments/2026-12-30-cleanup.md`](experiments/2026-12-30-cleanup.md).

| File | Lines |
|---|---|
| `meshcore/hub.py` | 1343 |
| `meshcore/node.py` | 1213 |
| `clipsync/clipboard.py` | 966 |
| `clipsync/daemon.py` | 934 |
| `clipsync/config.py` | 788 |
| `meshcore/link.py` | 693 |
