# 2026-12-07: merge `feat/embedded-helper` into `main`

* Time: about 03:15 to 03:50 IST. Model: Sonnet 5.5, effort low.
* `main` `7a7bc15` + `feat/embedded-helper` `ade9d7b` = merge commit `789ce76`. Nothing pushed.
* Revert tags: `pre-merge-helper-main-2026-12-07`, `pre-merge-helper-branch-2026-12-07`.
  To undo on `main`: `git revert -m 1 789ce76`.

## Conflicts

Two docs. `09`: kept `main`'s B41 row unchanged and took B42 to B46 from the branch (the branch's B41 row also
explains the old teardown ERROR: it was the same guard). `11`: kept `main`'s Python rows.
`deploy/`, `tests/`, `clipsync/` and `meshcore/` are identical to `main` before the merge.

## Tests (laptop daemon running)

| Suite | Result |
|---|---|
| Python 3.12.3, three runs | 636 passed each |
| Python 3.13.17, first three runs | 630 passed 6 skipped; **1 failed** 629 passed 6 skipped; 630 passed 6 skipped |
| `test_g7_clean_shell_has_no_logging_noise` alone, 3.13, ten times | 10 passed |
| Python 3.13.17, three more runs | 630 passed, 6 skipped each |
| Android `clean assembleDebug testDebugUnitTest` | BUILD SUCCESSFUL; 107 tests, 105 passed, 2 skipped; debug APK 27,006,191 bytes |

The merge adds no Python tests. The 3.13 venv was recreated in a `/tmp/w11c-sandbox.*` and removed.

B47: the one g7 failure. Its output was not captured, so the cause is unknown. Not reproduced; not tried under load.

## Live

Daemon restarted from `main`: active, enabled, hub `relay`, colours unchanged. A test text clip reached the box
(stored frame: author `laptop`, `text/plain`, newer than the copy). The probe joined as `box-check` and read the
header only. Clipboard text restored. Nothing on the box was changed.

## Not verified

* Phone not touched: the merged APK was not installed. Neither the built-in helper nor the Shizuku fallback switch
  was run on a device in this run; the evidence is the build and unit tests, plus the 2026-12-06 records.
* Reboot test of the laptop unit.

## Done / to do / bugs

* Done: merge.
* To do: reboot test; the phone steps in the embedded-helper record.
* Bugs: B47 (open, low).
