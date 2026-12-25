# 2026-12-25: small open bugs (B31, B34, B28, B15, B6, B76) and hub-failure tests

Done by Claude Code, unattended, from Harsh's work queue (item `clipsync-bugs-failure-tests`).

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-25, 08:24 to 10:40 IST |
| Model | Claude Sonnet 5.6 (`claude-sonnet-5-6`), effort high; Claude Code 2.1.358 |
| Repo, branch | `clipsync-lab`, `fix/small-bugs-failure-tests`, worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-bugs` |
| Base | `origin/main` at `132b448`. `feat/easy-setup` (`20d5db6`) is pushed but not merged, so it is not in this branch |
| Head | last code commit `a4d41f7`; the commit after it is documentation only |
| Laptop | Main laptop `harsh`, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (16 cores, 22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, GNOME Shell 46.0 (Wayland), kernel 7.0.0-56-generic |
| Environments (made new in the worktree) | `.venv-3.12`: Python 3.12.3, websockets 10.4, cryptography 51.0.1, Pillow 13.0.0, python-xlib 0.33, pytest 9.2.0. `.venv-3.13`: Python 3.13.17, websockets 15.0.1, cryptography 51.0.1, no Pillow, pytest 9.2.0 |
| Not touched | the live daemons, the box hub, `~/.config/clipsync`, group `family-a`, the tablet and phones, the main checkout's branch |

## Read before starting

`2026-12-24-easy-setup.md` (on `feat/easy-setup`), `2026-12-24-startup-failback-tablet.md`, `2026-12-24-deploy-main.md`,
`STATUS.md`, handbook `09`, `10`, `13`, `14`. Both earlier runs are finished. The tablet run is merged into `main`
(`3030f4c`); the easy-setup run is not.

## Done / To do / Bugs (kept during the run)

**Done**
* Worktree, branch, test environments, this record.
* B31 (the part that was still there).
* B34.
* B28.
* B15.
* B6/P7: the single-relay path and the duplicate crypto are removed.

* Hub-failure tests (backlog section 2).

* B76, found by the gate. The three-run gate on both Pythons. Push and draft PR.

**To do (not this run)**
* Merge; deploy; the hub handover on real devices.

**Bugs**
* B31: found still open for a link that keeps coming and going. Fixed.
* B76: `--once` usually sent nothing (in `main`). Fixed.
* Fixed while removing the old mode: a remote hub with no `e2e_key`, or a key with non-ASCII letters, ended in a
  traceback.
* B75: `--once` with an unreachable hub exits 0. Open, low.

## B31: the disconnect warning

The ledger (`09`) had B31 as FIXED on 2026-12-06 and `STATUS.md` still listed it as open. The 6 December fix limits
one steady outage. It does not limit a link that connects and drops again and again: each short "connected" reset the
limit. Example: a hub that takes the token and then hangs up (wrong group, a removed device) one round trip later.

| Test (new, `tests/test_b31_disconnect_log.py`) | Old code | New code |
|---|---|---|
| `test_a_flapping_link_does_not_flood_the_log` (fake link, 100 s) | 499 lines | at most 3 outages named per 30 s, the rest counted |
| `test_a_member_refused_by_the_hub_does_not_flood_the_log` (real node, a hub 100 ms away that hangs up, 4 s) | 22 lines | 6 or fewer |

The loop's timing is unchanged, as in the first fix.

## B34: the phone got the laptop's own address

`scripts/phone_configure.py` built the hub URL from `bind`. For a laptop member config `bind` is the laptop's listen
address and the hub is `[relay] address`. Now `[relay]` wins when it is there (with the same default port the daemon
uses), and a hub the phone cannot reach (loopback, `0.0.0.0`) is refused. Five new tests in
`tests/test_phone_configure.py`; all five fail on the old script. Not run against a phone (only the fake `adb` of the tests).

## B28: a file list without the GNOME marker was sent as text

A file copy that offers `text/uri-list` plus plain text, but no `x-special/gnome-copied-files`, went to the other devices
as text. Decision O10 ("yes: skip it") was still open with that recommended pick; taken under the run's rules. Skipped
when the text beside a list of local files is the list itself, only `file:` URIs, or exactly the listed paths
(percent-decoded). Anything else still syncs. New tests in `tests/test_recopy.py`: 8 fail on the old code (both
backends, 4 offers), 10 guards pass before and after. Fake selections only; no real file manager was tried.

## B15: the event channel lost a publish without a word

`send()` only fills a buffer, so a publish over a connection that was already gone returned as if all was well.
Reproduced with a real drop on loopback (`tests/netdrop.py`): old code, `publish()` returned and the hub got nothing.
Now `Node.publish()` on a member waits for the hub's pong after the payload (a ping is answered only after what was
sent before it has been read) and raises `NodeError` if none comes within the connect timeout. No wire change. Limits:
it reports, it does not resend; if only the pong is lost, a caller that retries sends twice; on a very slow link a
large download ahead of the pong can make it raise although the payload arrived.
The one user in the product, the image announce, stays best effort (`confirm=False`).

## B6 / P7: the single-relay path is removed

The item said: delete it if nothing still uses it, and prove it. The project's own condition (handbook `02`, `09`) was
"once the Android client is proven", and it is (P1 verified, P2 text verified, the box verified).

**Proof that nothing installed used it**

| Where | What was checked | Result |
|---|---|---|
| Code (gortex `find_usages`) | `RelayTransport`, `RelayServer`, `NodeTransport`, `FernetCodec` | used only by `daemon.build_transport` (the `relay_url` branch), `relay_cli`, nothing, and `config` + `daemon.build_codec` |
| Main laptop | the live unit's command; key names (no values) in `~/.config/clipsync/*.toml`; user units | runs `clipsync.daemon` with `member-laptop.toml`; no file has `relay_url`; nothing starts `clipsync-relay` or `clipsync-peer` |
| Deploy files and box | `deploy/*.service`, `deploy/box/` | both units run `clipsync.daemon`; the box is `role = "relay"` (meshcore `HubServer`) |
| Android | `git grep` in the app | no single-relay mode |
| Old laptop | not read | the deploy record shows it as mesh device `old-laptop` |

What did use it: its own two commands, their tests, and the README quickstart.

**Removed:** `clipsync/relay_server.py`, `relay_transport.py`, `relay_cli.py`, `peer.py`, `mesh_transport.py`,
`crypto.py`; the `relay_url` key; the `clipsync-relay` and `clipsync-peer` commands; the `codec` argument of
`SyncEngine` and `ClipboardDaemon`; the 8 MiB image limit of that path.

**What behaves differently**

* A config with `relay_url` is refused (exit 2) and told to use `[relay]` or `[[peers]]`.
* `e2e_key` is now checked with meshcore's cipher (the same Fernet key).
* A hub on a non-loopback address with no `e2e_key` was allowed by the removed mode. The mesh node refuses it, and did
  so with a traceback; it is now one line and exit 2 (found while porting, test first).
* `--once` with an unreachable relay exits 0 and reports `"sent":0`; the removed mode exited 1. Left as it is.
* Seen while porting, not changed: a member that reaches nobody becomes its own hub even with `will_hub = false`
  (meshcore's forced election).

**Tests.** The wrappers' tests were also the main tests of `HubServer` and `Link`, so they were ported, not deleted:
`test_hub_plain.py`, `test_link_plain.py`, `acceptance/test_hub_plain_acceptance.py`. The daemon and resilience
acceptance tests run over a real hub and mesh members now. Deleted with the code: `test_relay_cli.py`,
`test_relay_integration.py`, `test_peer.py`, `test_crypto.py`, `acceptance/test_peer_acceptance.py`, and single cases
for the codec, the relay command, the old config and the thin wrappers. Several of the edited acceptance files say
they must not be edited by the job that implements them; this job retires what they tested. The frozen state-channel
tests S1 to S14 are untouched. New: `test_b6_single_relay_removed.py` (all but one case failed before).

**Merging with `feat/easy-setup`** (trial merge, nothing merged): conflicts in `README.md`, `config.py`, `daemon.py`,
`02` and `10`. Keep easy-setup's `mesh` key and add `and data.get("mesh") is not True` to the "Nothing to sync with"
check; drop `uses_meshcore()` and the two asserts on it in `tests/test_setup_join.py`; in `daemon.main` keep its
pairing transport and make it the default without the `mesh_mode` test.

## Hub-failure tests (backlog section 2)

`tests/test_hub_failure.py`: three whole daemons (fake clipboards) on real mesh nodes and a preferred hub they can
lose and get back, all on loopback. A dead or cut-off hub is silent, not closed (`tests/netdrop.py`).

| Cases | What happens | Claim |
|---|---|---|
| 6 | the hub dies with a 2 MB picture not yet on every device; each device in turn takes over | every receiver gets it exactly once, the sender never |
| 2 | the hub dies with the message half-way across (up, and down), made with a byte-counting forwarder | the same |
| 2 | the hub returns, restarted and empty, or still holding the old clip | one hub, the newer clip everywhere, a late joiner gets it |
| 4 | split in two halves, each with its own hub and its own copy, then joined (with and without the preferred hub) | one hub, the newest clip everywhere, the newer half never sees the older one |

**All passed on the current code, so there is no failing-first test and no product change here.** To check that the
tests can fail, the sync layer was broken on purpose in a throwaway pytest plugin (source untouched):

* "whatever arrives last wins" (version ignored): the 4 split-group cases fail, 10 pass.
* "no resend of the newest clip after a reconnect": 10 cases fail, 4 pass.

Limits: one machine, loopback, fake clipboards. The planned handover on real devices (third line of the backlog
item) was not done; it needs Harsh's devices.

## B76: `--once` usually sent nothing (found by the gate)

The third full run on 3.13 failed in `test_a9_once_delivers_a_clip_through_a_relay`: exit 0, `"sent":0`, hub
connected. Cause: the B68 rule (2026-12-24) holds what was on the clipboard at the start until the hub says whether
the group has a clip; `--once` polls one time, so a slower answer meant nothing was sent. The README quickstart uses
`--once`. The removed single-relay mode had no such rule, so porting the test to the mesh exposed it.

Fix: `--once` waits for the answer, at most `connect_timeout`. `tests/test_b76_once_waits.py`: two cases failed
first, one guards B68. In a group that already has a clip `--once` still sends nothing and takes that clip, as B68
says.

## Full-suite runs

One run at a time, each `pytest -q` over the whole suite. Load is the 1/5/15 minute average when the run started;
17 `claude` processes were open throughout. These are pass counts, not timing measurements.

| Round | 3.12 | 3.13 |
|---|---|---|
| First, at `8e3669e` (09:08 to 09:50) | 765 passed, three times (412 to 417 s) | 755 passed, 10 skipped, 1 warning, twice (416, 424 s); **third run 2 failed**, 753 passed, 10 skipped: `test_a9_once...` (B76) and G7, which reruns the suite |
| Final, at `a4d41f7` (09:52 to 10:35, load 2.0 to 4.3) | 768 passed, three times (422 to 433 s) | 758 passed, 10 skipped, 1 warning, three times (417 to 444 s) |

The 10 skips need Pillow, which the 3.13 environment does not have. The warning is the one `main` already has. Kotlin
tests were not run: no Android file changed. No mobile UI changed, so the Material 3 rule of this run did not apply.
Not run on any device.

## Reverting

The branch is not merged, so dropping it undoes everything. After a merge, revert single commits (newest first where
they touch the same file): `a4d41f7` B76, `8e3669e` hub-failure tests, `143be56` B6, `b33f3d9` B15, `70a71b5` B28,
`9814d16` B34, `d8cd8f1` B31. `a4d41f7` also touches `daemon.py`, which `143be56` changed.

## NEEDS_HARSH

Nothing blocks. For when you have time: the planned hub handover on real devices, and the merge order with
`feat/easy-setup`.

## Choices and how to undo them

| Choice | Undo |
|---|---|
| B31: name at most 3 new outages per 30 s (not 1), so the old test "a new outage warns again at once" keeps holding | revert the `fix(clipsync): B31` commit |
| B15: confirm with a ping (not an application acknowledgement, which is a wire change); `publish()` confirms by default, the image announce does not | revert the `fix(meshcore): B15` commit |
| B28 / O10: skip a file list whose text only names its files; plain paths count too (O10 spoke of `file:` paths only) | revert the `fix(clipsync): B28` commit |
| B34: `[relay] address` over `bind`; refuse a hub on loopback or `0.0.0.0` (before, it was sent to the phone) | revert the `fix(scripts): B34` commit |
| B6: remove the mode instead of keeping it beside meshcore (decision 31); the key is refused by name, not ignored | revert the `refactor(clipsync): B6` commit |
| B76: `--once` waits for the hub; B68's rule is kept, not bypassed for `--once` | revert the `fix(clipsync): B76` commit |
