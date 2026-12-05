# Run record: P0c restart loop + SIGTERM race (2026-12-04)

| Field | Value |
|---|---|
| Date | 2026-12-04 |
| Start / end | 18:17:25 / about 21:00 +05:30. The session ended once during the run; batches stopped and were restarted at 19:10 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort medium |
| Prompt | CC-clipsync-p0c-restart-loop-and-sigterm |
| Branch | `fix/p0c-restart-loop-and-sigterm` from `fix/p0b-flakes-and-preflight` @ `21b9b1f`. Not merged, not pushed |
| Commits | `ac7c931` SIGTERM test wait, `58a62bf` fixes, units, docs and tests, then the docs commit holding this file |
| Env 312 (laptop) | Python 3.12.3, websockets 10.4, cryptography 41.0.7, pytest 7.4.4 |
| Env 313 (box-like) | Python 3.13.17, websockets 15.0.1, cryptography 43.0.0, pytest 9.2.0 (venv reused) |

## Root cause of the SIGTERM failure: PRODUCT CODE and the test

**The daemon installed its SIGTERM handler late**, after its heavy imports, config load and
object building. A SIGTERM in that window killed it with the default action (exit -15,
no cleanup). This is a real product bug, of low severity.

**The test slept a fixed 1.5 s** before signalling, so under load it signalled a process
that was still starting.

Both needed fixing. With the product fix and the old test, the test still failed under
heavy load, because interpreter startup alone can exceed 1.5 s.

Fix:

* `clipsync/daemon.py` records an early SIGTERM before the heavy imports (only when run as
  `__main__`), and installs the real handlers before building clipboard and transport, and
  before `node.start()` on the relay path.
* The test now waits for the daemon to log that it is retrying, then signals.

Still unprotected: interpreter startup before `daemon.py` runs, and the `clipsync`
console-script entry point. `--once` keeps the default SIGTERM action.

## The failover test: a different cause

`test_g3_per_group_election_isolated_failover` is **not** the SIGTERM bug. The test uses a
50 ms probe timeout (`PROBE_TIMEOUT=0.05`), which load exceeds. The same code with 1.0 s in
a throwaway copy passed 500/500. No product change; the test was **not** edited, so it can
still flake under load.

## Discovery port and restart loop

* Taken LAN discovery port (UDP 48766): one warning, the node continues without discovery.
* Taken hub TCP port: still fatal, now **exit 3** (`EXIT_PORT_IN_USE`).
* Both units: `RestartPreventExitStatus=3`, `RestartSec=10s` (was 2s),
  `StartLimitIntervalSec=600`, `StartLimitBurst=10`, `Restart=on-failure` unchanged.
* `systemd-analyze verify` on both units (member with `--user`): rc 0, no output. Nothing
  was installed, enabled or started.
* `scripts/lan_check.py` still exits 1: it only checks discovery.

## Test edits (all of them)

| File | Edit | Why |
|---|---|---|
| `tests/acceptance/test_resilience_acceptance.py` (**frozen**) | import `wait_for_stderr`; `time.sleep(1.5)` replaced by a wait for "Transport connect failed"; the text read while waiting is prepended to `err`. **No assertion changed** | timing helper |
| `tests/procwait.py` | new | timing helper |
| `tests/test_p0b_regressions.py` | discovery-port test now expects "runs without discovery"; daemon and relay_cli port tests expect exit 3 | behaviour change asked for |
| `tests/test_p0c_regressions.py` | new, 6 tests: SIGTERM at 4 points of startup, 2 unit-file checks | suite 436 -> 442 |

## Results (exact)

Hang runs were 0 in every batch below.

### SIGTERM test alone, 200 runs each, 20 parallel, 44 CPU busy-loops (22 cores)

| Code | 312 passed / failed | 313 passed / failed |
|---|---|---|
| before (`21b9b1f`) | 36 / 164 | 2 / 198 |
| product fix, ORIGINAL test | 135 / 65 | 78 / 122 |
| after (`58a62bf`) | **200 / 0** | **200 / 0** |

### Failover test alone, 22 parallel, 44 busy-loops

| Code | 312 | 313 |
|---|---|---|
| before | 257 passed / 43 failed of 300 | 162 / 38 of 200 |
| experiment only: test probe timeout 1.0 s | 300 / 0 | 200 / 0 |

Failing lines on 312 before: 439 x8, 442 x4, 448 x12, 451 x3, 463 x12, 464 x2, 472 x2.

### Heavy parallel full suite (same shape as P0b: 4 suites at once)

| Batch | Before (`12993b4`, 436 tests, from P0b) | After (`58a62bf`, 442 tests) |
|---|---|---|
| 312, 48 runs | 47 passed, 1 failed (G3) | 47 passed, 1 failed (exploratory "window missed") |
| 313, 40 runs | 32 passed, 8 failed (all SIGTERM) | **40 passed, 0 failed** |

A first 312 batch was cut off when the session ended: 24 runs finished, 23 passed, 1 failed
(G7, whose inner suite hit the same exploratory "window missed"). Not counted above.

The exploratory failure is `test_copy_during_failover_is_delivered_after_recovery`,
line 103: the test requires the new hub not to be up yet, and it already was.

### Clean proof runs, one suite at a time

| Batch | Consecutive runs | Passed | Wall per run, min / mean / max (s) |
|---|---|---|---|
| 312 | 10 | 10 x 442 | 79.39 / 122.41 / 146.75 |
| 313 | 10 | 10 x 442 | 143.27 / 178.28 / 206.36 |

These are slower than P0b (means 81 and 103 s). Another program on the laptop
(`metro.exe`, about 4 cores, running 1 h 38 min at 20:56) was probably competing; not
verified. So the proof runs were not on an idle machine.

Before the batches, one full run each also passed: 312 442 in 86.06 s, 313 442 in
119.90 s (1 deprecation warning).

## Bugs

| ID | State |
|---|---|
| B9 SIGTERM during startup | fixed here |
| B11 G3 failover | cause found: 50 ms test probe timeout under load; test unchanged, still open |
| B11 exploratory "window missed" | still flaky under heavy load; test timing |
| B11 A7 partition | not seen this run; cause still unknown |

## Assumptions

* Exit code 3 for a taken port; back-off 10 s, at most 10 starts per 600 s.
* Exit 2 is still retried, bounded by the start limit.
* Two clipsync instances of one user may still share the discovery port (unchanged).

## Not done / not verified

* Units not run under a real systemd.
* TV box, two-machine sync and websockets 11-14: not run.
* No real clipboard, TV box, phone, tablet or gateway was touched; no `systemctl`; nothing
  used TCP 8765/8766.

## Merge the whole chain into main (NOT run)

`main` (`475b700`) is an ancestor of this linear chain. With a clean working tree:

```bash
git checkout main
```

```bash
git merge --no-ff diag/clipsync-audit-2026-12-04
```

```bash
git merge --no-ff fix/p0-websockets-and-ports
```

```bash
git merge --no-ff fix/p0b-flakes-and-preflight
```

```bash
git merge --no-ff fix/p0c-restart-loop-and-sigterm
```

## Revert

Whole run:

```bash
git checkout fix/p0b-flakes-and-preflight
```

```bash
git branch -D fix/p0c-restart-loop-and-sigterm
```

Single commits, newest first: `git revert 58a62bf`, then `git revert ac7c931`.
