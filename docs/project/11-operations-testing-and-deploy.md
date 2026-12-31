# 11. Operations, testing and deploy

How to run it, configure it, deploy it, test it, and read the logs. Commands were checked
against `README.md`, `deploy/README.md` and the experiment records on 2026-12-05. If a command
here disagrees with the repo, the repo wins; fix this file.

## 0. Add, list and remove devices (2026-12-24; in `main` and on the box since 2026-12-31)

| What | Command |
|---|---|
| A new laptop | `scripts/install.sh` there; then `clipsync approve` on a device of the group, and type the code |
| A new headless box | `scripts/install.sh --relay` there; the same approval |
| A new phone or tablet | the app, "Join a group", the hub's address; the same approval |
| The first device of a new group | `scripts/install.sh --new-group NAME` |
| Who is in the group | `clipsync devices` (`--json`) |
| Take a device out, new key for the rest | `clipsync revoke DEVICE` |
| A removed device comes back | `clipsync join --again` on it |
| Something does not work | `clipsync doctor`: each problem with its fix |

The hub that the new device reaches, and the device that approves, must run this build. An old hub answers the join
with 403; then name a laptop of the group with `--hub`. The manual setup below keeps working. A device set up by hand
gets into the list by itself once it runs this build; one on an old build must join again after a revoke.
New files in the state folder (0600): `identity.json`, `members.<group>.json`, `group.<group>.json`.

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
| `repeat_suppression` | `exact` (default) / `memory` / `off` (`03` section 4; on `feat/recopy-dedupe`) |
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

**Updating the live laptops (since 2026-12-24).** Both live daemons run from a detached worktree, never from a checkout
that agent runs switch: `~/.local/share/clipsync-live-main` on the Main laptop, `~/.local/share/clipsync-live` on
OLD-LAPTOP. Update: back up `~/.config/clipsync/member-laptop.toml`, the unit and `~/.local/state/meshcore/`, then
`git -C <worktree> checkout --detach <commit> && systemctl --user restart clipsync-daemon` (OLD-LAPTOP fetches first).
Order: box hub, then the Main laptop (its restart also ends B82 if a phone or tablet stayed on its standby hub), then
OLD-LAPTOP. Check with a test text (`CLIPSYNC-TEST ...`) and `clipsync subscribe`: every other device must show
`arrived`. The first start of an easy-setup build writes `identity.json` and `members.<group>.json` in
`~/.local/state/meshcore/` (0600); an older build ignores them, so a rollback does not need to remove them.
Last run: `docs/experiments/2026-12-31-easy-setup-merge.md`.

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
| Python, env A (Python 3.12) | `python3 -m pytest` from the repo root | 636 passed x3 (2026-12-07, daemon running) |
| Python, env B (box-like, 3.13.17, websockets 15.0.1, no Pillow) | same, inside the 3.13 venv with `PYTHONPATH` unset (the ROS path breaks pytest) | 630 passed, 6 skipped (B17, no Pillow) x3 (2026-12-07, daemon running) |
| Acceptance S1 to S14 | `tests/acceptance/` (part of the above; marker `exploratory` is outside the frozen gate) | Pass; A7 partition is a load flake (B11) |
| Kotlin | `./android/gradlew -p android testDebugUnitTest` | 204 tests: 202 passed, 2 skipped (2026-12-24, JDK 21). Older: 112 tests: 110 passed, 2 skipped (2026-12-07; before that 107/105/2 in the 2026-12-06 launch-fix run, `feat/embedded-helper`; was 94/92/2 before it; skips: InteropTest needs its script, PairingTest's real-adb case needs `scripts/adb_pair_check.sh`). Needs `ANDROID_HOME` (`~/Android/Sdk`) if there is no `android/local.properties`. Same on `main` after the merge (2026-12-07) |
| Real `adb pair` vs our pairing code | `scripts/adb_pair_check.sh` | Paired; wrong code refused (2026-12-06, platform-tools 34.0.4). Sandbox adb server on port 5299, nothing touches the phone |
| Interop | `python3 scripts/android_interop_check.py` | Python received 4 of 4 on 3.12 and 3.13 |
| Process smoke | `python3 scripts/smoke_two_processes.py` | About 2 s, stdlib only, exit 0 = PASS (relay plus two members, file clipboard, hub kill and re-election) |
| Incoming feed, separate processes | `python3 scripts/incoming_feed_live_check.py` | About 2.5 min, exit 0 = PASS: relay plus laptop, tablet and phone daemons in a sandbox, file clipboards, slowed uploads; seven cases (one, three, a 15 MB image, `write_failed`, timed out then late, two senders, restart). `--case NAME` for one, `--serve` to keep the group up for a reader. The acceptance suite runs three quick cases (about 18 s) |
| Join, revoke, new key, end to end | `scripts/e2e_join.sh` | Passed 2026-12-24, about 11 s: three daemons on Xvfb, a throwaway group in a sandbox |
| The app's join against real nodes | `scripts/android_join_check.py -- ./android/gradlew …` (command in the file) | Passed 3 of 3 (2026-12-24) |
| Shared join values | `scripts/gen_join_vectors.py` makes `tests/vectors/meshcore_join_v1.json` | Read by the Python and the Kotlin tests |
| LAN discovery only | `python3 scripts/lan_check.py` | Needs a real LAN |
| xclip manual | `docs/xclip-manual-checklist.md` | Manual, on the real session |

The 3.13 venv from earlier runs is under `/tmp/w11c-sandbox.*/venv313`; `/tmp` can be cleared by a reboot, so a CC run may need to recreate it (pip: `websockets==15.0.1`, `cryptography`, `pytest`).

### Gates (a branch is "done" only when)

1. Full Python suite passes **three consecutive runs on both envs**, with exact counts recorded.
2. Kotlin build and unit tests pass; interop 4 of 4.
3. For anything touching the phone path: a real-device check over USB.
4. The experiment record is written (`docs/experiments/<date>-<name>.md`) with date, time, metadata, exact counts, bugs, and the revert commit.
5. STATUS.md and `docs/project/` updated in the same branch.

Flake rule: first prove it is timing (run the file alone many times, then under load), then fix the **test's** timing only. Never loosen product behaviour to make a test pass.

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

## 7. Control socket and `clipsync` CLI (on `feat/recopy-dedupe`)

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
* Until the branch is merged these do not exist on the other branches.
