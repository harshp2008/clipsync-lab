# 2026-12-31: direct or hub per clip (plan Part 1a, then 1b-d)

Done by Claude Code (Opus 5.5), unattended, work-queue item `clipsync-direct-or-hub-rule`, attempt 1.
Brief: build the direct-or-hub rule of [`../research/p2p-vs-hub.md`](../research/p2p-vs-hub.md) (research of the same
day, draft PR #10), behind a setting with "hub only" (today's behaviour) as the fallback. Harsh, 2026-12-31 06:03 IST:
"You don't need my permission for common sense things, man. Draft PR and all that." So the rule is decided as
recommended. Order: merge PR #10 into the plan branch, Part 1a (library cut), then 1b-d (peer links, the rule, fallback
to the hub) with the lab scenarios as tests. **No deploy in this run.**

## Run

| What | Value |
|---|---|
| Date | 2026-12-31 |
| Start / end | 07:14 IST / 11:05 IST (one usage-limit pause around 09:45, resumed in the same conversation) |
| Laptop | Main, hostname `harsh`, HP Laptop 15-fd1xxx |
| CPU | Intel Core Ultra 7 155H, 16 cores, 22 threads |
| RAM | 22 GiB |
| OS | Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Repo | `clipsync-lab`, branch `clipsync-direct-or-hub-rule` (worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-direct-or-hub`; the main checkout was not switched) |
| Base commit | `9cd4bd5` = `origin/docs/clipsync-plan` after this run merged PR #10 (`58c42e9`) and `origin/main` (`e124d11`) into it |
| PR | draft #13 on `docs/clipsync-plan`: https://github.com/harshp2008/clipsync-lab/pull/13 |
| Head commit | the branch tip; code commits `98ca551` (1a), `69b49bb` (1b-d), `d004919` and `09915f0` (lab) |
| Sandbox | `/tmp/w11c-sandbox.4WpEXG` (55 MB: venvs, `wg` unpacked, raw logs; the results are in `2026-12-31-direct-or-hub-results.jsonl`). **Left in place:** the command guard refused the delete at the end (`rm -rf`), so it and the 111 node state folders `/tmp/netlab-m*-*` (09:53 to 10:59) the lab runs left are listed in the run report for removal by hand; the lab now removes its own state folders |
| Tools | Python 3.12.3 venv (websockets 15.0.1, cryptography, pytest 9, Pillow, python-xlib) for the suite; Python 3.13.17 venv (websockets 15.0.1) box-like; rootlesskit 3.4.0+dev; iproute2 6.1.0; wireguard-tools `wg` (Ubuntu package, unpacked, not installed); git 2.43.0; gh 2.45.0; Claude Code 2.1.358 |
| Not touched | the live clipsync daemon (`~/.local/share/clipsync-live-main`), the TV box hub, the tablet, the A55, `~/.config/clipsync`, other runs' worktrees, Harsh's rootless Docker |

## Done / To do / Bugs (kept from the start of the run)

**Done**
1. Read the plan (`15`, Part 1a, 1b, 1b-d), the research page and record, backlog 0 and 1, `coordination-v2.md` section
   2, the meshcore wire code.
2. PR #10 merged into `docs/clipsync-plan` (fast-forward, `58c42e9`), then `origin/main` (`e124d11`, B81 via PR #11)
   merged in, so the plan branch has today's code: `9cd4bd5`, pushed. Check before the push (PR #10 has no CI):
   Python 3.12 full suite 757 passed, 1 skipped (netlab module) in 281 s; `CLIPSYNC_NETLAB=1 tests/netlab` 3 passed
   in 3 of 4 runs (the first run failed; see N1).
3. Part 1a (Python side) built and committed (`98ca551`): ack version 2 with generic names (`held`, `ack`, `item`)
   and version 1 kept per connection; `state_channel` / `event_channel` / `publish_event` (`meshcore/channels.py`);
   the hub's event outbox; library vectors. `tests/test_library_cut.py` 10 passed (3 runs). Full suite 767 passed,
   1 failed (the dependency allowlist did not list the new stdlib-only modules; fixed in the same commit).
4. Part 1b-d built and committed (`69b49bb`): `meshcore/route.py` (the rule), `meshcore/peers.py` (peer links),
   `Node.publish_state` per item, the hub copy with `"direct"`, fallback and top-up, hello `"direct": 1`, the
   `route` / `hub_is_fast` settings (clipsync default `"auto"`). `tests/test_route.py` 27 and
   `tests/test_direct_route.py` 6 passed; with `test_library_cut.py` 43 passed x3. Full suite 801 passed, 1 skipped
   (309 s).
5. Lab scenarios with the real `Node` (`d004919`, `09915f0`): `tests/netlab/routenode.py`, `route_lab.py`,
   `test_netlab_route.py`. `CLIPSYNC_NETLAB=1 tests/netlab`: **14 passed** in 431 s (3 research checks, 11 new).
   Measured run below; every scenario: 0 lost, 0 applied twice, 0 changed bytes.
6. L1 reproduced and narrowed (below). N1 is probably the same thing.
7. Box check: one plain read-only ssh, refused (`Permission denied (publickey)`); modelled as the research did.
8. Docs: feature page `docs/design/direct-or-hub.md` (setting, rule, fallback, compatibility, deploy plan, undo),
   README, STATUS, plan 15 (1a, 1b-d rows and states, NEEDS_HARSH 6), handbook 08 and 10 (decision 29), backlog 1,
   `delivery-acks.md` (version 2), `tests/netlab/README.md`.
9. Final gate, 10:26 to 10:58 IST, one suite at a time: Python 3.12 (websockets 15.0.1, Pillow) **801 passed, 2 skipped** x3 (322, 327, 332 s); Python 3.13.17 (websockets 15.0.1, no Pillow) **791 passed, 12 skipped** x3 (299, 296, 281 s); the skips are the two netlab modules and, on 3.13, the 10 Pillow tests.

**To do (next runs)**
1. Deploy (box hub first), with the plan on the feature page; a real two-laptop check of direct and fallback.
2. Part 1a, Kotlin side: the `:meshcore` Gradle module and the Kotlin run of the library vectors.
3. Part 1c (a server in the app) so phones can receive directly.
4. The read-only box check (NEEDS_HARSH below).

**Bugs and findings**
* N1 (lab): the first `tests/netlab` run of the day failed with a Python traceback dump (benchnode connect timeout);
  the next runs passed. Same signature as L1: probably the same cause (see L1).
* L1 (lab, from the research): reproduced, see the section below. Not a product bug.
* F1 (finding, not a bug): when a receiver is killed during a direct send and comes back before the hub has the
  item's hub copy (the slow box takes a few seconds for 8 MB), it first gets the hub's older item and then the new
  one (seen once in 3 kill-peer runs: `restarted_m2_other_items: [1]`). That is how a joining device already behaves
  with the hub path; the newest item wins in the end, nothing is lost or doubled.
* No product bug found by the lab scenarios.

## What was built (short; details in `docs/design/direct-or-hub.md`)

| Piece | Where |
|---|---|
| Ack version 2 names (`held`, `ack`, `item`), version 1 per connection for the app | `meshcore/messages.py`, `delivery.py`, `hub.py`, `link.py`, `node.py`, `status.py` |
| Event channel (queued at the hub for offline devices, ttl, dedupe) | `meshcore/channels.py`, `node.py` (`publish_event`, `on_event`), `hub.py` (outbox) |
| The rule | `meshcore/route.py` (`plan_route`, `network_of_host`, `RouteSettings`) |
| Peer links | `meshcore/peers.py` (`PeerLinks`) |
| Direct send, hub copy with `direct`, fallback and top-up | `meshcore/node.py` (`_plan_direct`, `_start_direct`), `hub.py` (`via_hub`, `_resend`) |
| Settings | `meshcore/config.py` (`route`, `lan_direct_max`, `hub_is_fast`), `clipsync/config.py`, `examples/member-laptop.toml` |

## Lab results (measured 10:15:50 to 10:25:25 IST)

`python -m tests.netlab.route_lab` on the Python 3.12 venv (websockets 15.0.1), code at `09915f0` (the lab change in
it only skips a wait). Each scenario a fresh lab; sender `m0`; items: one text (100 bytes), then two 2 MB images.
Times are from `publish_state` to the **last** receiver applying the item (`time.monotonic()`, one clock for all
namespaces). One run per scenario. Load: 1-minute load 2.71 at the start, 0.37 at the end, 13 `claude` processes
(other queue sessions), GNOME Shell spikes; the links are shaped to 18 to 100 Mbit/s, far below what the CPU moves,
and repeats agree: `lan:3` 0.95 / 1.10 s at 09:52 and 0.96 / 1.14 s here, `hub-down` 0.97 / 1.50 s and 0.96 /
1.54 s. Raw lines: `2026-12-31-direct-or-hub-results.jsonl`.

`lan` = profile `lan-slowbox` (home Wi-Fi 100 Mbit/s shared airtime, the box capped at 18 Mbit/s each way, as
measured on 2026-12-18). `tailnet` = 4G devices (10 up / 40 down, 15 ms) over WireGuard, the box on fibre.

| Devices | Network | `route = "auto"`: went | image 1 / image 2 (s) | `route = "hub"` (s) | Direct faster by |
|---|---|---|---|---|---|
| 2 | LAN | direct to m1 | 0.50 / 0.56 | 2.50 / 2.50 | 4.7x |
| 3 | LAN | direct to both | 0.96 / 1.14 | 3.75 / 3.84 | 3.6x |
| 5 | LAN | direct to all 4 | 2.28 / 2.18 | 6.23 / 6.22 | 2.8x |
| 6 | LAN | hub (above 5) | 7.47 / 7.46 | (same path) | |
| 2 | tailnet | direct to m1 | 2.73 / 2.65 | 3.11 / 3.07 | 1.15x (research: 1.22x) |
| 3 | tailnet | hub (3 or more away) | 3.13 / 3.08 | 3.12 / 3.07 | same path |

Text (first item, 100 bytes) took 5 to 18 ms on the LAN and 39 to 40 ms on the tailnet in every case: it went
through the hub, as the rule says (no open peer link yet for a small item).

The hub kept the record in every direct case: its stored item has `"direct": [the receivers]`.

| Scenario | What happened | Lost / twice / changed |
|---|---|---|
| B69 (`b69`): m0 and m2 cannot reach each other (blackhole routes), 3 devices, LAN | m0 to m2 failed at once ("no address answered"), the hub copy went without m2 in `direct`, m2 got both images through the hub (2.51 and 2.50 s); the second image was not tried directly (m2 marked failed for 60 s) | 0 / 0 / 0 |
| Kill a peer mid-send (`kill-peer`): 8 MB image, m2 killed 0.18 s into the direct send, restarted after m1 had it | direct to m1 held; to m2 "send failed", hub copy topped up; the restarted m2 got the 8 MB image from the hub, last item seq 2 | 0 / 0 / 0 |
| Hub down (`hub-down`, profile `lan`): the box killed, then restarted | m0 became hub in 4.75 s; two images while the box was down (direct, 1.54 and 0.98 s); the box back, all three on it again in 3.45 s; one more image | 0 / 0 / 0 over 4 images x 2 receivers |
| Hub only (`hub-only:N`, `tailnet-hub:N`) | nothing direct, no `direct` field at the hub, the old path | 0 / 0 / 0 |

## L1: reproduced, and what it is

The research saw it twice: after a long 5.5 MB member-hub run on the tailnet profile, the next topology in the
**same** lab could not connect for 90 s. `route_lab.py l1-bench[:wait]` runs exactly that with `p2p_bench`'s own
code: member-hub, four 5.5 MB images (17.4 to 17.6 s each), stop, wait, then p2p in the same lab.

| Wait before the next topology | Runs | Next topology connected |
|---|---|---|
| 2 s | 1 | 1 of 1 (5.75 s) |
| 0 s | 4 | 2 of 4 (10.84 and 5.74 s); 2 failed after 90 s |

At a failure (`probe` in the results file) the **network was healthy**: ping m0 to m2 0 % loss on both the WireGuard
overlay and the underlay; a bare TCP connect from m0 to m2's port in 62 ms; no backlog in any queue (devices and
switch); WireGuard handshakes 46 to 59 s old. Two of the three benchnode processes had given up: benchnode tries for
30 s (10 s attempts) and then exits; m2 was listening. So L1 is in the research prototype's start (every peer
connecting to every other at once and giving up after 30 s), not in queues or WireGuard state left behind, and not
in the product: the product `Node` reconnects until it gets there, and the `l1` scenario (three 5.5 MB images through
the hub on the tailnet profile, then every process replaced in the same lab) passed each time it ran (3 of 3: in the module run and twice at 10:59; the new processes were ready in 1.2 and 1.5 s). One
clue not followed further: the handshake ages at the failures put a WireGuard rekey (every 120 s) inside the failed
window. The workaround stays (a fresh lab per topology in `p2p_bench.py`). The sample is small (5 runs).

## Box check (NEEDS_HARSH 6)

One plain read-only `ssh -o BatchMode=yes root@100.102.147.28 'uptime; top -b -n 1 | head -15; ps ...'`:
`Permission denied (publickey)`: this laptop's key is not accepted for root on the box. Not retried, nothing else tried. A clip would also have had to pass through the live hub, which this run must
not touch. The "box is the slow path" assumption stays the research's model (the 18 Mbit/s cap from the 2026-12-18
measurement); with `hub_is_fast = true` the LAN limit drops to 2 devices if the check shows otherwise.

## Choices (each with its undo)

| # | Choice | Why | Undo |
|---|---|---|---|
| C1 | The plan branch got `origin/main` merged in (`9cd4bd5`) before building | today's code (B81) under the new work | build on `58c42e9` instead: `git rebase --onto 58c42e9 9cd4bd5` |
| C2 | Kotlin `:meshcore` module not split out in this run | size L on its own; the app keeps working through ack version 1 negotiation | none needed; it is the next run's |
| C3 | Library default `route = "hub"`, clipsync default `"auto"` | a library user gets the old path unless it asks; clipsync asked for the rule | `route = "hub"` in the clipsync config, or change the default in `clipsync/config.py` |
| C4 | Direct only with an ack-version-2 hub | an old hub ignores `"direct"` and would forward the item a second time | none (safety) |
| C5 | Success is the receiver server's `held`, not the clipboard write | the same signal the hub path uses; the clipboard ack still goes to the author | `meshcore/peers.py` `send` |
| C6 | On failure the hub copy goes at once, as a top-up if it went already; the device is marked failed for 60 s | B69: no waiting for a dead path; no retry storm | `FAILED_FOR_S` in `meshcore/peers.py` |
| C7 | Small items (64 kB or less) go direct only over an open link | the research found no gain for text; a new connect costs more than it saves | `SMALL_ITEM_BYTES` in `meshcore/route.py` |
| C8 | Tailnet direct only at 2 devices; LAN up to 5 (2 with `hub_is_fast`) | the research's measured crossovers; 6 and more were not measured direct, so they stay on the hub | `RouteSettings` in `meshcore/route.py` |
| C9 | Hub copy after the direct sends when everyone is direct | the direct sends get the uplink first; the hub keeps the record | `_start_direct` in `meshcore/node.py` |
| C10 | The QUIET file was set and reset by copying a file over it | the command guard refuses a truncating redirect onto a home path; its suggested route | none |
| C11 | Code reads in this worktree with bash, not gortex | gortex indexes the main checkout's branch, which lacks this work | none |

## NEEDS_HARSH

1. The read-only box check: either put this laptop's key on the box for a read-only look, or run on the box while a
   2 MB clip passes: `top -b -n 1 | head -15` and `ps -o pid,pcpu,rss,cmd -C tailscaled,python3`. Not blocking: the
   rule works either way, and `hub_is_fast` changes it if the box turns out fast.
2. Nothing else. The deploy is for a later run (plan on the feature page).

## Revert

* Settings only: `route = "hub"` in the laptop configs (after a deploy).
* Code: the branch is not merged. To drop it: close the draft PR. To undo parts on the branch: `git revert 09915f0
  d004919` (lab), `git revert 69b49bb` (1b-d), `git revert 98ca551` (1a). The plan branch's merge of PR #10 and
  `main` (`9cd4bd5`) is docs and already-merged code.
* Nothing was installed on any live machine.
