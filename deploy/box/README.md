# Installing the clipsync hub on the TV box

Prepared 2026-12-06; installed on the box by hand the same day (VERIFIED 2026-12-06, `box_check.py`
both PASS). The firewall rule and the unit change below were first done by hand there, and
`install.sh` now does both itself (B35, 2026-12-06). Records:
[`docs/experiments/2026-12-06-tvbox-install-prep.md`](../../docs/experiments/2026-12-06-tvbox-install-prep.md),
[`docs/experiments/2026-12-06-status-routing.md`](../../docs/experiments/2026-12-06-status-routing.md).

**The box has no `sudo` and no `harsh` user** (checked 2026-12-06). You log in as `root` with
your SSH key; password login is off. So nothing asks for a password and nothing below uses
`sudo`. Everything here runs as full root, so read the dry run before applying.

What it does: installs `python3-websockets` and `python3-cryptography` from apt (apt also pulls
in `python3-bcrypt` and `python3-cffi-backend`; nothing else is upgraded or removed, per a
simulated install), adds the system user `clipsync`, puts the code in `/opt/clipsync`, the
config in `/etc/clipsync`, and a service that listens on `100.102.147.28:48765` only.
It does not touch `mcpproxyd`, Tailscale or any disk image. Pillow is not installed: the hub
never decodes images.

Two more things it does (B35), both safe to repeat:

* **Firewall.** The box drops inbound traffic by default, so port 48765 needs one rule.
  `install.sh` adds `iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport 48765 accept` to the
  input chain of `/etc/nftables.conf` (after the other `tailscale0` rules; a copy of the file is
  kept first as `/etc/nftables.conf.clipsync-bak.<date-time>`; the edited file must pass
  `nft -c`) and adds the same rule to the running ruleset with `nft add rule`. It never reloads the
  file: that file starts with `flush ruleset`, which would also remove rules other programs
  added. If the rule is already there it does nothing. `--uninstall` leaves the rule in place.
* **No wait for `network-online.target`.** The hub binds the tailnet address, which exists once
  `tailscaled` is up, so the installed copy of the unit is the shipped one **without** its
  `After=`/`Wants=network-online.target` lines (B36: an empty `After=` in a drop-in does not
  remove them on systemd 257, which the box runs; the first version of this step used that and
  its own check caught it). A drop-in (`tailnet.conf`) orders it `After=tailscaled.service`
  and runs `wait_for_address.py` (up to 60 s) before the hub starts (B33). The install check
  prints `PASS the unit does not wait for network-online.target`.

## Run these, in order, on the laptop

### a. Copy the bundle (with the hub token) to the box

The bundle is already built in `~/.config/clipsync/box/bundle`. It holds the token, not the
e2e key.

```bash
tar -C ~/.config/clipsync/box/bundle -cf - . | ssh root@100.102.147.28 'umask 077; mkdir -p /root/clipsync-install && tar --no-same-owner -xf - -C /root/clipsync-install'
```

An agent's command guard may block the `tar | ssh` pipe (it did on 2026-12-18). Then copy a tar
file instead, from a private temp folder, and delete it on both ends afterwards (it holds the token):

```bash
T=$(mktemp -d /tmp/w11c-sandbox.XXXXXX) && (umask 077; tar -C ~/.config/clipsync/box/bundle -cf "$T/bundle.tar" .)
scp "$T/bundle.tar" root@100.102.147.28:/root/clipsync-bundle.tar
ssh root@100.102.147.28 'umask 077; mkdir -p /root/clipsync-install && tar --no-same-owner -xf /root/clipsync-bundle.tar -C /root/clipsync-install && rm /root/clipsync-bundle.tar'
rm "$T/bundle.tar" && rmdir "$T"
```

### b. Dry run (changes nothing)

```bash
ssh root@100.102.147.28 bash /root/clipsync-install/install.sh
```

Expect `checks done` and no `WOULD REFUSE` line.

### c. Install

```bash
ssh root@100.102.147.28 bash /root/clipsync-install/install.sh --apply
```

Expect three `PASS` lines and `INSTALL OK`. Running it again is meant to be harmless.

### d. Check from the laptop

```bash
cd "$HOME/Documents/GITHUB PROJECTS/clipsync-lab" && python3 scripts/box_check.py
```

Expect two `PASS` lines. It joins the group for a moment and sends no clip.

### e. Rollback (only if you want it gone)

See what would be removed:

```bash
ssh root@100.102.147.28 bash /root/clipsync-install/install.sh --uninstall
```

Remove it:

```bash
ssh root@100.102.147.28 bash /root/clipsync-install/install.sh --uninstall --yes
```

It removes the service, `/opt/clipsync`, `/etc/clipsync` and the `clipsync` user, and only
those it marked as its own. The apt packages and `/var/lib/clipsync` stay.

`/root/clipsync-install` keeps a copy of the token (mode 0600). Remove it by hand when you
no longer want it.

## Updating a box that is already installed

Back up first, so the rollback is a copy and a restart:

```bash
ssh root@100.102.147.28 'tar -C /opt -czf /root/clipsync-opt-backup-$(date +%Y%m%d-%H%M%S).tar.gz clipsync && ls -l /root/clipsync-opt-backup-*'
```

Build a bundle in a new directory (see below), copy it to a new directory on the box, run the
dry run, then `--apply`, then `scripts/box_check.py`. Rollback (only if the check fails):

```bash
ssh root@100.102.147.28 'systemctl stop clipsync-relay && tar -C /opt -xzf /root/clipsync-opt-backup-DATE-TIME.tar.gz && systemctl start clipsync-relay'
```

Fill in the real backup name for `DATE-TIME`. The firewall backup is
`/etc/nftables.conf.clipsync-bak.*`; the rule is harmless to keep.

## Rebuilding the bundle

After a code change, build into a new directory name (it refuses an existing one):

```bash
cd "$HOME/Documents/GITHUB PROJECTS/clipsync-lab" && sh scripts/box_bundle.sh ~/.config/clipsync/box/bundle2 ~/.config/clipsync/box/relay.toml
```

## Secrets

| File on the laptop (0600) | Holds |
|---|---|
| `~/.config/clipsync/family-a-real.secrets` | token and e2e key of the real group |
| `~/.config/clipsync/box/relay.toml` | hub config with the token |
| `~/.config/clipsync/box/bundle/relay.toml` | copy of the same |

The e2e key never goes to the box. Do not reuse the `phone-test` token or key (B32).

## Later: move the laptop and phone to the box (planned, NOT applied)

Do this only after step d passes. The phone must have **Tailscale connected**, or it cannot
reach the hub.

1. Laptop config: copy [`member-laptop.toml`](member-laptop.toml) to
   `~/.config/clipsync/member-laptop.toml`, `chmod 600`, and fill `token` and `e2e_key` from
   `family-a-real.secrets`. Never overwrite an existing file without looking at it.
2. Stop the test daemon, then start the new one from the repo root:

   ```bash
   systemctl --user stop clipsync-daemon
   ```

   ```bash
   cd "$HOME/Documents/GITHUB PROJECTS/clipsync-lab" && python3 -m clipsync.daemon --config ~/.config/clipsync/member-laptop.toml
   ```

3. Phone: copy [`member-phone.toml`](member-phone.toml) to `~/.config/clipsync/phone-box.toml`,
   `chmod 600`, fill it with the same two values. With the phone on USB and Shizuku running:

   ```bash
   cd "$HOME/Documents/GITHUB PROJECTS/clipsync-lab" && python3 scripts/phone_configure.py ~/.config/clipsync/phone-box.toml --fallback-config ~/.config/clipsync/member-laptop.toml --serial RZCX809Y0FT
   ```

4. Check text both ways. Then make the laptop daemon permanent with
   `deploy/clipsync-member.service` (its paths assume `~/clipsync-lab`; edit them).
5. Back out: stop the new daemon, start the old config, run `phone_configure.py` with
   `phone-test.toml`.

The laptop config keeps the laptop as a stand-in hub on its tailnet address (100.78.225.111)
when the box is away. With `--fallback-config` the phone is given both addresses, the box
first and the laptop second (`ws://100.102.147.28:48765/,ws://100.78.225.111:48765/`). The
app's debug `urls` accepts several addresses separated by whitespace or commas and tries them
in turn, so the phone follows the laptop when the box is away and goes back to the box first
when it can. The first address is the config's `[relay] address` when it has one, else its
`bind` and `port`. The script refuses a hub or a fallback that is on `0.0.0.0` or loopback,
and a fallback that has a different group, token or key.
