# 2026-12-25: small open bugs (B31, B34, B28, B15, B6) and hub-failure tests

Done by Claude Code, unattended, from Harsh's work queue (item `clipsync-bugs-failure-tests`).

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-25, started 08:24 IST; end: see the last section |
| Model | Claude Sonnet 5.6 (`claude-sonnet-5-6`), effort high; Claude Code 2.1.358 |
| Repo, branch | `clipsync-lab`, `fix/small-bugs-failure-tests`, worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-bugs` |
| Base | `origin/main` at `132b448`. `feat/easy-setup` (`20d5db6`) is pushed but not merged, so it is not in this branch |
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

**To do**
* B6/P7 (failing test first for each), hub-failure tests (backlog section 2), the three-run gate, docs, PR.

**Bugs**
* B31: found still open for a link that keeps coming and going. Fixed.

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

## Choices and how to undo them

| Choice | Undo |
|---|---|
| B31: name at most 3 new outages per 30 s (not 1), so the old test "a new outage warns again at once" keeps holding | revert the `fix(clipsync): B31` commit |
| B15: confirm with a ping (not an application acknowledgement, which is a wire change); `publish()` confirms by default, the image announce does not | revert the `fix(meshcore): B15` commit |
| B28 / O10: skip a file list whose text only names its files; plain paths count too (O10 spoke of `file:` paths only) | revert the `fix(clipsync): B28` commit |
| B34: `[relay] address` over `bind`; refuse a hub on loopback or `0.0.0.0` (before, it was sent to the phone) | revert the `fix(scripts): B34` commit |
