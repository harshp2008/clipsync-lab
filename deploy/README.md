# Deployment files

The systemd units, and the installer for the TV box (`box/`). The test suite never runs `systemctl`; the units
are installed by hand (laptops) or by `box/install.sh` (the box).

## What is installed where

As recorded on `main` (latest record `docs/experiments/2026-12-24-deploy-main.md`, 2026-12-24 14:12 IST; later
runs on open PR branches may have changed the tablet). `docs/experiments/STATUS.md` is the running list.

| Device | What runs | From | Version | Unit |
|---|---|---|---|---|
| TV box `rk3188-box` (100.102.147.28) | hub (`role = "relay"`, group `family-a`) | `/opt/clipsync`, installed by `box/install.sh` | `555e929` | system unit `clipsync-relay` |
| Main laptop | member daemon | detached worktree `~/.local/share/clipsync-live-main` | `555e929` code (the worktree is at `132b448`, which adds docs only) | user unit `clipsync-daemon` (from `clipsync-member.service`) |
| Old laptop | member daemon (device `old-laptop`) | detached worktree `~/.local/share/clipsync-live` | `555e929` | user unit `clipsync-daemon` |
| Tablet (SM-X616B) | Android debug build | `adb install -r` | 2026-12-24 build (APK `64cec27c…`, = `main`) | the app's foreground service |
| Phone (A55) | Android debug build | `adb install -r` | 2026-12-18 fix-run build (APK `97a15b77…`, older than `main`) | the app's foreground service |

The live daemons run from their own worktrees so that a branch switch in the repo folder never changes them.

## Unit files

| File | Target | Notes |
|---|---|---|
| `clipsync-relay.service` | system unit (`/etc/systemd/system/`) | relay role; dedicated `clipsync` user |
| `clipsync-member.service` | user unit (`~/.config/systemd/user/`) | laptop daemon; runs as you, for the Wayland clipboard |

Both `ExecStart` lines use `python3 -m clipsync.daemon`, the entry point declared as
`clipsync = "clipsync.daemon:main"` in `pyproject.toml`. They assume this checkout is
at `/opt/clipsync` (relay) and `~/clipsync-lab` (member); edit the paths if yours
differ.

## Relay on a small always-on box

```bash
sudo useradd --system --home-dir /var/lib/clipsync --shell /usr/sbin/nologin clipsync
sudo install -d -o root -g clipsync -m 0750 /etc/clipsync
sudo install -o root -g clipsync -m 0640 examples/relay.toml /etc/clipsync/relay.toml
sudo cp deploy/clipsync-relay.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now clipsync-relay.service
```

Replace every `CHANGE-ME-...` in `relay.toml` first (`scripts/gen_secrets.py` prints
the tokens). The relay needs no `e2e_key`. Keep the token readable by the
`clipsync` group only; never commit it.

## Laptop member

```bash
mkdir -p ~/.config/clipsync ~/.config/systemd/user
cp examples/member-laptop.toml ~/.config/clipsync/member-laptop.toml
# edit the tokens/key/addresses, then:
sed "s|@REPO_DIR@|$PWD|" deploy/clipsync-member.service > ~/.config/systemd/user/clipsync-daemon.service
systemctl --user daemon-reload
systemctl --user enable --now clipsync-daemon.service
```

The daemon refuses to start while any `CHANGE-ME` placeholder remains. Secrets live
in `~/.config/clipsync/` with mode 0600.

## Exit codes and restarts

| Exit | Meaning | systemd |
|---|---|---|
| 0 | clean stop | not restarted |
| 1 | transport or startup error | restarted after 10 s |
| 2 | config or command-line error | restarted after 10 s |
| 3 | a listen TCP port is already taken | **not** restarted (`RestartPreventExitStatus=3`) |

After 10 starts within 10 minutes the unit stays failed (`StartLimitBurst`). Fix the
cause, run `systemctl reset-failed <unit>` (add `--user` for the member), then start
it. A taken LAN discovery port (UDP) is not an error: the daemon logs a warning and
runs without discovery.

## TV box

Use [`box/README.md`](box/README.md): an installer with a dry run, for Debian 13 on the
box. The box has no `sudo`, so the manual commands above are run there as root, without it.
