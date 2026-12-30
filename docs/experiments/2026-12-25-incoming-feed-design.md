# 2026-12-25: incoming-transfer status feed, design only

## Run

| Item | Value |
|---|---|
| Date, time (IST) | 2026-12-25, 12:46 to 12:54 |
| Work-queue item | `burn-clipsync-feed-design`, attempt 1 (light run: read, write and git only) |
| Model | Claude Opus 5.5 (Claude Code), unattended |
| Laptop | `harsh` (main laptop): Intel Core Ultra 7 155H, 16 cores / 22 threads, 23,445 MB RAM, Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Load at start | load average 5.78 / 3.80 / 2.72, 22 `claude` processes, MemAvailable 7,177 to 7,517 MB (a heavy run, gateway-crash-login, was working beside this one) |
| Repo, branch | clipsync-lab, `docs/burn-clipsync-feed-design` in worktree `clipsync-lab-wq-feed-design` |
| Base | `origin/main` `132b448` |
| Tools | git 2.43.0. Nothing built or run |

## Asked

Design only, for the queued runs `clipsync-incoming-status` (item 43) and
`win11clip-incoming-tiles` (item 44): the incoming-transfer status feed's wire format and
protocol, in `docs/design/incoming-status-feed.md`. No code.

## Done

* Read: `docs/project/` README, 02, 06, 13, 14; `docs/design/status-protocol.md`,
  `delivery-acks.md`; `clipsync/control.py` (subscribe has no arguments, 16 subscribers, 256
  queue); `07` (websockets 10.4 on the laptop, 15.0.1 on the box); items 43 and 44.
* Wrote `docs/design/incoming-status-feed.md`: layering, why the wire must change, wire frames
  (`coming_sub`/`coming_ready`, `state_coming`, `state_dropped`), the local feed on the existing
  `subscribe` stream (snapshot keys, the `incoming` event, states, reasons), timers, ordering and
  restart rules, Win11Clip link and unlink, security, versioning, open questions, undo, and a test
  plan (9 meshcore cases, 16 feed cases, a fake feed script for Win11Clip).
* Updated STATUS, `08`, `10` (open questions O17 to O19), `14` section 7 and `06` section 5 to point at it.

## Choices (each with its undo)

| # | Choice | Why | Undo |
|---|---|---|---|
| C1 | Local transport = new events on the existing control-socket `subscribe` stream | Built and live; backlog item 7 names it; stdlib; one socket to secure; `clipsync subscribe` is the test client (spec section 4.1 compares D-Bus, HTTP, a second socket, a file) | Spec section 11: drop the events and the three snapshot keys |
| C2 | Two early signals: sender announces before upload (`sending`), hub announces before forwarding (`forwarding`) | A state frame is one WebSocket message; neither side sees part of it. The hub signal works for today's Android app too | Remove `state_coming` phases; feed then starts at `writing` |
| C3 | Stable id = the clip's version `[wall_ms, counter, author]` as a string | Already the delivery-ack clip ID; survives resends, hub changes and restarts, so a tile comes back to life under the same id | Use a random id per entry (loses revive across restarts) |
| C4 | Sender order = `[wall_ms, counter]` from the version; cross-sender order = the last-writer-wins total order | Strictly increasing per sender; matches what ends on the clipboard | Add a separate per-sender sequence field |
| C5 | Exactly three end states as asked (`arrived`, `failed`, `timed_out`); "superseded" is a `failed` reason | Keeps the reader simple; reasons carry the detail | Promote `superseded` to its own state (v2) |
| C6 | No byte progress in v1 (`progress` reserved, `null`) | Whole-message transport on both sides; laptop websockets 10.4 | v2 with fragmented messages |
| C7 | Daemon owns the timers; readers only add `clipsync_restarted` | One source of truth; Win11Clip needs no clocks for the network | Readers could time out themselves |
| C8 | No content hash in the local feed in v1; match the arrived item by kind and a 3 s window | Keeps the status-feed "no hash" rule; open as Q2 | Add a local-only `sha256` on `arrived` |
| C9 | Wire names are generic (`state_coming`, not `clip_coming`) | 2026-12-18 rule: meshcore stays free of clipboard words | Rename (wire change, all devices) |
| C10 | Branch `docs/burn-clipsync-feed-design`, draft PR (the work queue's rule 6 overrides `13`'s "ready for review" default) | Item instructions | Close the PR, delete the branch |

Rules 14 (MD3 Expressive) and 15 (undo and redo) do not apply: no mobile UI and no undo is
designed here. Rule 16: flameshot-fast was not touched.

## Counts

Tests run: 0 (docs only, light run: no builds, no suites). Files added: 2. Files changed: 5.

## Bugs

None found or fixed (no code read beyond the control socket and docs).

## NEEDS_HARSH

* **Q1** (spec section 10): with two senders, an older clip that reaches the laptop after a newer
  one is dropped by last-writer-wins (`failed` `superseded`). Should it still go into Win11Clip
  history? Recommended: v1 reports it honestly; a v2 file hand-off keeps it if he wants that.
* **Q2** (rule change): may the local feed carry a hash of the arrived item (0600 socket, same
  user) to match it to its tile exactly? Only if Win11Clip can read the raw offered bytes.

## Not verified

Everything: this is a design. Timer values (spec section 5) are starting guesses, not
measurements (Q4).

## Revert

`git revert` the commits of this branch (docs only), or close the PR without merging.

## Done / To do / Next steps

* **Done:** spec, this record, running files, branch pushed, draft PR https://github.com/harshp2008/clipsync-lab/pull/4, tracker entry.
* **To do (build run, item 43):** implement wire (meshcore) then feed (clipsync) then
  `scripts/fake_incoming_feed.py`; tests M1 to M9 and F1 to F16; measure the timers on a quiet
  machine; Kotlin announce (Q3) in an Android run.
* **Next:** item 43 `clipsync-incoming-status`, then item 44 `win11clip-incoming-tiles`.
