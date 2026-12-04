# Run record: P0b flakes + port preflight (2026-12-04)

| Field | Value |
|---|---|
| Date | 2026-12-04 |
| Start / end | 15:59:48 / 18:11 +05:30 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort high |
| Prompt | CC-clipsync-p0b-flakes-and-preflight |
| Branch | `fix/p0b-flakes-and-preflight` from `fix/p0-websockets-and-ports` @ `c90ecab`. Not merged, not pushed |
| Commits | `bd82c00` hang guard, `443e673` deadlock fix, `effb5f8` preflight, `24959ed` test ports, `12993b4` regressions, `910438f` README, then the docs commit holding this file |
| Env 312 (laptop) | Python 3.12.3, websockets 10.4, cryptography 41.0.7, pytest 7.4.4 |
| Env 313 (box-like) | Python 3.13.17, websockets 15.0.1, cryptography 43.0.0, pytest 9.2.0 (venv reused) |
| "held" | a dummy listener holding TCP 127.0.0.1:48765 and UDP 0.0.0.0:48766 |

## Root cause of the hang: a deadlock in PRODUCT CODE

**A running node could freeze for good: no more elections, no sync, and `stop()` never
returned.** It is not a test problem. `meshcore/election.py` and `meshcore/node.py` were
identical to `main` when it was found, so **the bug is live on `main`** and matters for the
TV box.

The cycle:

1. The election thread runs `Election.run_once`, which holds `Election._lock` while it
   pings.
2. The ping goes `Node._ping` -> `_ensure_link` -> `Link.close()`, which joined the link
   thread with no timeout.
3. That link thread was inside the roster callback `Node._handle_client_roster` ->
   `Election.set_devices()`, which waited for `Election._lock`.

It triggers when a roster message arrives while the node is replacing its link, so a hub
restart or failover is enough. The default ports being held had nothing to do with it
(it reproduces with them free and held); that was coincidence.

Reproduced on a hub that restarts under a member (no pytest involved):

| Env | Before the fix | After the fix |
|---|---|---|
| 312 | deadlock after 72.7 s / 792 flaps | none in 200 s / 2403 flaps / 8537 probes |
| 313 | deadlock after 7.4 s / 16 flaps | none in 200 s / 2370 flaps / 8462 probes |

The fix: `set_devices()` takes its own small lock and never waits on a running election;
`Election.stop()` and `Link.close()` have bounded joins (30 s, 5 s) and never join their
own thread. Two regression tests for this fail against the old `election.py`.

Whether the P0 450 s hang was this same deadlock cannot be proven (no stack was captured
then). It is the only hang-with-a-stack found.

## Other product bugs found and fixed

* A stopped node could build a new link (an election finishing during `stop()`).
* An unhandled `CancelledError` could kill the link thread (seen on 3.13).
* A taken port made the daemon crash with a traceback.
* A failed `Node.start()` left the node half-started, so a second `start()` silently did
  nothing.

## Test-side bug (B7)

`free_port()` closed its socket before the node bound the port, so another socket could
take it. The smoke script had the same flaw and could give two roles one port. Now
`tests/ports.py` picks from 20000-29999 (below the laptop's ephemeral range 32768-60999)
and reserves each number for the life of the process with an abstract unix socket.

## Port-in-use preflight

Hub (TCP) and LAN discovery (UDP) startup raise `addressing.PortInUseError`; the daemon,
relay, `relay_cli` and `scripts/lan_check.py` print one line naming the port, the setting
and, where `/proc` allows, the holding process (name only, never its command line) or
user, then exit 1. Tests use port 0, reserved ports and dummy listeners, never the
defaults.

## Per-test timeout

`pytest-timeout` is not installed, so `tests/conftest.py` has a small stdlib guard:
`faulthandler.dump_traceback_later(exit=True)`, 90 s per test
(`CLIPSYNC_TEST_TIMEOUT`, 0 disables; 360 s for G7, which re-runs the suite), also armed
during collection, between tests, after failures and at exit. A hang now dumps every
thread's stack and exits non-zero.

## Test edits (all of them)

Frozen acceptance tests: helper reason (B7) only. In each, the local `free_port()` was
removed and `from tests.ports import free_port` added. **No assertion changed.**

1. `tests/acceptance/test_clipsync_on_meshcore.py`
2. `tests/acceptance/test_daemon_acceptance.py`
3. `tests/acceptance/test_meshcore_exploratory.py`
4. `tests/acceptance/test_meshcore_groups.py`
5. `tests/acceptance/test_meshcore_hub.py`
6. `tests/acceptance/test_meshcore_lan.py`
7. `tests/acceptance/test_meshcore_state.py`
8. `tests/acceptance/test_peer_acceptance.py`
9. `tests/acceptance/test_resilience_acceptance.py`

Other test files:

| File | Edit | Why |
|---|---|---|
| `tests/test_relay_integration.py` | relay-restart test uses `free_port` | B7 |
| `tests/test_relay_transport.py` | 2 restart tests and the closed-port test use `free_port`; unused `import socket` removed | B7 |
| `tests/test_meshcore_lifecycle.py` | dead-port test uses `free_port`; unused `import socket` removed | B7 |
| `tests/ports.py` | new | B7 |
| `tests/conftest.py` | hang guard | fail fast |
| `tests/test_p0b_regressions.py` | new, 15 tests (suite 421 -> 436) | deadlock, bounded close, late reconnect, preflight |
| `scripts/smoke_two_processes.py` | same reserved-range `free_port` | B7 |

## Results (exact)

Full suite = one `pytest -q` run of everything. "4 parallel" etc. is how many suites ran
at once, used deliberately to get a failure rate.

### Before the fix (421 tests)

| Batch | Runs | Passed | Failed | What failed |
|---|---|---|---|---|
| 312 free, single | 1 | 1 | 0 | 60.22 s; slowest normal test 3.3 s |
| 312 free, 4 parallel | 48 | 39 | 9 | 2 exploratory "window missed"; 1 smoke Errno 98; 2 G7 with deadlock stacks (in S10); 1 G7 S10 "Send failed"; 1 G7 S3; 1 G7 Errno 98; 1 G7 300 s stall with no stack (run046, 335 s) |
| 313 free, 4 parallel | 40 | 39 | 1 | G7: S7 Errno 98 |
| 312 held, 3 parallel | 24 | 23 | 1 | G7: A7 partition test |
| 313 held, 3 parallel | 24 | 19 | 5 | all `test_daemon_process_exits_cleanly_on_sigterm_while_retrying` (`-15 == 0`) |

`test_s10` alone, 900 runs: 879 passed, **6 hangs**, 15 "Send failed: TimeoutError".

| Env | Runs | Passed | Hangs | Send failed |
|---|---|---|---|---|
| 312 free | 300 | 285 | 3 | 12 |
| 313 free | 200 | 200 | 0 | 0 |
| 312 held | 200 | 198 | 2 | 0 |
| 313 held | 200 | 196 | 1 | 3 |

`test_g3_per_group_election_isolated_failover` alone, 312, 16 parallel: 400/400.

### After the fix

Stress, many suites at once (436 tests, code of `12993b4`):

| Batch | Runs | Passed | Hangs | Failures |
|---|---|---|---|---|
| 312, 4 parallel | 48 | 47 | 0 | 1 `test_g3_per_group_election_isolated_failover` (line 448, lossy publish before failover) |
| 313, 4 parallel | 40 | 32 | 0 | 8, all the SIGTERM test (6 direct, 2 via G7) |

`test_s10` alone: 312 free 300/300, 313 free 200/200, 312 held 200/200, 313 held 200/200
(**900/900, 0 hangs**). `test_g3` alone, 312, 16 parallel: 400/400.

Regression tests: 15 passed (312 9.52 s, 313 12.37 s).

### Proof runs: back to back, one at a time, code of `910438f`

**40 runs, 40 x 436 passed, 0 failures, 0 hangs, 0 hang dumps.**

| Batch | Consecutive runs | Passed | Wall per run, min / mean / max (s) | Batch window (+05:30) |
|---|---|---|---|---|
| 312, ports free | 10 | 10 | 79.49 / 80.7 / 85.04 | 17:09:44 - 17:23:11 |
| 313, ports free | 10 | 10 | 98.92 / 102.9 / 107.78 | 17:23:11 - 17:40:20 |
| 312, ports held | 10 | 10 | 79.73 / 81.4 / 83.07 | 17:40:20 - 17:53:54 |
| 313, ports held | 10 | 10 | 98.02 / 101.3 / 105.90 | 17:53:54 - 18:10:47 |

Each 313 run has 1 warning, the deprecated `ConnectionClosed.code` in
`tests/test_relay_server.py` (also seen in the P0 run).

Smoke script, same code, 1 run each: **PASS** 1.98 s (312) and 2.83 s (313), failover
retries 0.

## Bugs still open (seen, not fixed)

| ID | Summary |
|---|---|
| B9 | SIGTERM test fails under heavy load: the signal handler is installed late in daemon startup and the frozen test sleeps 1.5 s. Older than this run. Idle startup is unchanged (313 about 0.52-0.61 s before and after; 312 0.13-0.15 s after) |
| B10 | `HubServer.stop()` closes clients before the listener, so a stuck client can keep the port bound after `stop()` returns |
| B11 | Load flakes, cause unknown: `test_g3_per_group_election_isolated_failover` (once), A7 partition (once, before the fix), exploratory "window missed" (twice before, not after) |
| B12 | One G7 stall of 300 s before the fix with no stack (run046). The guard did not yet cover that phase; not seen again |
| B13 | 313 printed 3 asyncio "Exception ignored in `_SelectorTransport.__del__`" TypeErrors during the flap run; unknown whether older |

## Assumptions

* Two clipsync instances of one user may still share the discovery port (unchanged).
* A discovery port held by anyone else is now fatal; before, it was only a warning.
* Naming the port holder is best-effort.
* Both units in `deploy/` have `Restart=on-failure`, `RestartSec=2s`, so a taken port
  would likely keep restarting the service (read from the files, not run under systemd).
  A hub port taken already crashed before this run; the discovery port case is new.

## Not done / not verified

* The real TV box and any two-machine sync: not touched.
* websockets 11-14 were not run.

## Notes

* No real clipboard, TV box, phone, tablet or gateway was touched; no `systemctl`; nothing
  used TCP 8765/8766. Nothing installed.
* Early helper scripts and logs of this run (and the P0 run) were written to the session
  scratchpad under `/tmp/claude-1000/` instead of a `/tmp/w11c-sandbox.*` directory, which
  the global rules require. Switched part way through.
* The shell command guard refused some commands; replaced with literal ones.

## Revert

Whole run:

```bash
git checkout fix/p0-websockets-and-ports
```

```bash
git branch -D fix/p0b-flakes-and-preflight
```

Single commits, newest first so they apply cleanly: `git revert 910438f`,
`git revert 12993b4`, `git revert 24959ed`, `git revert effb5f8`, `git revert 443e673`,
`git revert bd82c00`. The regression tests in `12993b4` cover both the deadlock fix and
the preflight, so revert it before either of those.
