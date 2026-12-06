# Status feed, routing rules, pause, box deploy (CC-clipsync-status-routing)

* Date: 2026-12-06. Code and tests from the early morning; install on the box at 06:18 UTC
  (11:48 IST); live check 11:54 to 11:56 IST.
* Model: Sonnet 5.5 (`claude-sonnet-5-5`), effort high, as asked.
* Laptop: Python 3.12.3; box-like venv Python 3.13.17, websockets 15.0.1, no Pillow,
  `PYTHONPATH` unset. Box: `rk3188-box`, Debian 13, systemd 257, Python 3.13.5.
* Branches: Parts A, B, C on `feat/status-routing` (from `main` at `ba147a0`). Part D and the B36
  fix on `feat/tvbox-install`, merged into `main`. **Nothing pushed.**
* Tag before starting: `pre-status-routing-2026-12-06` on `d3a5160` (old main before the Part D merge).
* Result: **built, tested, installed on the box, verified live.** `feat/status-routing` is **not merged
  into `main`** (the prompt only asked for Part D to be merged). The phone was **not** checked.

## What was built

| Part | What | Where |
|---|---|---|
| A | Known-device roster (id, name, kind, last_seen, colour index 0 to 5), kept by the hub and cached by members; versioned `status_sub` / `status_roster` / `status_flow` messages; `status` and `subscribe` on the control socket | `meshcore/status.py`, `hub.py`, `link.py`, `node.py`, `messages.py`; `clipsync/status.py`, `control.py`, `daemon.py` |
| A | Protocol document with schemas, versioning, Android to-do, hub-view design, graph visual spec | `docs/design/status-protocol.md` |
| B | `send_to` / `receive_from` rules and a global pause, in `<state_dir>/clipsync-rules.json` (0600); optional cleartext `to` list and `mime` in the state-frame header; the hub forwards only to listed ids; the receiver drops what is not for it | `clipsync/rules.py`, `engine.py`, `state_transport.py`, `meshcore/hub.py` |
| B | `rules get/set`, `pause on/off/status` on the control socket and CLI; rule changes appear in `subscribe` | `clipsync/control.py`, `daemon.py`, `cli.py` |
| C | `scripts/phone_configure.py --fallback-config` sends the box first and the laptop second | `scripts/phone_configure.py` |
| D | Installer firewall rule (B35) and no `network-online.target` (B35, B36); B31 rate-limited warning | `deploy/box/`, `clipsync/daemon.py` |

**Part C finding.** `DebugConfigActivity`'s `urls` extra already takes several addresses (split on
whitespace and commas) and `HubClient` cycles through them (next address after a failed attempt, preferred
first after a working link drops). So no app change; the script now sends
`ws://100.102.147.28:48765/,ws://100.78.225.111:48765/`. It refuses a fallback on `0.0.0.0` or loopback, or
with a different group, token or key. **Not run on the real phone** (see below).

## Tests

| Run | Result |
|---|---|
| Python 3.12, three consecutive full runs at `946ec9c` | 635 passed, 635 passed, 635 passed (about 114 s each) |
| Python 3.13 venv, `PYTHONPATH` unset, three consecutive full runs at `946ec9c` | 629 passed, 6 skipped, three times (the 6 skips are the Pillow tests of B17) |
| Python 3.12, full run at the final merged tree `3393f11`, live laptop daemon running | **1 failed, 634 passed, 1 error**: `test_state_isolation.py::test_real_state_dir_is_untouched_by_the_whole_suite` (cause below) and an ERROR in `test_resilience_acceptance.py::test_daemon_process_exits_cleanly_on_sigterm_while_retrying` (set-up phase; **cause not found**, it passed alone and in the next full run) |
| Same tree, live laptop daemon stopped | 635 passed (one run, 112 s) |
| Before this run (`ba147a0`) | 574 passed (3.12), so 61 new tests |

New tests: `test_status_roster.py` 24, `test_rules.py` 13, `test_status_routing.py` 13,
`test_control_status.py` 8, three more in `test_phone_configure.py`. B36 replaced one test of
`test_b35_install_firewall.py` with a stronger one (net 0). Frozen S1 to S14 tests were not touched.
Dependency rule holds (`meshcore` never imports `clipsync`; only `hub.py`/`link.py` import websockets).

Covered by the tests: the colour rules (stable, distinct while free, never a reserved name, restart and takeover
keep them, the palette in the document matches the code); every rule path; the three-node in-process test
(`send_to` at the hub, `receive_from` at the receiver, pause both ways, an old client that does not know `to`);
the control commands including `subscribe` (snapshot first, events, lagged, 16-subscriber limit, hang-up).

Changes to existing tests, disclosed: `tests/acceptance/test_meshcore_groups.py` (the G7 dependency allowlist
gets `status.py`, a new pure-stdlib meshcore module) and `tests/test_meshcore_state.py` (`**_more` added to
`fake_daemon_init`'s signature so it accepts the new `rules` argument). Nothing was loosened.

## Live deploy (box 100.102.147.28, laptop daemon)

1. Backup: `/root/clipsync-backup-20261206.tar.gz` on the box (`/opt/clipsync`, 33 entries, mode 0600).
   **Rollback** = untar it into `/opt` and `systemctl restart clipsync-relay`; not needed.
2. Bundle built in a `/tmp/w11c-sandbox.*` directory (removed afterwards), copied to
   `/root/clipsync-install-new`. Dry run clean: no `WOULD REFUSE`, only clipsync paths, firewall rule already present.
3. First `--apply`: relay restarted on the new code and `box_check.py` passed both checks, **but the installer's
   own post-check printed `FAIL the unit still depends on network-online.target`** and `INSTALL FAILED`. See B36.
4. B36 fixed (`feat/tvbox-install` `7409125`, merged `37d972f`), bundle rebuilt, `--apply` again: `INSTALL OK`,
   4 PASS (service active, only listener on 100.102.147.28:48765, no network-online, no token in the journal);
   `systemctl show` lists no `network-online` in After or Wants; `box_check.py`: both PASS.
5. Laptop daemon restarted (`systemctl --user restart clipsync-daemon`; its drop-in `box-hub.conf` and config
   `member-laptop.toml` unchanged). It joined the box as a member; `clipsync status` shows hub `relay`, role
   `relay`, devices with colours.
6. Live check (`live_verify.py`, a throwaway probe member `claude-probe` with a fake clipboard, same group; the
   laptop's real clipboard was saved and restored; send and receive to the phone were switched off on both
   sides for the duration and switched back on): **24 of 24 PASS**.
   * text probe to laptop and laptop to probe; PNG both ways;
   * `send_to` off blocks, on lets through; `receive_from` off drops; `pause on` ignores incoming and is reported by `status`;
   * relay stopped 62 s: the laptop became the hub after 58 s (role `device-hub`), the probe followed, a clip still
     reached the laptop; relay restarted: the laptop handed back about 40 s later (`Hub changed from laptop to relay`);
     **colours identical before, during and after** (`box-check` 1, `laptop` 0, `phone` 2, `claude-probe` 3);
   * the laptop's `subscribe` stream carried 1 snapshot, 7 roster, 8 rules, 9 flow and 3 hub events, flows like
     `in claude-probe image/png 2188B` and `out ['claude-probe'] text/plain 484B`, and **none of the test clip text**.
   * B31 seen working live: during the outage the log said `Transport still disconnected (152 more polls without a
     hub in the last 30 s)` instead of five lines a second.
7. State afterwards: relay active, laptop rules empty (`{"paused":false,"send_to":{},"receive_from":{}}`), not paused,
   no leftover probe process, sandbox removed.

## Not done, not tested (read this)

* **Phone: skipped.** `adb devices` listed nothing. The roster did show a device `phone` online (colour 2, kind
  guessed `phone`), so something named `phone` was connected to the hub, but I could not confirm it was the Pixel and
  did not touch it. `phone_configure.py --fallback-config` is tested with a fake `adb` only. The app does not send
  `status_sub` or `kind` yet, so it gets no feed.
* No UI was built (as asked). The graph spec is a document.
* The token-gated read-only hub view is a **design only** (section 7 of the protocol document).
* Live check used a probe, not the real second device. The real phone clipboard was never written to by the tests.
* The box's own dry run and install cannot be proven idempotent beyond the two runs above (the second run changed
  only the unit file and the drop-in).

## Bugs

| ID | What | State |
|---|---|---|
| B36 | An empty `After=`/`Wants=` in a drop-in does **not** remove the shipped unit's `network-online.target` on systemd 257 (probe units on the box: drop-in or not, both still listed it). The hand-made drop-in of 2026-12-06 and the installer's version of B35 were therefore ineffective; the tests only checked the script text. Found by the installer's own post-check on its first real run | Fixed: the installed unit is the shipped one without those two lines (functional test with `sed` on the real unit file) |
| B37 | `to` can only name devices the sender has heard of: while a send rule is off, a brand new device gets nothing from that sender until the sender's roster lists it | Open, low; documented in the protocol |
| B38 | Legacy `RelayTransport` cannot address clips, so send rules do nothing there (receive rules and pause still work) | Open, low; documented |
| B39 | The hub now sees content type and encrypted size of every clip it routes (already saw who and when) | By design; documented; a group can leave `mime` out |
| B41 | The suite's guard `test_real_state_dir_is_untouched_by_the_whole_suite` compares `~/.local/state/meshcore` before and after. A running laptop daemon on the new code rewrites `known_devices.family-a.json` there every 60 s (and my live run created `clipsync-rules.json`), so the guard fails whenever the suite runs next to the live daemon. The old daemon only wrote `last_good.json` on a hub change, so it never showed. Not a suite bug: the suite itself touched nothing. Gate was therefore taken with the daemon stopped | Open, low. Fix options: give the laptop daemon its own `state_dir` in `member-laptop.toml`, or make the guard ignore a live daemon. Neither done |
| dev-1 | A standby hub observed itself before a hub existed and gave the same colour twice | Fixed before the commit (`HubServer.observe_self`, called when a node becomes hub) |
| dev-2 | Hub events never fired because `_tick_status` ran only in `run()` | Fixed before the commit (moved into `poll_once`) |
| dev-3 | The B31 log test collected duplicate records through caplog | Fixed (a private handler on the logger, per rule 13) |

Also: the prompt called the firewall item "B34"; that ID was taken, so it is B35. B34 stays open, smaller:
`--fallback-config` gives the phone a second address, but the first address still comes from the first config's `bind`.

## Decisions I made that you may want to change

* Palette names: purple, teal, coral, pink, **crimson, brown** (indexes 0 to 5). Crimson and brown are my picks.
* Colours are assigned by the acting hub, cached by members, earliest assignment wins on a merge.
* `send_to` is computed from known device ids; with nothing switched off no `to` is sent (old frame, byte for byte).
* Kind is guessed from id and name when a member does not say; config key `kind`, added to the three templates.
* Pause drops queued clips and forgets what was copied during the pause (it is not sent when the pause ends).

## Revert

* Box: untar `/root/clipsync-backup-20261206.tar.gz` into `/opt`, restart `clipsync-relay`.
* Code: `main` before this run is tag `pre-status-routing-2026-12-06` (`d3a5160`) plus the Part D merge `ba147a0`;
  B36 merge is `37d972f`; `feat/status-routing` is `3393f11` (delete the branch to drop A, B, C).
* Laptop: `git checkout main`, restart `clipsync-daemon`.

## Done / to do

Done: A, B, C, D, B31, B35, B36, box deploy, live verification (24/24), records.
Slip, disclosed: to take the clean gate run I stopped the transient user unit `clipsync-daemon`; stopping a transient unit deletes it, so `systemctl --user start` failed. I recreated it with `systemd-run --user --unit=clipsync-daemon --working-directory=<repo> python3 -m clipsync.daemon --config ~/.config/clipsync/member-laptop.toml` (the old drop-in `box-hub.conf` still applies). The laptop daemon was down for about 2.5 minutes and is up again, connected to the box. Like the first one it is transient: it does not survive a reboot (`deploy/clipsync-member.service` is the permanent form).
To do: real-phone check of `phone_configure.py --fallback-config`; Android: `kind`, `status_sub`, `to` and the
rules; the graph UI; hub view (design only); a forget-device command; decide whether to merge `feat/status-routing`.
