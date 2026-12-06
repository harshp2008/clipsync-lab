# 2026-12-07: persistent laptop daemon unit, and B41

* Time: about 02:30 to 03:10 IST. Model: Sonnet 5.5 (`claude-sonnet-5-5`), effort low.
* Branch `fix/laptop-unit-b41` from `main` `453df41`; merged into local `main`; nothing pushed.
* Laptop: Python 3.12.3; 3.13.17 venv (websockets 15.0.1, no Pillow), recreated in a `/tmp/w11c-sandbox.*` and removed.
* Revert: tag `pre-laptop-unit-b41-2026-12-07` (= `453df41`); live unit rollback in `docs/project/11`.

## Asked and done

1. Persistent user unit `~/.config/systemd/user/clipsync-daemon.service`, enabled; template in
   `deploy/clipsync-member.service`; drop-in `box-hub.conf` and its folder removed. `phone-test.toml` untouched.
2. B41 fixed.

## Found at the start

No daemon was running and no transient unit was left: the journal shows it stopped on 2026-12-06 19:31:22,
and the laptop booted at 19:48. So there was no old unit to copy the environment from, and no downtime to
minimise at install. One later restart (02:51:48 to 02:51:49) applied the final `ExecStart`.

## Unit decisions

* Lingering is **on** (not changed), so `default.target` starts the unit at boot, before any desktop. The daemon
  would then exit 2 and, as required, not restart. `ExecStart` therefore waits for the session to publish
  `DISPLAY`, exits 75, and the restart gets the session environment.
* `PartOf=graphical-session.target` and a second `WantedBy=` on it: stop at logout, start at the next login.
* `RestartPreventExitStatus=2 3`, `RestartSec=10s`, 10 starts per 600 s.
* `PrivateTmp=true` is required by the frozen test D5. This laptop's user manager ignores it (the daemon shares
  the shell's mount namespace).

## B41: the guard

The old guard compared a before/after snapshot of the real state directory, which cannot tell who wrote, so
the live daemon's rewrite of `known_devices.family-a.json` failed it. The new guard (`tests/state_guard.py`) is
a CPython audit hook inside the test process: it records every write, create, rename or delete under the real
directory, from collection onwards, and nothing done by other processes. It is simple and has no timing
dependence. Its limit: it does not see writes by child processes a test spawns; those inherit the redirected
`HOME` and `XDG_*`, and `test_default_state_writes_cannot_escape_the_temp_dir` covers that path. A new test
uses a temp-dir stand-in: another process's write is ignored, a deliberate write, rename, delete and mkdir are caught.

## Tests

| Run | Result |
|---|---|
| First attempt, 3.12 x3 | 633 passed, **3 failed** each (my first unit file: D5, the p0c unit test, and g7) |
| First attempt, 3.13 x1 | 627 passed, 3 failed, 6 skipped; then cut off by my own 590 s `timeout` |
| Final, 3.12 x3, daemon running | 636 passed each (114, 116, 115 s) |
| Final, 3.13 x3, daemon running | 630 passed, 6 skipped, 1 warning each (138, 140, 144 s) |

`tests/test_p0c_regressions.py` changed: it required `RestartPreventExitStatus` to be exactly `3`; it now
requires 3 to be listed, and 2 as well for the member unit. No acceptance test changed.

## Verified live

* `systemd-analyze --user verify` rc 0; `is-enabled` enabled; active; no drop-ins; not transient.
* `clipsync status`: hub `relay` (TV box hub); colours box-check 1, laptop 0, phone 2, claude-probe 3, the same
  as the 2026-12-06 record.
* One text clip laptop to hub: the hub's stored frame had author `laptop`, `text/plain`, newer than the copy
  (read by a short probe joining as `box-check`; header only). Clipboard text restored. Done again after the restart.
* The no-`DISPLAY` branch, run by hand in a shell: exit 75.

## Not verified

* **Reboot test pending**, including start before login and logout/login.

## Incidents

* The command guard (dcg) blocked three of my commands: a temp-file delete, a shell `eval` in the first unit
  design, and a redirect to a variable path. Each was replaced by a simpler step (no temp test, no `eval`,
  a literal path).

## Done / to do / bugs

* Done: persistent unit, B41.
* To do: reboot test. Bring `main` into `feat/embedded-helper` (it does not have the B41 fix yet).
* Bugs: none new.
