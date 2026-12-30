# clipsync-lab

> **Start here:** the project handbook (what we build, what is built, how it works, bugs, decisions, how to run and
> test) is [`docs/project/README.md`](docs/project/README.md). It wins over older docs.

clipsync keeps the clipboard of your own devices in sync, both ways, with no button and no share sheet: copy on the
laptop, paste on the phone, and back. Text and images (in their own format, plus a PNG copy) work today between
Ubuntu laptops and Android. One device is the **hub** (normally an always-on TV box); if it dies another device takes
over by itself. Clips are encrypted end to end; the hub only sees ciphertext. It also works with no internet
(hotspot, LAN discovery).

**clipsync does not protect passwords or secrets.** It syncs whatever is copied, including what a password manager
marks as sensitive, encrypted end to end between your own devices.

## Current state (2026-12-30, `main` at `132b448`)

| Part | State |
|---|---|
| Laptop daemon (Ubuntu, GNOME Wayland via xclip) | In daily use on two laptops (user unit `clipsync-daemon`), both on `555e929` since 2026-12-24 |
| Hub on the TV box (`rk3188-box`) | Running for group `family-a` since 2026-12-06; on `555e929` since 2026-12-24 |
| Android app (`android/`, debug build) | Text and images both ways, built-in clipboard helper (Shizuku optional), optional built-in Tailscale. The tablet runs `main`; the A55 runs the 2026-12-18 build |
| Images | Native format plus a PNG copy; Original / Always PNG / Always JPEG; the phone sends up to 9 MB |
| Failover | Another device takes over when the hub dies and hands back when it returns; alone on its own hub, a device goes back about 1 s after the network returns (since 2026-12-24) |
| Not built | Files and contacts, the device-graph UI, challenge-response auth (B4), mom's group install, Windows/macOS |

What is installed where: [`deploy/README.md`](deploy/README.md). Open bugs:
[`docs/project/09-known-issues-and-exceptions.md`](docs/project/09-known-issues-and-exceptions.md). Every run's record:
[`docs/experiments/`](docs/experiments/README.md) (running list: [`STATUS.md`](docs/experiments/STATUS.md)).

## Layout

| Path | What |
|---|---|
| `meshcore/` | Reusable networking library: groups, hub election, WebSocket hub and link, state channel, discovery, acks. Never imports `clipsync` |
| `clipsync/` | The clipboard app on top of meshcore: daemon, config, sync engine, clipboard backends, control socket |
| `android/` | The Android app (Kotlin) and `android/tsbridge/` (Go, built-in Tailscale) |
| `tests/` | Python tests; `tests/acceptance/` is the frozen gate |
| `scripts/`, `deploy/`, `examples/` | Hand-run tools, systemd units and the box installer, example configs |
| `docs/` | Handbook, designs, research, run records, archive ([`docs/README.md`](docs/README.md)) |

Module by module: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Quick start (laptop)

Run from the repo root; nothing needs installing.

```bash
python3 scripts/gen_secrets.py                       # a token and a Fernet key; writes nothing
mkdir -p ~/.config/clipsync
cp examples/relay.toml examples/member-laptop.toml ~/.config/clipsync/      # replace every CHANGE-ME
python3 -m clipsync.daemon --config ~/.config/clipsync/relay.toml          # hub (relay role)
python3 -m clipsync.daemon --config ~/.config/clipsync/member-laptop.toml  # laptop member
python3 scripts/smoke_two_processes.py               # headless check: relay + two members, no real clipboard
```

Config fields, deploy, the control commands (`clipsync ignore-next`, `send`, `status`, `rules`, `pause`), offline
use (hotspot, LAN discovery, `scripts/lan_check.py`) and the manual real-clipboard check:
[`docs/project/11-operations-testing-and-deploy.md`](docs/project/11-operations-testing-and-deploy.md). Clipboard
backends (why xclip on GNOME Wayland): [`docs/project/06-laptop-and-win11clip.md`](docs/project/06-laptop-and-win11clip.md).
The phone: [`android/README.md`](android/README.md). The TV box: [`deploy/box/README.md`](deploy/box/README.md).

## Run the tests

No phone, network or real clipboard needed. Two environments live in the repo folder (gitignored; how to make them
is in `11`, section 5): `.venv-3.12` (websockets 10.4, Pillow) and `.venv-3.13` (websockets 15.0.1, no Pillow, like
the TV box).

```bash
env -u PYTHONPATH .venv-3.12/bin/python -m pytest -q
env -u PYTHONPATH .venv-3.13/bin/python -m pytest -q
JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 ANDROID_HOME=~/Android/Sdk ./android/gradlew -p android testDebugUnitTest
```

Counts on `main` (2026-12-30, cleanup run): 3.12 **755 passed**; 3.13 **745 passed, 10 skipped** (the skips need
Pillow); Kotlin **204 tests, 0 failed, 2 skipped** (JDK 21; JDK 25 fails). A branch is done after three clean runs
on both Python envs (`docs/project/13-agent-rules.md`).

## Quickstart (legacy single relay)

The older single-relay mode (`clipsync-relay`, `relay_url` configs) is still in the tree; open PR #2 removes it. It
uses the real clipboard. Use the mesh path above for anything new.

```bash
clipsync-relay --token-file ~/.config/clipsync/token.txt --port 48765    # or: python3 -m clipsync.relay_cli
clipsync --config ~/.config/clipsync/config.toml --once                 # one poll, JSON statistics
```

## Two-terminal smoke test (legacy, real clipboard)

A manual test of the legacy pair `clipsync-relay` / `clipsync-peer`; prefer `scripts/smoke_two_processes.py`.
It reads and writes the real clipboard: use non-sensitive text.

1. `clipsync-relay --token-file ~/.config/clipsync/token.txt --port 48765`
2. `clipsync --config ~/.config/clipsync/config.toml`
3. `clipsync-peer --config ~/.config/clipsync/config.toml --device-id phone-test listen --output-dir ./received`
4. `clipsync-peer --config ... --device-id phone-test send-text "hello from the peer"`, then
   `send-image ./screenshot.png`. The `--device-id` must differ from the daemon's.

## Docs

| Where | What |
|---|---|
| [`docs/project/`](docs/project/README.md) | The handbook, files 01 to 14 |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Code layout |
| [`docs/design/`](docs/design/) | Designs and wire formats |
| [`docs/research/`](docs/research/) | Research: clipboard access, options, device tests |
| [`docs/experiments/`](docs/experiments/README.md) | One record per run, and `STATUS.md` |
| [`docs/archive/`](docs/archive/README.md) | Old docs kept for history |

## Branches

`main` holds everything merged. Each run works on its own branch, and its record says whether it was merged, pushed
and installed; open PRs: `gh pr list`. The built-in Tailscale spike branch `feat/embedded-tailscale` is kept as it
is (its commits reached `main` through `fix/image-sync-and-ui`).

## Licence

Apache License 2.0: [`LICENSE`](LICENSE), [`NOTICE`](NOTICE).
