# 06. Laptop daemon, clipboard backends, Win11Clip

## 1. The laptop daemon

`clipsync` (console script) or `python3 -m clipsync.daemon --config <file>` from the repo root.
The same command runs a **relay** when the config says `role = "relay"`. Config is TOML (see
`examples/` and `docs/project/11-operations-testing-and-deploy.md`). Important: run it from inside
the repo folder, otherwise `No module named clipsync`. (`pip install --user -e .` is refused by
Ubuntu 24.04's Python: `externally-managed-environment`.)

Setup (2026-12-24, `docs/design/easy-setup.md`): `scripts/install.sh` installs what is missing and runs
`clipsync join`, which shows a code, writes the config and the user unit. On a device of the group: `clipsync approve`.
Also `clipsync setup --new-group NAME` (first device), `devices`, `revoke DEVICE`, `join --again`, `doctor`.
Setup is in the terminal; there is no window for it.

Start (2026-12-24, B68, decision 27 in `10`): what is on the laptop's clipboard when the daemon
starts is not a copy. It is held until the hub has answered; if the group already has a clip,
that one is put on the laptop and the old clipboard is not sent. Copy it again to send it.

Behaviour (DONE and TESTED): re-copy rules and the `ignore-next` / `send` commands (`03` section 4); resilient loop (relay down at startup is not fatal; back-off with
jitter; one warning per failure; clean exit on SIGINT/SIGTERM; `--once` is fail-fast and
prints JSON stats), mesh mode with preferred relay and election, state channel transport,
auto backend, image shrinking, large-image write via `wl-copy`, port-in-use preflight (one line naming the port and holder, then exit 3 for a taken hub TCP port, which systemd does not restart; config errors exit 2; see exit codes in `11`), a taken UDP discovery port only warns.

## 2. Why the clipboard backend choice is not trivial (GNOME Wayland)

GNOME's compositor (Mutter) does **not** implement the wl-clipboard data-control protocol.
`wl-paste` polling falls back to the normal data device: every poll opens a transient window
(taskbar flicker) and can hang or return stale data, because Wayland only delivers selection
data to a focused client. XWayland's bridge (`xclip`) returns in milliseconds with no flicker
and no focus requirement. Hence automatic selection at daemon start (logged once at INFO):

1. `xclip` if `XDG_SESSION_TYPE == wayland`, `xclip` on PATH and `DISPLAY` set;
2. `wayland` (`wl-paste`/`wl-copy`) if both are on PATH;
3. `xclip` on X11;
4. otherwise exit code 2 with a clear message.

Force one with `clipboard_backend = "wayland" | "xclip" | "auto" | "file"` (`file` is for tests
only and needs `clipboard_file`). Text on xclip was verified on the real laptop 2026-10-30.
Known xclip limit: images of about 1 MiB or more cannot be served; the daemon writes those with
`wl-copy` (B19, fixed).

Echo caveat: a normalising clipboard manager between your write and the next read can change
the bytes, which breaks hash-based echo suppression (B20/echo hole). Win11Clip is the manager
we care about and must keep image bytes verbatim.

## 3. What clipsync ignores / limits on the laptop

* Text up to 1,000,000 bytes; images up to 6,000,000 bytes after shrinking (needs Pillow,
  apt `python3-pil`; without it the image is not sent and the log says why; a "too large"
  notification is still a to-do).
* Formatted text: a Win11Clip paste of formatted text comes out as plain text (Win11Clip limit).
* **File copies (BUILT, TESTED 2026-12-05 with Nautilus 46.4 in a virtual display):**
  ignored silently, with no error and no file name in any log. The rule: an offer of
  `x-special/gnome-copied-files` with no image is a file copy, **even though Nautilus also
  offers the full file paths as plain text** (B22); an offer of only `text/uri-list` naming
  local files is one too. A `text/uri-list` of web links still syncs. A file manager that
  offers paths as text *without* the GNOME marker is not recognised (Dolphin and the desktop
  icons extension: not checked). File transfer is a separate explicit action later (`10`).
  Keeping file copies out of clipboard *history* is Win11Clip's job, not clipsync's.
* **No secret filtering.** clipsync does not protect passwords or secrets: a copy from a
  password manager syncs like any other, whether or not it carries a hint such as
  `x-kde-passwordManagerHint`, and `clipsync send` sends it too. Clips are encrypted end to
  end between your own devices. History paste is still covered by `ignore-next` (section 5).

## 4. Win11Clip (separate repo, separate chat)

Repo: `~/Documents/GITHUB PROJECTS/Win11Clip` (github.com/harshp2008/Win11Clip). A Windows 11
style (Win+V) clipboard history manager for Ubuntu GNOME Wayland that Harsh builds himself.

Technology: Tauri app, Rust backend using `arboard 3.7.0` and a uinput virtual keyboard to
paste, a web frontend that sends invoke args, plus a GNOME Shell extension bridge. Facts
that matter for integration:

* `St.Clipboard.set_content` takes a **single MIME type**, and Mutter takes the clipboard over
  when the handle drops, so **tagging a clipboard write (to mark "this came from device X")
  does not survive on the clipboard itself**. A source-device tag therefore has to travel on a
  side channel between clipsync and Win11Clip (see section 5), not inside the clipboard.
* Known limits: formatted text pastes as plain text; images over about 16 MB silently fail
  to reach the clipboard.
* Diagnosis run 2026-12-05 (`docs/experiments/2026-12-05-paste-diagnosis.md` in that repo, branch
  `fix/paste-diagnosis`, commits `0e678a4`, `36fc739`, not pushed): the **Shift+Enter terminal
  paste bug** came from a `shift_held` versus `shiftHeld` argument mismatch; fixed and
  confirmed working after installing a built deb. The **original paste failure (B20 in the
  Win11Clip tracker: terminal or not?) is still unreproduced.** CC left test entries in his
  Win11Clip history; Harsh to delete them.

## 5. clipsync to Win11Clip integration (both sides built 2026-12-05; Win11Clip build not installed)

### The `ignore-next` contract (what Win11Clip must do)

1. Before every history paste, run `ignore-next` and **wait for it to exit**.
2. Only then set the clipboard, within `ignore_next_window` (3 s).
3. Paste. Do not call it for a copy that should sync, nor when the item to paste is already
   the one on the clipboard (nothing would change and the arm would hit the next real copy,
   B23).
4. Exit codes: 0 armed (also returned, doing nothing, when `repeat_suppression = "off"`),
   2 no daemon running, 4 other. **Paste anyway on any code**: clipsync being off must never
   break pasting.
5. One call covers one clipboard change. If Win11Clip sets the clipboard twice for one paste
   (for example to restore the old content), it must call before each set.

How to call it:

| Command | Whole-process time measured on the laptop |
|---|---|
| `python3 -m clipsync.cli ignore-next` | 41 to 47 ms |
| `clipsync ignore-next` / `python3 -m clipsync.daemon ignore-next` | 110 to 124 ms (Python import time) |

The socket round trip itself is 5 to 10 ms. A Rust caller could also speak the socket
directly: connect to `$XDG_RUNTIME_DIR/clipsync/control.sock` (or `$CLIPSYNC_CONTROL_SOCKET`),
send `ignore-next\n`, read one line `<code> <message>`.
For a `clipsync` command on `PATH`, link the wrapper (it runs `python3 -m clipsync.cli` from the
checkout, so it is as fast as the first row):

```bash
ln -s "/home/harsh/Documents/GITHUB PROJECTS/clipsync-lab/scripts/clipsync-cli" ~/.local/bin/clipsync
```

**Win11Clip side: BUILT 2026-12-05** on its branch `feat/clipsync-ignore-next` (`d58d33c`), with a
setting, a 150 ms limit and every failure ignored. Checked with the real clipboard and phone
through the code path; **not installed**, so not yet seen from the popup.

### Still planned (DECIDED goals, not built)

1. **Right-click on an item: "Send to devices"** running `clipsync send`; **Ctrl+Enter** as the
   shortcut. This is the explicit "resend an old item" action that avoids the complex
   Ctrl+click combos Harsh rejected ("too much to memorize for the average Joe"). Check what
   menus already exist before adding. `send` sends what is on the clipboard, so put the item
   there first (after `ignore-next`, so it is sent once).
2. **Source-device tag:** show which device each item came from (pain point 4). Needs a side
   channel from the daemon to Win11Clip because clipboard tags do not survive. Not designed in detail yet (IDEA);
   the incoming feed below names the sender of each arriving item, which covers items synced while Win11Clip is linked.
6. **Placeholder tiles for items still arriving** (BUILT 2026-12-30 on `feat/incoming-signal` here and in
   Win11Clip, PR #23; not installed): Win11Clip reads `incoming` events from `clipsync subscribe`; spec
   `docs/design/incoming-status-feed.md`. A 5.9 MB image from a phone shows its tile 0.64 s after the copy
   (median of 10 sandbox runs, 9 within 1 s) and the image takes its place. clipsync stays optional for Win11Clip.
   2026-12-31 (branch `clipsync-incoming-status`, on top of `main`): the reader's rules are written down and
   built as `clipsync incoming` (`docs/design/incoming-feed-readers.md`), and every case Harsh asked for also
   runs with separate daemon processes (`scripts/incoming_feed_live_check.py`, `--serve` for Win11Clip's run).
3. **No UI clutter** in Win11Clip.
4. Win11Clip should hold only text and images; file copies show nothing.
5. Every other clipboard manager (Gboard history, third-party Linux managers) cannot be
   modified; by Harsh's rule the default there is "copy always syncs".

## 6. Re-copy bug (the reason for the above)

Situation: with Win11Clip, picking an old history item on the laptop re-copies it and it syncs
to the phone, where nobody wanted it (one-way, Win11Clip to phone). The same happens in
reverse with Gboard history on the phone. Cause: pasting from a history manager and copying the
same item again produce identical clipboard events. Rules and design: `03` section 4. Status:
the daemon side is built on `feat/recopy-dedupe` (not merged, verified with the phone 2026-12-05); the laptop-to-phone direction is
fixed once the new Win11Clip build is installed and the wrapper is linked (section 5). The Gboard direction cannot be fixed.
