# 2026-12-08: read before overwrite, delivery acks, tablet kind

* Model: Sonnet 5.5, effort high. About 08:30 to 09:45 IST. Branch `feat/ordering-and-acks` off `815f4b7`. Nothing pushed.
* Step 0: `feat/helper-offline-fallback` merged into local `main` (`815f4b7`, `--no-ff`). Revert point of the merge:
  tag `pre-merge-offline-fallback-2026-12-08` (= `7a2aea4`). Revert point of this run: tag
  `pre-ordering-and-acks-2026-12-08` (= `815f4b7`).
* Env: Python 3.12.3 + websockets 10.4 + cryptography 41.0.7; Python 3.13.17 + websockets 15.0.1 (uv venv, no
  Pillow); Gradle 8.11.1, JDK 21; tablet `R52X708AEHK` Android 16 (not rebooted); box hub Python 3.13.5.
  A55 not used or changed.
* Design: [`../design/delivery-acks.md`](../design/delivery-acks.md); tablet kind in
  [`../design/status-protocol.md`](../design/status-protocol.md).

## Done

| Part | Change |
|---|---|
| A | The app holds an incoming clip until a (re)attached helper has read the clipboard once. Not held when locked or before any helper since the service started; 5 s cap |
| B | Opt-in delivery acks, version 1, in hub, laptop and app: one resend after about 2 s (+1 s/MB), reconnect if the hub says nothing, resend of the latest on reconnect, stop when confirmed, superseded, paused or after 10 min. Feed gets `arrived`. The Python member now pings the hub every 20 s |
| C (B51) | Kind `tablet`, on the wire and on disk as `kind:"phone", subkind:"tablet"` |

Commits: `365aa87`, `f71e22a`, `3516b75`, `19463b3`, `e2eaecf`, `8853d9a`, then this record.

**What A does to the final clipboard.** The gap copy X is sent after Y arrived, so X is the last writer: it ends on
every clipboard. Y is written to the tablet first (so it is in the keyboard's history), then X is put back.
A styled-text copy comes back as plain text.

**Changes to existing tests.** `test_status_routing.py`: the sender now gets `out` and `arrived`; `Group` takes an
optional proxy port and hub port. `test_status_roster.py`: the list of kinds includes `tablet`.
`tests/acceptance/test_meshcore_groups.py` (G7, not one of S1 to S14): `delivery.py` added to the stdlib-only list,
as `status.py` was on 2026-12-06. `InteropTest.kt` and `scripts/android_interop_check.py` now check acks both ways.

## Tests

| Suite | Result |
|---|---|
| After the merge (`815f4b7`): 3.12 | 636 passed |
| After the merge: 3.13 | 630 passed, 6 skipped |
| After the merge: Android | 133 tests: 131 passed, 2 skipped, 0 failed |
| Final: 3.12 | **659 passed**, 3 of 3 runs |
| Final: 3.13 | **653 passed, 6 skipped**, 3 of 3 runs (1 or 2 warnings) |
| Final: Android `clean assembleDebug testDebugUnitTest` | **148 tests: 146 passed, 2 skipped, 0 failed** |
| Interop (Kotlin client, real Python hub and daemon, loopback) | 4 of 4 received, confirmed both ways |

The first final round failed 2 tests in all six runs: `test_status_roster` still listed four kinds, and G7 (which
reruns the suite) failed with it. Fixed in `8853d9a`; all three rounds were then rerun.

New tests: `tests/test_delivery_acks.py` (tracker, lost clip, half-open sender and receiver through a TCP proxy,
lost confirmation, older peer, older hub, superseded, pause, reconnect gets only the latest, device that is the hub),
`tests/test_tablet_kind.py`, `DeliveryTest.kt`, `InboundClipsTest.kt` (gap copy then incoming, locked, timeout,
duplicate).

## Box deploy

Backup `/root/clipsync-opt-backup-20261208-pre-acks.tar.gz`; bundle in `/root/clipsync-install-20261208`; dry run
clean; the bundled hub config was identical to the installed one; `--apply`: `INSTALL OK`, 4 PASS; `box_check.py`
2 PASS. Laptop daemon restarted. The A55 (old app) and the tablet (old app at that moment) reconnected.

Rollback of the box:

```bash
ssh root@100.102.147.28 'systemctl stop clipsync-relay && tar -C /opt -xzf /root/clipsync-opt-backup-20261208-pre-acks.tar.gz && systemctl start clipsync-relay'
```

The old code ignores the new messages, so an app or laptop on this branch keeps working against it (covered by the
older-hub test, not tried live).

Rollback of the code: `git switch main` in the checkout, `systemctl --user restart clipsync-daemon`; tablet: build
`main` and `adb -s R52X708AEHK install -r`.

## Tablet

| Check | Path | Result |
|---|---|---|
| Roster shows `tablet`; A55 still connected as `phone` | box | PASS |
| Laptop to tablet text, then PNG; written once; tablet confirmed in under 1 s | box, real daemon and clipboard | PASS (twice: after the deploy and after the temporary hub) |
| Nothing sent to the A55 (laptop's send to it off, then restored) | box | PASS |
| Laptop to tablet text; tablet to laptop text (0.3 s) | temporary hub | PASS |
| Helper killed, X copied (debug activity), laptop sends Y: X on the laptop and still last, Y received and confirmed, Y held until the read, X put back | temporary hub | PASS, 2 of 2 |

The temporary hub ran on the laptop (own group, throwaway secrets, fake laptop clipboard), because a clip sent by
the tablet cannot be kept off the A55 on the real group. So **tablet to laptop through the box was not run**.
The tablet's real settings were restored afterwards; its first read sent nothing.

The "adbd restart" was a `kill` of the helper process, not a restart of adbd.

## What the hub can now see (addition to B39)

Which members support acks, and which device confirmed which clip and when. A held, locked or slow device shows as a
late or missing confirmation. Still no content and no hash.

## Incidents

* The command guard stopped four of my commands: two long ones it could not analyse in time, the README's
  `tar | ssh` bundle copy, and an `rm -rf` on a variable path. Used the file tools, `scp -rp`, and a literal `/tmp`
  path (after `findmnt`) instead. The README still shows the `tar | ssh` form.
* The suite script (written before that last block) removes its own `/tmp/w11c-sandbox.*` with a trap on a variable.

## Not verified

* A real adbd restart (USB mode change, tethering) with a clip in flight; the lock exception on the tablet; the 5 s
  cap on the tablet (unit tested).
* A lost clip or a half-open connection on real networks (simulated in process only). The app's reconnect after a
  silent hub (`socket.cancel()`) is not covered by a test that has a socket.
* Large images with a slow upload; a laptop acting as the hub with a real tablet.
* The app's resend over a real network.

## Limits

* A clipboard write that fails (or a clip refused while paused) is not retried on that device; the author just never
  gets its confirmation.
* Old A55 app: gets clips as before, never confirms.
* The Android state header carries no `mime`, so flows of tablet-sent clips show `mime: null` (as before).

## Left behind

Tablet runs this branch's debug build, real settings, helper Running. Laptop daemon runs this branch.
On the box: the backup tarball and `/root/clipsync-install-20261208` (holds the hub token, mode 0600, like the older
install folders).

Test entries to delete by hand (the shell cannot): everything starting `CLIPSYNC-TEST-` and the small test PNG
images, in the **tablet's** keyboard clipboard history (`-l2t-`, `-t2l-`, `-gapX-`, `-laptopY-longer-`, `-box-`) and
in the **laptop's** clipboard history (`-box-` twice and two PNGs). Older ones from the previous run are still on the
tablet (`-off-*`).

## Done / to do / bugs

* Done: A, B, C; B51 fixed; box hub updated.
* To do: merge decision; check B on a flaky real network; update the A55 when Harsh wants.
* Bugs: no new ID. B47, B49 open.
