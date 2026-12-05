# Installing the clipsync hub on the TV box

Prepared 2026-12-06. **Not installed yet.** Record:
[`docs/experiments/2026-12-06-tvbox-install-prep.md`](../../docs/experiments/2026-12-06-tvbox-install-prep.md).

**The box has no `sudo` and no `harsh` user** (checked 2026-12-06). You log in as `root` with
your SSH key; password login is off. So nothing asks for a password and nothing below uses
`sudo`. Everything here runs as full root, so read the dry run before applying.

What it does: installs `python3-websockets` and `python3-cryptography` from apt (apt also pulls
in `python3-bcrypt` and `python3-cffi-backend`; nothing else is upgraded or removed, per a
simulated install), adds the system user `clipsync`, puts the code in `/opt/clipsync`, the
config in `/etc/clipsync`, and a service that listens on `100.102.147.28:48765` only.
It does not touch `mcpproxyd`, Tailscale or any disk image. Pillow is not installed: the hub
never decodes images.

## Run these, in order, on the laptop

### a. Copy the bundle (with the hub token) to the box

The bundle is already built in `~/.config/clipsync/box/bundle`. It holds the token, not the
e2e key.

```bash
tar -C ~/.config/clipsync/box/bundle -cf - . | ssh root@100.102.147.28 'umask 077; mkdir -p /root/clipsync-install && tar --no-same-owner -xf - -C /root/clipsync-install'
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
   cd "$HOME/Documents/GITHUB PROJECTS/clipsync-lab" && python3 scripts/phone_configure.py ~/.config/clipsync/phone-box.toml --serial RZCX809Y0FT
   ```

4. Check text both ways. Then make the laptop daemon permanent with
   `deploy/clipsync-member.service` (its paths assume `~/clipsync-lab`; edit them).
5. Back out: stop the new daemon, start the old config, run `phone_configure.py` with
   `phone-test.toml`.

The laptop config keeps the laptop as a stand-in hub on its tailnet address (100.78.225.111)
when the box is away. The phone is given only the box address, so it does not follow the
laptop in that case.
