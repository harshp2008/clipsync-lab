# 2026-12-25: planning run (build plan for the device graph, the sync layer, PixelBoard, TUI)

Done by Claude Code (Opus 5.5), unattended, work-queue item `clipsync-plan`, attempt 1.
Brief: Harsh's message of 2026-12-25 14:21 IST (`~/.local/share/work-queue/briefs/clipsync-vision-2026-12-25.md`).
Result: [`../project/15-build-plan.md`](../project/15-build-plan.md).

**Read and plan only.** No product code changed. The only things run were the Python suite on `origin/main`,
Win11Clip's own sandboxed clipsync check, and a probe for the loading tile, all in a throwaway sandbox.

## Run

| What | Value |
|---|---|
| Date | 2026-12-25 |
| Start / end | 14:53 IST / 15:13 IST |
| Laptop | main laptop, hostname `harsh` |
| CPU | Intel Core Ultra 7 155H, 16 cores, 22 threads |
| RAM | 22 GiB |
| OS | Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo | `clipsync-lab`, branch `docs/clipsync-plan` (from `origin/main`) |
| Base commit | `132b448` (origin/main) |
| Head commit | `146a5c1` (the plan), then this record's last edit (the branch tip) |
| Worktree | `/tmp/w11c-sandbox.AadkU9/wt` (a sandbox from `mktemp`; the main checkout was not switched) |
| Tools | Python 3.12.3, pytest 7.4.4, websockets 10.4, cryptography 41.0.7 (system), Pillow 10.2.0, python-xlib 0.33 (installed into the sandbox only), OpenJDK 25.0.5.1, git 2.43.0, gh 2.45.0, Claude Code 2.1.358 |
| Win11Clip used | harness from `origin/feat/emoji-clipsync` (`08c98d3`), binary copied from the finished emoji run's worktree build (`3b8fa8b`, built 2026-12-25 04:04, sha256 `9d1ceb745ffcc1bf…`) |
| Not touched | live clipsync daemon (pid 2570219), installed Win11Clip, box, A55, tablet, `~/.config/clipsync`, `family-a`, other runs' worktrees (only a binary was copied out of one) |

## Done / To do / Bugs (kept from the start of the run)

**Done**
1. Read the brief, the handbook (01, 08, 10, 13, 14), `status-protocol.md`, `coordination-v2.md`, the four open draft
   PRs (#1 UX audit, #2 small bugs and hub-failure tests, #3 M3 audit, #4 incoming feed design) and `feat/easy-setup`.
2. Checked what is built, in code (section "What is really built").
3. Win11Clip loading tile tested end to end in a sandbox (section "Win11Clip loading tile").
4. Python suite on `origin/main` (section "Tests").
5. Checked M3 Expressive and Compose Material 3 versions, UScreen Pro's green, PixelBoard's upstream.
6. Wrote `docs/project/15-build-plan.md`, linked it from the README and the handbook index.

**To do**: none left for this run (see the plan for the next runs).

**Bugs found**: see section "Bugs and findings".

## What is really built (by code, on `origin/main` 132b448)

| Area | Built today | Evidence |
|---|---|---|
| Sync layer, laptop and box | `meshcore/` (6,7xx lines: node, hub, link, election, coordination, delivery, discovery, status, addressing, config, crypto) and `clipsync/` on top. `meshcore` never imports `clipsync` (test). Clipboard words still in the wire (`clip_held`, `clip_ack`, `clip_id`) and the model is "one latest value per key" | `14-backlog.md` section 0, code |
| Event channel (queue, ttl) | **not built** | `coordination-v2.md` 2 is a design |
| Hub failover, Python | election, 30 s debounce, failback to the preferred relay, alone-on-own-hub failback in 2 s | TESTED on loopback; PR #2 adds `tests/test_hub_failure.py` (dies mid-transfer, comes back, split in two halves), not merged |
| Phone as a hub | **not possible**: the app is a client only. Its hello always says `will_hub=false` (`android/.../wire/Wire.kt:212`); there is no server and no election in Kotlin (`HubClient.kt:44` says so) | code |
| Android part 6 of `status-protocol.md` | step 1 half done (the hello says phone or tablet). **Not built:** `status_sub`, `status_roster` / `status_flow` parsing, the remembered roster, reading `to` on state frames, send/receive switches and pause, the graph | no `status_sub` anywhere under `android/` |
| Android UI | main screen is platform Views (PR #3, finding G4); Compose + Material 3 only for the helper wizard, diagnostics and Tailscale setup; Compose BOM `2025.09.00`; dynamic colour, not the green | `android/app/build.gradle.kts:67`, PR #3 |
| Laptop side | daemon, status feed, `status`, `subscribe`, `rules`, `pause` on the control socket | TESTED, VERIFIED live 2026-12-06 |
| Laptop UI | **none** (CLI only) | |
| Easy setup | join with a code, approve, signed device list, revoke with a new key, `install.sh`, Android "Join a group" | on `feat/easy-setup`, not merged; tablet check passed 2026-12-24 |
| LAN / hotspot | multi-address peers and UDP discovery (Python) | TESTED loopback (L1 to L11); **never on a real hotspot**; Android has no discovery |
| Network drop tests | `tests/netdrop.py` (TCP MD5 key drop on loopback, no root) | used by the 2026-12-23/24 runs |
| Win11Clip side | placeholder tile, "did not arrive", "from device", Send to devices: on Win11Clip PR #19 (`feat/emoji-clipsync`), not merged, not installed | Win11Clip record 2026-12-24 |
| clipsync `incoming` event on the local feed | **not built** (the announce exists on the mesh and drives a desktop notice; it is not put on `subscribe`). PR #4 is the design | `clipsync/notices.py`, `daemon.py` |
| Security page | none; the claims are spread over `02`, `coordination-v2.md` 15 and the README | |
| TUI | none | |
| Windows | none | |

## Win11Clip loading tile (end to end, sandbox only)

Win11Clip's own harness (`scripts/clipsync-live/`, copied into the sandbox): a relay and two clipsync daemons from this
worktree (`origin/main`) on 127.0.0.1, group `w11c-live-test` with a random token and key, one Xvfb display each,
Win11Clip in `bwrap` with a private D-Bus and HOME. I added a `--slow` mode to the copy (the diff is in this record's
appendix): the phone side copies a noisy PNG, the laptop's feed is recorded with times, and the popup is screenshotted at
0.5, 1.5 and 3 s.

| Run | Result |
|---|---|
| Live check (20 checks: text, image, credit, local copy, Send to devices, clipsync restart) | **20/20 passed**, 9 s |
| Fake feed (scripted `flow in` without `clip`, image never comes) | **3/3 passed**, 27 s; the tile shows "Image arriving… from Test phone · 3.0 MB" |
| Slow probe, 270 KB PNG, image helper off | landed in history at 0.80 s; one `flow in` at 0.28 s **with** `clip` (confirmed); no tile |
| Slow probe, 1.47 MB and 5.9 MB PNG, image helper off | **image never reached the history**; the laptop clipboard stuck (`xclip` read timed out). Cause: with no Wayland and no helper, the xclip backend writes over 1 MB with xclip, which is B19's hang. Harness limit (it hides python-xlib by setting HOME), see B77 |
| Slow probe, 1.47 MB and 5.9 MB PNG, image helper on (python-xlib from the sandbox) | landed at 0.76 s and 1.28 s; the only feed event is a confirmed `flow in` at 0.41 s and 0.73 s; **no tile** |

**Conclusion: with today's clipsync, Win11Clip never shows a loading tile for a real incoming image.** A confirming
daemon (every current one) gets `flow in` only after the clip is written, and Win11Clip rightly does not open a
placeholder for that. The tile itself works (fake feed). What is missing is clipsync's early signal: the `incoming`
event designed in PR #4. On loopback a 5.9 MB image takes 1.3 s, so the tile matters on real Wi-Fi (8 MB took 13 to 14 s
on 2026-12-18).

Screenshots and the recorded feeds (`slow-feed-*.json`: bytes, landing time, events): `docs/assets/2026-12-25-build-plan/`.

## Tests

| Suite | Env | Result |
|---|---|---|
| Python, full, on `origin/main` | system 3.12.3 | **755 passed**, 0 failed, 0 skipped, 246 s (one run; a planning run changes no code, so the three-run gate does not apply). Same count as 2026-12-24 |
| Kotlin unit tests | not run | no Android code changed in this run; last count 204 tests, 0 failed, 2 skipped (2026-12-24, JDK 21) |
| Win11Clip live / fake / slow | see above | 20/20, 3/3, probes as above |

Another run's pytest was running at the same time (pid 827024); nothing here is a timing measurement.

## Bugs and findings

| ID | What | State |
|---|---|---|
| B78 (F1) | No loading tile for a real incoming image (above). Needs the `incoming` event (PR #4 design) | open, in `09`; plan Part 0 |
| B77 (F2) | On a pure X11 session (no `WAYLAND_DISPLAY`) without the image helper, an image over 1 MB is written with xclip and the clipboard sticks (B19's hang returns). `clipsync/clipboard.py` uses `wl-copy` only on Wayland. Real for an X11-only desktop without python-xlib | open, in `09`; plan Part 0 or 1b |
| F3 | The phone cannot become the hub (client only, `will_hub=false`). The brief's "phone takes over" needs a Kotlin hub | planned, Part 1 |
| F4 | PixelBoard is not a source keyboard: it is a Morphe (ReVanced-family) patch bundle applied to the user's own Gboard APK (Gboard 18.8.3 for 1.4.2). "One new file plus hooks" becomes one Morphe patch with fingerprints, which can break when Google reshuffles Gboard | plan Part 2 |
| F5 | The README's "Current state" said the laptop daemon is still on `a69a2ce`; STATUS says main (`555e929`) was deployed to the box and both laptops on 2026-12-24 | fixed in this run's README edit |

## Choices (each with its undo)

| # | Choice | Why | Undo |
|---|---|---|---|
| C1 | Worktree in a `mktemp` sandbox under `/tmp`, not a sibling folder | Harsh's CLAUDE.md: anything outside the repo goes in a sandbox | `git worktree remove /tmp/w11c-sandbox.AadkU9/wt` |
| C2 | Draft PR (the queue's rule 6), not ready for review | the item says draft | `gh pr ready` |
| C3 | Order changed: a short Part 0 (clipsync `incoming` event plus the Win11Clip check) before the sync-layer work | the tile is one small, finished feature away; the code shows it | reorder the plan |
| C4 | Part 1 split into 1a (library cut, no wire change), 1b (network lab), 1c (Kotlin hub so the phone can take over) | 1c is the biggest single piece and needs its own tests | merge the rows back |
| C5 | Brand colour: seed `#047857` (light primary) / `#34D399` (dark primary), from UScreen Pro's `Theme.kt` and `index.css` | Harsh named UScreen Pro's green | change the seed in Part 3 |
| C6 | The send lane stays green, as `status-protocol.md` part 8 says, and is drawn with the theme's `primary` | it is the brand and it means "mine, going out" | keep a separate lane token |
| C7 | No attribution trailers in commits or the PR | Harsh's CLAUDE.md overrides the default | n/a |

**Revert of this run:** do not merge `docs/clipsync-plan`; nothing else changed.

## NEEDS_HARSH

See `15-build-plan.md` section 6. In short: PixelBoard route (Morphe patch vs a source keyboard fallback), whether the
phone may be a hub at all on battery, and the device checks listed per part.

## Appendix: the `--slow` probe

Added to a copy of Win11Clip's `scripts/clipsync-live/live.py` in the sandbox (Win11Clip's repo was not changed):
a `slow()` mode that starts the same group, opens the popup, copies a noisy PNG of `W11C_SIDE` pixels on the phone
display, records the laptop's `subscribe` feed with times, takes screenshots, and checks for an `incoming` event or a
`flow in` without `clip` before the image lands. `W11C_HELPER=1` turns `image_helper` on; `W11C_EXTRA_PATH` adds a
folder with python-xlib to the daemons' `PYTHONPATH`. `run.sh` got `--slow`. Suggested for Win11Clip's harness as a
real check once clipsync has the `incoming` event.
