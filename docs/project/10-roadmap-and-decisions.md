# 10. Roadmap and decisions

Four lists: decided, open, superseded, next steps. When a decision changes, move the line
and say why. Never delete history silently.

## 1. Decided (do not re-argue without new facts)

| # | Decision | Why | Source |
|---|---|---|---|
| 1 | meshcore (generic network) is separate from clipsync (the app). meshcore never imports clipsync | Reuse for other apps; testable alone | 02 |
| 2 | One relay-only hub on the TV box (rk3188-box); a device takes over if it dies | Always on, cheap, never holds the key | 04 |
| 3 | E2E Fernet key per group; the hub only forwards ciphertext | Hub compromise leaks metadata, not clips | 02 |
| 4 | The clipboard is one value per group (LWW register, HLC version) | Simple, heals split brain, no consensus | 02, 04 |
| 5 | The sort is the merge. No "larger fragment is the reference" rule yet | Deferred on purpose; tests decide | 04 |
| 6 | Election key `(has_perm, perm, has_temp, temp_rank, device_id)`; `will_hub=false` removes a device | Deterministic everywhere | 04 |
| 7 | Copying always syncs; the only exception is equal to the current top clip; pasting never syncs | Harsh's rulings (re-copy rules) | 03 |
| 8 | `repeat_suppression`: exact (default) / memory (opt-in) / off; `clipsync send` bypasses | See 03 | 03 |
| 8b | **No secret/sensitive filtering on any device** (Harsh, 2026-12-05; replaces the same-day laptop skip and the Android flag skip). No content or source-app guessing | Only some apps mark secrets; a partial protection misleads | 01, 09 |
| 9 | Android: Shizuku helper plus own Kotlin app (D1, D2), QS tile as the floor | Background clipboard reads are blocked | 05 |
| 10 | Mom's phone gets Quick Settings tiles only (D4) | No Shizuku for her | 05 |
| 11 | Images move as `content://` URIs; shrink above 6,000,000 bytes before send | Binder limit; phone side cap | 05 |
| 12 | Laptop backend: xclip via XWayland; `wl-copy` for images of about 1 MiB or more | Mutter lacks data-control; B19 | 06 |
| 13 | Files ("Quick Share") are a separate explicit action, never the clipboard channel | Clipboard managers only show text and images | 06 |
| 14 | Naming service: ship it, don't host it; running without it is first-class | Avoid a service to maintain | 04 |
| 15 | Offline copies: keep latest-value-only; older offline copies are skipped, not resurrected (S3) | No history replication | 03 |
| 16 | Tests decide design arguments (executable scenarios on pure functions) | DeepSeek flipped three times | 12 |
| 17 | Win11Clip must call `ignore-next` before it sets the clipboard for a paste. Built 2026-12-05 on Win11Clip's branch, not installed. It does not call when the item is already on the clipboard (B23) | Else pasting would sync | 06 |
| 19 | A file-manager copy is ignored even though it also offers the paths as text (2026-12-05, CC: simplest reading that keeps decision 13; Harsh to confirm) | Nautilus 46.4 offers both; syncing the text would send full paths | 06 |
| D3 | apt-install `python3-websockets` and `python3-cryptography` and add a `clipsync` system user on the box (approved by Harsh, 2026-12-06) | The hub needs them | 11 |
| 18 | CC records every run as an experiment under `docs/experiments/` | Traceability | 13 |
| 20 | The hub assigns each device an identity colour (palette index 0 to 5: purple, teal, coral, pink, crimson, brown) on first sight, forever; never blue, green, yellow or grey (2026-12-06, from the status-routing prompt; the names crimson and brown are CC's picks) | The UI reserves those four for the current device, the two lanes and the hub banner | `docs/design/status-protocol.md` |
| 22 | Built-in helper (2026-12-06, from the embedded-helper prompt): clipsync starts its own `app_process` helper as shell through its own Wireless-debugging adb client (pairing + TLS connect); no Shizuku app, no root, no runtime adb library; Android 11+; Compose + Material 3 only for the wizard and diagnostics. The old Shizuku path stays behind "Use the old Shizuku app instead" until Harsh confirms | Shizuku needs a restart after every reboot; libraries were missing pairing or LGPL | `docs/design/embedded-helper.md` |
| 23 | Launch fix decisions (2026-12-06, launch-fix run): the launch command goes first and `pm grant` after it; the client reads the shell to its end (15 s cap) and treats a missing `launched=1` as a failure; `pkill` only for a helper not attached within the attach timeout; a paired phone's dead helper stays in `Starting` and retries (`NeedsPairing` only for a real adbd authentication failure); the wizard resumes from live checks, the saved step only covers pages without a requirement; main screen shows plain "Helper running" with no set-up button, "Re-run setup" under Settings. UI look is a later prompt | B45 and the stuck-onboarding report from the first real run | 03, 09 |
| 24 | Delivery acks are opt-in and versioned (v1): an ID only, sent after the clipboard write; one resend, then wait for reconnect; only the latest own clip; 10 min limit. Incoming clips wait (5 s at most) for a reattached helper to read the clipboard first. A tablet is `phone` + `subkind` on the wire (2026-12-08) | Lost clips and gap copies were silent; older peers must keep working | `docs/design/delivery-acks.md` |
| 21 | Routing rules and pause live in a state file, not in `config.toml`; a rule is on by default; the sender sets an optional `to` list and the receiver also drops what it switched off (2026-12-06) | A UI changes them at run time; the hub is not trusted for this | `docs/design/status-protocol.md` |
| D9 | The hub does not deflate frames per receiver (`compression=None`); approved by Harsh 2026-12-18 03:48 | Deflate ran at about 1.8 MB/s per receiver, one after another; 8 MB went from 36 s to 13 s | `2026-12-18-fix-run.md` |
| 25 | `meshcore/` is a reusable sync library with no clipboard dependency; new networking work goes there (Harsh, 2026-12-18) | He wants it for notification sync, file sync and other projects. Existing leaks are listed in `2026-12-18-fix-run.md`, not yet refactored | 14 |
| 27 | **Behaviour change (Harsh approved 2026-12-23, built 2026-12-24): a starting laptop daemon does not put its old clipboard over the group's clip (B68, was O13).** At start the clipboard is held until the hub has answered (its first roster, which it sends after the stored clip). If the group already has a clip, that one wins and the laptop sends its own clipboard only after it changes; if the group has none (a restarted box), the old clipboard is sent. Accepted cost: something copied on the laptop while clipsync was off is not sent. A hub without the status feed never answers, so there the old clipboard is not sent either. Code in `clipsync/` only (`engine.py`, `state_transport.py`) | Starting the daemon replaced the phone's newest clip in 18 of 20 local starts | `2026-12-24-startup-failback-tablet.md`. **Undo:** `git revert 4e3e1bc` |
| 28 | **Behaviour change (Harsh approved 2026-12-23, built 2026-12-24): a device that is its own hub with no other device attached goes back to the preferred hub without the 30 s debounce, and checks for it every 2 s instead of every heartbeat (was O14).** With any other device attached, and when falling over to its own hub, the 30 s wait and the 10 s heartbeat stay. Code in `meshcore/` only (`election.py`: `alone` callback, `ALONE_CHECK_S`; `coordination.py`: `HubTracker.observe(immediate=)`; `node.py`, `hub.py`: `online_ids`) | After a drop of more than a minute a clip took 37 to 38 s; now about 1 s (0.99 and 1.00 s, record) | `2026-12-24-startup-failback-tablet.md`. **Undo:** `git revert f9378f7 b96835d` (the 2 s check alone: `git revert f9378f7`) |
| 26 | Connection checks (CC, 2026-12-23, can be undone): the attached hub is asked on the open connection; a link that is completely silent for 2 s during a check is dropped; the hub gives up a silent device after about 7 minutes; a clip still uploading is not resent; a failed clipboard write is retried for about 31 s | B53, B58, B64, B65, B66 | `2026-12-23-timing-bugs.md` |
| 29 | Easy setup (CC, 2026-12-24; merged into `main` 2026-12-31; each choice E1 to E10 with its undo is in the design): the new device shows a code and a device of the group types it; P-256 key exchange proved by the code; every hub is a meeting point; a signed device list; removing a device gives the group a new token and key; the manual config keeps working | Adding a device must be one step, with no copying of keys | `docs/design/easy-setup.md` |

## 2. Open (waiting on Harsh or on evidence)

| # | Question | Recommendation | Needs |
|---|---|---|---|
| O1 | Offline-rejoin: is a bounded catch-up of the last few text items enough, or full history merge incl. images? | Bounded text-only catch-up (past hour, no images), behind a setting; no full history replication | Harsh |
| O2 | Age limit on the hub's stored value (so a very old value does not replace everything hours later) | 10 minutes proposed. HLC already makes an older offline copy lose to a newer one; this only covers a stale value on a restarted hub | Harsh |
| O4 | Challenge-response auth to fix B4 | Do before the hub is reachable beyond the tailnet | Design |
| O5 | "Too large" notification for images that cannot be shrunk | Add | Android work |
| O7 | Where the source-device tag travels (Mutter drops tags) | Side channel, not clipboard tags | Win11Clip |
| O8 | Fragment-size merge rule | Only if a real split-brain case needs it | Evidence |
| O9 | Laptop: react to clipboard change events instead of polling content (B23) | Only if the 3 s window or the unseen re-copy bothers in use; it is a new subsystem | Harsh |
| O11 | Remove the Shizuku path and the Shizuku-API dependency? | Only after the built-in helper ran through a reboot and a new network on the phone | Harsh (needs-Harsh list in `2026-12-06-embedded-helper.md`) |
| O12 | Turn on R8 for release (APK 3.4 MB -> 21.6 MB unminified after Compose) | Yes, as its own change with a phone check (reflection in the helper is `@Keep`) | CC |
| O13 | ~~A starting laptop daemon sends its old clipboard over a newer clip (B68)~~ | Approved by Harsh 2026-12-23; **moved to Decided 27** (built 2026-12-24) | done |
| O14 | ~~After more than about a minute offline a clip takes 37 to 38 s~~ | Approved by Harsh 2026-12-23; **moved to Decided 28** (built 2026-12-24) | done |
| O15 | After a reconnect the hub sends its stored clip again, also to a device that has it | Send the known version first (wire change) | Harsh |
| O16 | `2be5dab` changes the timing of 8 tests; the flake rule allows 3 | Keep it: 6 of them fail with a slow hub | Harsh |
| O17 | Incoming feed (2026-12-25): with two senders, an older clip that reaches the laptop after a newer one is dropped by last-writer-wins. Still put it in Win11Clip history? | v1 reports it as `failed` `superseded`; a v2 file hand-off keeps it if wanted | Harsh (`incoming-status-feed.md` Q1) |
| O18 | Incoming feed: may the local feed carry a hash of the arrived item to match it to its tile exactly (0600 socket, same user; breaks the feed's "no hash" rule)? | Start with a kind + 3 s window match; add the hash only if Win11Clip can read the raw offered bytes | Win11Clip run, then Harsh (Q2) |
| O19 | Incoming feed: the Android app does not announce its sends, so phone images get a tile only when the hub forwards | DONE 2026-12-30 on `feat/incoming-signal`: the app sends `state_coming` before each state frame once the hub says `coming_ready` | CC (Q3) |
| O10 | Is plain text made only of `file:` paths, with a file list beside it, a file copy (B28)? | Yes: skip it, as with the GNOME marker | Harsh |

## 3. Superseded

| Old idea | Replaced by | Why |
|---|---|---|
| Chat spec of the coordination layer (two sources of truth) | `docs/experiments/coordination-v2.md` | Chat spec duplicated state |
| Single-relay mode (legacy `relay_server`, `peer.py`) | meshcore groups | B6, to delete in P7 |
| Port 8765 | TCP 48765 / UDP 48766 | B1 |
| Android reads clipboard in background | Shizuku helper | OS limit |
| Clipboard tags to carry the origin device | Side channel | Mutter takes over the clipboard |
| Re-copy silently ignored | Rules 1 to 3 | Harsh's rulings |
| O6: stable `contentId` for images (B20) | The phone compares the bytes before converting (2026-12-05) | Smaller fix |
| O3: re-issue the re-copy prompt with the file-copy rule | Done 2026-12-05: the prompt was run (`feat/recopy-dedupe`) | Built |

## 4. Next steps (in order)

1. **Re-copy dedupe: DONE on `feat/recopy-dedupe`; real-phone check a to f passed 2026-12-05.** Win11Clip calls `ignore-next` (built 2026-12-05; install owed).
2. Harsh finishes his checks: four real-app image checks, the Gboard test, remaining device tests, and removes CC's test entries from Win11Clip history.
3. Merge: DONE 2026-12-06 into local `main` (`d3a5160`), not pushed.
4. TV-box install: DONE and checked 2026-12-06. Laptop is on it; **the phone is not moved yet** (migration below).
5. Mom's Quick Settings tile.
6. Win11Clip: right-click "Send to devices" and Ctrl+Enter (`ignore-next` before paste is built).
7. Files and contacts (Quick Share).
8. Device-graph UI (panel).
9. Self-contained helper (no Shizuku restart after reboot): **built 2026-12-06 on `feat/embedded-helper`** (not merged); launch hang-up bug B45 fixed and the app's own wireless-debugging launch, auto-restart and force-stop resume seen on the phone 2026-12-06; helper process checked on the phone over USB; the app's own pairing/connect, wizard and boot need Harsh.
10. Cleanup P7 (B6) and the auth fix (B4).
11. Cross-OS later.

Built 2026-12-06 on `feat/status-routing` (not merged): the per-device send/receive switches and the pause switch (daemon side only), and the status feed for the device-graph UI. Still to do: the Android side (`kind`, `status_sub`, `to`, the switches), the graph UI, a forget-device command. Decide whether to merge `feat/status-routing`.

**2026-12-18:** `fix/image-sync-and-ui` is built, reviewed and fixed (not merged). Next for it: Harsh's merge
decision; his 2 hand paste checks; the echo test on the new build (reaches the A55, needs his word). Ideas he gave
for later are in `14-backlog.md` (hybrid direct/hub, laptop as hub, hotspot mode, Bluetooth pairing, catch-up log,
Win11Clip tile, PixelBoard bridge); none is built. A real 16 MB phone send needs a wire change (chunks or no base64).

**2026-12-24:** `fix/image-sync-and-ui`, `fix/timing-bugs-2026-12-23` and `fix/startup-failback-2026-12-23` are merged
into `main` (O13 and O14 built as decisions 27 and 28). Next: update the laptop daemon, the box hub (B58, B64) and the A55
to `main`; then the wire-format run (O15); the easy-setup run.

**2026-12-24 (easy setup):** `feat/easy-setup` is built and tested, not merged. Next: Harsh's merge decision; update the
box hub first (an old hub answers a join with 403), then the laptops and the phones; then approve and remove from the
app, a QR scanner, and an install run on a fresh machine.

**2026-12-31:** `feat/easy-setup` merged into `main` and deployed in that order (box hub, Main laptop, OLD-LAPTOP;
`docs/experiments/2026-12-31-easy-setup-merge.md`). Next: a real join through the box, the A55's app, B82 and B85.

**2026-12-23:** `fix/timing-bugs-2026-12-23` is next after `fix/image-sync-and-ui`: Harsh's merge decision and O13 to O16;
then update the laptop daemon (ends B58 on the box) and the box hub (B64), and build and test the Android part.

Gateway (MCP) items are tracked separately in `~/Documents/project-tracker.md`.

### Moving to the box hub (laptop done 2026-12-06; phone not yet)

After `scripts/box_check.py` passes: the laptop and phone get the new group's token and e2e key, hub
`100.102.147.28:48765`, group `family-a`. Laptop binds its tailnet address 100.78.225.111; templates
`deploy/box/member-laptop.toml` and `member-phone.toml`; steps in `deploy/box/README.md`. The phone must
be on the tailnet. The `phone-test` token and key are retired (B32).

## 5. How to change this file

* Add a row with the date and the reason.
* A decision that moves to Superseded keeps its old row text.
* If a decision needs Harsh, explain it in plain words with a concrete example first (his rule).
