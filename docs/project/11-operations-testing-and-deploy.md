# 11. Operations, testing and deploy

How to run it, configure it, deploy it, test it, and read the logs. Commands were checked
against `README.md`, `deploy/README.md` and the experiment records on 2026-12-05. If a command
here disagrees with the repo, the repo wins; fix this file. Sections 8 and 9, the ROS note and the test-safety
list moved here from `README.md` on 2026-12-30 (cleanup run), unchanged.

## 1. Run from the repo (laptop)

Run everything from the repo root (`clipsync-lab`). Running from another folder gives
`No module named clipsync`.

```bash
python3 scripts/gen_secrets.py                       # prints a token (43 chars) + Fernet key; writes nothing
python3 scripts/gen_secrets.py --write ~/.config/clipsync/family-a.secrets   # 0600, never overwrites
mkdir -p ~/.config/clipsync
cp examples/relay.toml examples/member-laptop.toml ~/.config/clipsync/      # then replace every CHANGE-ME
python3 -m clipsync.daemon --config ~/.config/clipsync/relay.toml          # relay/hub role
python3 -m clipsync.daemon --config ~/.config/clipsync/member-laptop.toml  # laptop member
```

The two commands for a running daemon are in section 7. Console scripts exist after `pip install -e .` in a virtual environment (Ubuntu's own Python refuses `--user`): `clipsync` (daemon),
`clipsync-relay` (legacy single relay), `clipsync-peer` (legacy second device).
Only one daemon per set of ports; a leftover test daemon blocks the next run (Ctrl+C it).
The relay serves every `[[serve_groups]]` entry and never appears in a roster; keep `bind = "127.0.0.1"` for a
laptop-only run, and use the private tailnet or LAN address for a second machine. The relay's token in
`[[serve_groups]]` must equal the members' `token`; the `e2e_key` is never copied to the relay.

> **Security:** the shared group token and the E2E key must stay out of git. Keep
> them in `~/.config/clipsync/` with `chmod 600`. The relay gets each group's token
> only, never the E2E key. Tokens cross `ws://` in cleartext (TLS is not implemented),
> so bind the relay to loopback or a private tailnet/trusted LAN only.

## 2. Config reference (TOML)

| Field | Meaning |
|---|---|
| `device_id`, `name` | Identity in the roster |
| `group_id` | Group name |
| `token` / `token_file` | Shared bearer secret (the hub gets this only) |
| `e2e_key` / `e2e_key_file` | Fernet key (members only; **never** on the hub). Required for any non-loopback address |
| `bind`, `port` | Listen address, TCP hub port (default 48765) |
| `[relay] address` | One preferred hub `host:port` |
| `[[peers]]` | Other devices: `device_id`, `name`, optional `address`, `addresses = [{kind, host, port}]` tried in order `tailnet`, `lan`, `hotspot`, `static` |
| `[[serve_groups]]` | On a relay: each group it serves (id + token) |
| `discovery`, `discovery_port` | LAN beacons (default off; UDP 48766) |
| `state_dir` | Remembered last working addresses (default `~/.local/state/meshcore`) |
| `clipboard_backend` | `auto` (default) / `xclip` / `wayland` / `file` (test only, needs `clipboard_file`) |
| `heartbeat`, `missed_pongs`, `probe_timeout`, `debounce` | Failover tuning, defaults 10 / 3 / 2 / 30 |
| `allow_insecure` | Loopback/private tests only |
| `repeat_suppression` | `exact` (default) / `memory` / `off` (`03` section 4) |
| `ignore_next_window` | Seconds an `ignore-next` stays armed, default 3.0 |
| `memory_size` | Items remembered in `memory` mode, default 1000 |

The daemon refuses to start while any `CHANGE-ME` placeholder remains (exit 2).
Secrets live in `~/.config/clipsync/` with mode 0600 and never go in git.

## 3. Exit codes (daemon and `clipsync-relay`)

| Code | Meaning | systemd behaviour |
|---|---|---|
| 0 | Clean stop | Not restarted |
| 1 | Transport or startup error | Restart after 10 s |
| 2 | Config or command-line error (including missing clipboard tools, `DISPLAY` unset for xclip) | Restart after 10 s |
| 3 | A listen TCP port is already taken | **Not restarted** (`RestartPreventExitStatus=3`) |

A taken UDP discovery port is only a warning; the daemon runs without discovery.
`scripts/lan_check.py` (discovery-only test) still exits 1 in that case.
After 10 starts in 10 minutes a unit stays failed: fix the cause, then
`systemctl reset-failed <unit>` (add `--user` for the member).

## 4. Deploy

### Hub on the TV box (rk3188-box, Debian trixie armv7, tailnet 100.102.147.28)

Installed 2026-12-06 (by hand first, then `install.sh --apply` twice at 11:48 IST with the status-routing code; the first run failed its own network-online check, B36, and the second printed `INSTALL OK`; `scripts/box_check.py` both PASS; backup `/root/clipsync-backup-20261206.tar.gz` on the box). To
install or update: follow `deploy/box/README.md` (back up `/opt/clipsync`, bundle, dry run, `--apply`,
`scripts/box_check.py`, rollback). The box has **no `sudo` and no `harsh` user**: log in as root by key.
The installer adds a drop-in that waits for the tailnet address (B33) and installs the unit **without** its
`After=`/`Wants=network-online.target` lines (B35, B36; an empty `After=` in a drop-in does not remove them
on systemd 257), and adds the firewall rule that opens the hub port to the tailnet
(`iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport 48765 accept`, in `/etc/nftables.conf` after a
backup, and in the running ruleset; B35). The dry run is still the default.

* The unit assumes the checkout is at `/opt/clipsync`; edit paths if not.
* The unit runs `python3 -m clipsync.daemon --config /etc/clipsync/relay.toml` with hardening (`NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, and more) and `StateDirectory=clipsync`.
* The box needs `python3-websockets` and `python3-cryptography` from apt (decision D3 approved 2026-12-06). Python 3.13 and websockets 15.0.1 are what trixie ships.
* Keep the port free: the box also runs `mcpproxyd` (8765) and Tailscale serve (8766/443); clipsync uses 48765/48766 to avoid them.
* Bind to the tailnet address, not `0.0.0.0`, until B4 is fixed.

### Laptop member (user unit)

The template is `deploy/clipsync-member.service`; it is installed as `clipsync-daemon.service`.
The config is `~/.config/clipsync/member-laptop.toml` (0600). From the checkout:

```bash
mkdir -p ~/.config/systemd/user
sed "s|@REPO_DIR@|$PWD|" deploy/clipsync-member.service > ~/.config/systemd/user/clipsync-daemon.service
systemd-analyze --user verify ~/.config/systemd/user/clipsync-daemon.service
systemctl --user daemon-reload && systemctl --user enable --now clipsync-daemon
```

Rollback (removes the autostart; the config and state stay):

```bash
systemctl --user disable --now clipsync-daemon
rm ~/.config/systemd/user/clipsync-daemon.service
systemctl --user daemon-reload
```

The unit runs whatever is checked out in the repo directory. With lingering on, it starts at boot
and waits until the desktop session publishes `DISPLAY`, then restarts once into the daemon. It
stops at logout and starts at the next login. Exit 2 (config) and 3 (port taken) are not restarted.
A reboot test is pending (2026-12-07).

### Phone

Built-in helper (`feat/embedded-helper`): no Shizuku needed. Open clipsync > "Set up the built-in
helper" once (pairing code typed into clipsync's notification). Debug checks over USB without the
screen: `DebugHelperActivity` (see `android/README.md`). The helper process is named
`clipsync-helper` (`adb shell pidof clipsync-helper`; logcat tags `clipsync` and `clipsync-helper`).

* Build: `./android/gradlew -p android clean assembleDebug testDebugUnitTest` (Gradle 8.11.1, normal `~/.gradle` cache).
* JDK (2026-12-24): use JDK 17 to 21. With JDK 25 as the system default the build fails ("What went wrong: 25.0.5.1"); run Gradle with `JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64`.
* Debug-only test helpers: `DebugConfigActivity` (via `scripts/phone_configure.py`), `DebugClipActivity --es variant uri|raw|rawuri|html|htmluri|richtext|text` (generated test clips) and, since 2026-12-24, `--es variant clear` (empties the clipboard at the end of a test run, so the catch-up read after a restore sends no test clip).
* Isolated device test (2026-12-24): test relay and test laptop member under Xvfb `:99` in a sandbox, tablet pointed there with `phone_configure.py`, Samsung `mcf_continuity` off for the window; steps and restore in `docs/experiments/2026-12-24-startup-failback-tablet.md`.
* Install: `adb install -r` over USB. Test device since 2026-12-08: the tablet `R52X708AEHK` (before: A55 `RZCX809Y0FT`). Debug builds are signed with `~/.android/debug.keystore`; never rebuild with another key or `-r` fails (B16).
* Configure the phone with `scripts/phone_configure.py`; start Shizuku first (see `05-android.md`).
* Logs: `adb logcat -d` (no clip content is in the app's lines; `adbd` logs the commands given to `adb shell <command>`). Do not run `adb logcat -c` casually; it wipes the evidence.

### Two groups on one hub

One relay serves several groups; each has its own id, token and key (your group vs your mom's). Walkthrough: `examples/two-groups-on-one-box.md`.

## 5. Tests

| Suite | Command | Last known result |
|---|---|---|
| Python, env A (Python 3.12, websockets 10.4, Pillow) | `env -u PYTHONPATH .venv-3.12/bin/python -m pytest -q` from the repo root | 755 passed x3 (2026-12-24 gate); 755 passed (2026-12-30 cleanup run, `cleanup/2026-12`) |
| Python, env B (box-like, 3.13.17, websockets 15.0.1, no Pillow) | same with `.venv-3.13` (`PYTHONPATH` unset: the ROS path breaks pytest) | 745 passed, 10 skipped (no Pillow) x3 (2026-12-24 gate); same on 2026-12-30 |
| Acceptance S1 to S14 | `tests/acceptance/` (part of the above; marker `exploratory` is outside the frozen gate) | Pass; A7 partition is a load flake (B11) |
| Kotlin | `./android/gradlew -p android testDebugUnitTest` | 204 tests: 202 passed, 2 skipped (2026-12-24, JDK 21). Older: 112 tests: 110 passed, 2 skipped (2026-12-07; before that 107/105/2 in the 2026-12-06 launch-fix run, `feat/embedded-helper`; was 94/92/2 before it; skips: InteropTest needs its script, PairingTest's real-adb case needs `scripts/adb_pair_check.sh`). Needs `ANDROID_HOME` (`~/Android/Sdk`) if there is no `android/local.properties`. Same on `main` after the merge (2026-12-07) |
| Real `adb pair` vs our pairing code | `scripts/adb_pair_check.sh` | Paired; wrong code refused (2026-12-06, platform-tools 34.0.4). Sandbox adb server on port 5299, nothing touches the phone |
| Interop | `python3 scripts/android_interop_check.py` | Python received 4 of 4 on 3.12 and 3.13 |
| Process smoke | `python3 scripts/smoke_two_processes.py` | About 2 s, stdlib only, exit 0 = PASS (relay plus two members, file clipboard, hub kill and re-election) |
| LAN discovery only | `python3 scripts/lan_check.py` | Needs a real LAN |
| xclip manual | `docs/xclip-manual-checklist.md` | Manual, on the real session |

The two venvs live in the repo folder and are gitignored (`.venv-*/`). To make them (2026-12-30, with `uv`):
`uv venv -p /usr/bin/python3.12 .venv-3.12 && uv pip install -p .venv-3.12/bin/python websockets==10.4 cryptography pillow python-xlib pytest`
and `uv venv -p 3.13.17 .venv-3.13 && uv pip install -p .venv-3.13/bin/python websockets==15.0.1 cryptography pytest`.
The Kotlin build needs `android/app/libs/tsbridge.aar` (built by `scripts/build_tsbridge.sh`, needs Go; gitignored):
copy it from another checkout if this one has none.

### Gates (a branch is "done" only when)

1. Full Python suite passes **three consecutive runs on both envs**, with exact counts recorded.
2. Kotlin build and unit tests pass; interop 4 of 4.
3. For anything touching the phone path: a real-device check over USB.
4. The experiment record is written (`docs/experiments/<date>-<name>.md`) with date, time, metadata, exact counts, bugs, and the revert commit.
5. STATUS.md and `docs/project/` updated in the same branch.

Flake rule: first prove it is timing (run the file alone many times, then under load), then fix the **test's** timing only. Never loosen product behaviour to make a test pass.

### Running in a ROS-sourced shell

The suite also passes with a ROS 2 Jazzy environment sourced. ROS auto-loads the
`launch_testing` pytest plugin, which imports `launch.logging` and installs
`LaunchLogger` as the global logger class; that class sets `propagate = False` on
every logger created after it loads. As a result, pytest's `caplog` fixture sees no
records from those loggers. The suite therefore does not rely on `caplog` for
logging assertions (the forced-hub check attaches a handler directly to the
`meshcore.election` logger). If a future test needs `caplog`, either run with
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` or disable both ROS plugins with
`-p no:launch_testing -p no:launch_ros` (disabling only the first breaks the second,
which needs its hooks).

### What the test suite never touches

- Tests never read or write the real clipboard; `WlClipboardBackend` is implemented
  but only driven through canned `CommandRunner` fakes, never through `wl-paste`/
  `wl-copy`.
- The deployment smoke starts real daemon processes but selects the opt-in `file`
  clipboard backend by config; the default stays Wayland, and old configs never
  select the file backend.
- Relay/daemon tests bind loopback-only ephemeral ports; no external network calls,
  real credentials, or system changes are used.
- `FileTransport` is a test fake; do not treat it as a production transport.
- The test suite never runs `systemctl` (the units in `deploy/` are installed by hand on
  the box and the laptop, see `deploy/README.md`).

## 6. Logs and diagnosis

| Symptom | Look at | Likely cause |
|---|---|---|
| Daemon exits immediately | Last line: `Configuration error` | `CHANGE-ME` left, missing xclip/wl-clipboard, `DISPLAY` unset |
| Exit 3 | One line naming the port and holder | Another process on 48765; `ss -ltnp \| grep 48765` |
| `No module named clipsync` | | Run inside the repo, or use `scripts/clipsync-cli` |
| Phone says "hub unreachable" | Phone log, then the hub | Hub down, wrong tailnet address, discovery port irrelevant |
| Phone to laptop paused | Phone notification | Shizuku stopped (reboot); restart it |
| Large image paste hangs | Backend log line | xclip with 1 MiB or more (B19): needs `wl-clipboard` installed |
| Image not sent | Log line says why | Over 6,000,000 bytes and Pillow missing |
| `rejected_skew` WARNING | Hub or member log | A device clock more than 300 s off: fix NTP |
| `dropped_undecryptable` | Member log | A member has the wrong `e2e_key` |
| Clipboard errors at runtime | WARNING at most once per 60 s per distinct error | Daemon backs off up to 5 s and resumes; it does not crash |

Logging never contains clip content. Keep it that way (see `13-agent-rules.md`).

## 7. Control socket and `clipsync` CLI

```bash
python3 -m clipsync.cli ignore-next   # do not sync the next clipboard change (3 s)
```
```bash
python3 -m clipsync.cli send          # send the current clipboard now
```

* `clipsync ignore-next` / `clipsync send` do the same once `scripts/clipsync-cli` is linked as `clipsync` on `PATH` (or the package is installed in a venv).
* More commands (2026-12-06, `feat/status-routing`): `clipsync status` (one JSON line: this device, the hub, the known devices with colours, the rules), `clipsync subscribe` (a JSON line per event until you stop it), `clipsync rules get`, `clipsync rules set send|receive DEVICE-ID on|off`, `clipsync pause on|off|status`. Rules and pause live in `<state_dir>/clipsync-rules.json` (0600) and survive a restart. Schemas: `docs/design/status-protocol.md`.
* Socket: `$XDG_RUNTIME_DIR/clipsync/control.sock`, mode 0600, directory 0700.
  `$CLIPSYNC_CONTROL_SOCKET` overrides it for the daemon and the commands (`--socket` for the
  commands). Without `XDG_RUNTIME_DIR` the daemon warns and runs without it.
* Only a long-running member daemon opens it (not `--once`, not the relay). A socket left by a
  killed daemon is replaced at the next start; a live one is never taken over.
* Exit codes for these subcommands: 0 ok, 2 daemon not running, 3 empty (send
  only), 4 other (including "not connected; it will be sent after reconnecting").
* **No password or secret protection:** whatever is copied is synced, encrypted end to end
  between your own devices.
* Log lines, content-free: `ignore-next armed`, `clipboard change not sent: <reason>`,
  `send requested: <result>`.

## 8. Offline use: several addresses, LAN discovery, hotspot

Phase 2b adds two independent mechanisms:

- **Several addresses per peer** (`addresses`) tried in the fixed order
  `tailnet`, `lan`, `hotspot`, `static`, with the last working `host:port`
  remembered in `state_dir` (default `$XDG_STATE_HOME/meshcore`, usually
  `~/.local/state/meshcore`). A dead address costs at most its short timeout.
- **Opt-in LAN discovery** (`discovery = true`, default **off**) using a stdlib UDP
  beacon on `discovery_port` (default 48766). It only fills in a `lan` address for a
  device id already listed in static `peers`; it never adds devices or changes the
  hub election. Beacons are HMAC-authenticated with the group token.

If the hub port (TCP) is already taken, the daemon and `clipsync-relay` print one
line naming the port and the holder and exit with code **3** (the `deploy/` units do
not restart on it). If only the discovery port (UDP) is taken, the daemon logs one
warning and runs **without LAN discovery**; the hub still works over its TCP port and
the configured (for example Tailscale) addresses. `scripts/lan_check.py`, which only
tests discovery, still fails with exit 1. Two clipsync instances of the same user may
share the discovery port.

Daemon exit codes: 0 clean stop, 1 transport or startup error, 2 config or
command-line error, 3 listen port already in use.

A member config for a hotspot (no internet, no Tailscale) can look like this:

```toml
device_id = "laptop"
name = "Laptop"
group_id = "family"
token = "<long random token>"
e2e_key_file = "family.key"      # required for any non-loopback address
bind = "0.0.0.0"
port = 48765                      # TCP hub port
discovery = true
discovery_port = 48766            # UDP; default UDP discovery port
# state_dir = "~/.local/state/meshcore"   # default

[[peers]]
device_id = "phone"
name = "Phone"
address = "100.64.0.2:48765"      # optional old tailnet fallback
addresses = [
  { kind = "lan", host = "192.168.1.23", port = 48765 },
]
```

### Hotspot procedure (two machines, no internet)

1. On the phone: turn **mobile data off**, then enable the **hotspot**.
2. Connect the laptop to that hotspot. Do not connect the phone to anything else.
3. On both devices run meshcore/clipsync with the **same group** (`group_id` and
   `token`; the same `e2e_key` too if any address is non-loopback) and
   `discovery = true`. Their old `tailnet`/`static` addresses may be dead; discovery
   supplies the current LAN IP.
4. Wait about 10 s, then confirm the peers see each other and a clipboard sync
   arrives. To test a hub failover, stop the hub, wait for the debounce, and sync
   again.

### Discovery-only check (`scripts/lan_check.py`, stdlib only)

This checks the discovery leg without meshcore/clipsync running. Run one command on
each machine, with the same group and token:

```bash
# machine A
python3 scripts/lan_check.py listen --group family --token '<group token>'

# machine B
python3 scripts/lan_check.py probe  --group family --token '<group token>'
```

Both sides send their own authenticated beacons and listen. Each prints every beacon
heard (source IP, device id, group, port) and the measured time to first sighting;
after 20 s (`--duration`) each prints `PASS` (heard at least one valid beacon from the
other device) or `FAIL`, and exits 0/1. Add `--port 48766` if you changed
`discovery_port`, and `--hub-port 48765` to control the advertised WebSocket port.

**Expected result:** within a second or two each side prints the other's source IP and
`PASS` after 20 s. A `FAIL` with no beacons means broadcast/multicast is blocked or the
two devices are on different networks; a `FAIL` with only your own beacons means the
other side's traffic does not reach you.

**Report a failure with:** both commands and their complete output, the operating
systems, whether the network is a hotspot/public Wi-Fi/home LAN, whether the hotspot
has "client isolation" enabled, `ip addr` / `ip route` on both machines, and whether
`discovery_port` is free (UDP).

**Limits (what this cannot fix):** public Wi-Fi and airports often enable client
isolation, which blocks broadcast and multicast (and often direct peer traffic);
a hotspot works only if it does not isolate its clients. Two devices on different
networks with no internet cannot reach each other — no discovery can bridge that.
mDNS/Bonjour-style names are also out of scope; this is a small authenticated UDP
beacon, not a naming service. Discovery is unencrypted metadata: anyone on the same
L2 sees the group id, device id and WebSocket port, but cannot read or forge a valid
beacon without the group token, and replay is limited to the 30 s timestamp window.
Within that window a captured beacon can be replayed from another source IP and move
an already-known peer's address (a redirect/DoS), though the attacker still cannot
complete the authenticated WebSocket handshake without the token. Every 5 s each
member sends a few small broadcast/multicast datagrams; on a large noisy network this
is a small but non-zero broadcast load.

## 9. Manual real-clipboard check (owner only)

The automated smoke (`scripts/smoke_two_processes.py`) never touches Wayland. To exercise the real clipboard, run
the relay and the member in two terminals with the configs from section 1, then copy
text in a scratch session:

```bash
# terminal 1: relay
python3 -m clipsync.daemon --config ~/.config/clipsync/relay.toml
# terminal 2: laptop member
python3 -m clipsync.daemon --config ~/.config/clipsync/member-laptop.toml
```

> **Warning:** this reads and writes your real clipboard. Use non-sensitive content in
> a scratch session, and do not run it while secrets may be copied. The GNOME/Wayland
> caveat (background reads may fail or return stale offers) still applies.

A second member needs its own config with a distinct `device_id` and `port`, the same
group token/key, and each other listed under `[[peers]]`. The phone placeholder is
not a working client yet.
