# 2026-12-30: security page (build plan part 0b)

Run by Claude Code (Sonnet 5.6), unattended, from Harsh's work queue (item `clipsync-part0b-security-page`,
attempt 1). Version described: `main` at `132b448` plus this branch's two fixes.

| What | Value |
|---|---|
| Date and time | 2026-12-30 23:10 to 2026-12-31 00:05 IST |
| Laptop | OLD laptop `harsh-patel-asus-vivobook`: ASUS VivoBook X521FL, Intel Core i7-10510U (4 cores, 8 threads), 7.1 GiB RAM, Ubuntu 26.04.1 LTS, GNOME Shell 50.1, kernel 7.0.0-56-generic |
| Repo and branch | `clipsync-lab`, `docs/security-page` (worktree of its own), base `origin/main` `132b448` |
| Commits | `5d3984e` tests, `9fde667` B79, `3af0ef6` B80, `6bf26e3` the page, then the docs and this record |
| Tools | git 2.53.0, agy 1.6.6 (one code search, checked by hand), pytest 9.2.0, cryptography 51.0.1 |
| Not run | Kotlin and Go tests (no JDK or `tsbridge.aar` on this laptop; no Android or Go code changed). No device, box or live daemon was touched |

## What was done

* `docs/security.md`: the page the plan asks for, linked from the README (three places).
* `tests/test_security_page.py`: fails when a file, function or test the page cites no longer exists.
* New tests for claims that had none: `tests/test_security_claims.py`, `tests/test_debug_log_secrets.py`,
  `tests/test_relay_url_needs_key.py`.
* Two leaks found while checking the claims, both fixed (B79, B80).

## Tests

| Run (full suite, `python3 -m pytest -q`) | Result | Time | Load average at start |
|---|---|---|---|
| Baseline at `132b448`, 3.12.15, websockets 15.0.1 | 753 passed, 2 failed; the 2 rerun alone: 2 passed (755) | 329.69 s | 7.43 |
| With the fixes, same environment (before the last 4 tests were added) | 768 passed, 0 failed | 320.18 s | 8.60 |
| Gate 1: 3.12.15, websockets 10.4, Pillow 13.0.0 | 772 passed | 303.42 s | 7.21 |
| Gate 1: 3.13.16, websockets 15.0.1, no Pillow (like the box) | 762 passed, 10 skipped (need Pillow) | 308.28 s | 6.27 |
| Gate 2: 3.12 / 3.13 | 772 passed / 762 passed, 10 skipped | 308.46 s / 293.96 s | 6.30 / 6.53 |
| Gate 3: 3.12 / 3.13 | 772 passed / 762 passed, 10 skipped | 310.15 s / 293.97 s | 8.14 / 7.27 |

772 is the 755 of `main` plus 17 new tests. The B79 test was also run on websockets 10.4 with the fix taken out: it
failed there too, and passed with it. Other work was running on the laptop throughout (12 `claude` processes).

The first baseline run showed 2 failures that came from this run's sandbox, not the code: its temp path made
AF_UNIX socket paths too long. With `TMPDIR` and `--basetemp` set to the short sandbox path both passed.
No timing or performance was measured, so `QUIET` was not set.

## Bugs

| ID | What | State |
|---|---|---|
| B79 | `--log-level DEBUG` printed `Authorization: Bearer <token>` (websockets' own logging), on the client and on the hub. Confirmed with a probe, then a test that failed before the fix | Fixed (`9fde667`), installed nowhere |
| B80 | `relay_url` mode with no `e2e_key` to another machine sent plain text, with no refusal or warning. Test failed before the fix | Fixed (`3af0ef6`), installed nowhere |

Found and not changed (listed on the page under "What is NOT protected"): synced clips are not marked sensitive
on Android; received images stay unencrypted in the app's cache; the config file's permissions are not checked;
the clip header (author, addressee, time, type) is not authenticated; a restarted receiver accepts a replayed
clip; no flood limit; the installed Android app is a debug build.

Claims with no test, said so on the page: the phone refusing to connect without a key, encryption at rest on
Android, the caller checks inside the helper, the helper's own-address filter, the systemd sandbox settings.

## Choices made (and how to undo each)

| Choice | Why | Undo |
|---|---|---|
| B79: drop only the DEBUG records of `websockets.client` and `websockets.server`, with a logging filter set when `meshcore.link` is imported | Changes no logger's level (a test forbids that) and covers both websockets APIs. Cost: `--log-level DEBUG` no longer shows websockets' own frame log | `git revert 9fde667` |
| B80: refuse `relay_url` to another machine without `e2e_key`; `allow_insecure = true` still allows it | Same rule the meshcore path already has. No installed config uses `relay_url` | `git revert 3af0ef6`. PR #2 removes the mode: on a conflict take PR #2's side and delete the function and `tests/test_relay_url_needs_key.py` |
| The page cites `file::name`, not line numbers, and a test checks them | Line numbers go stale at once | delete `tests/test_security_page.py` |
| Manifest checks as Python tests of the XML | No Android tools on this laptop | `git revert 5d3984e` |
| Protections on the unmerged `feat/easy-setup` are named under "Not on `main` yet", with no claims | The page describes what is in the code | edit that section |
| The README's state table was brought up to date from the 2026-12-24 deploy record | It still said the box and laptops ran the 2026-12-18 code | `git revert` of the docs commit |

Whole run: `git revert` the branch's commits, or simply do not merge the draft PR.

## Done / To do / Bugs

* **Done:** page, README link, 2 fixes with tests, tests for uncovered claims, handbook (08, 09, 10, README),
  `STATUS.md`, this record.
* **To do:** run the Kotlin and Go tests the page cites on a laptop with the Android tools; add a test for the
  phone's missing-key refusal; decide whether received clips should be marked sensitive on Android (it would hide
  the paste preview); update the page when `feat/easy-setup` and PR #2 merge (PR #2 removes `relay_url` and renames
  `tests/test_relay_server.py`, so `test_security_page.py` will point at the lines to change).
* **Bugs:** B79 and B80 fixed; B4 open.

## NEEDS_HARSH

Nothing blocks. Review and merge the draft PR when you like. The fixes reach the box and the laptops only at
their next update.

## Tracker entry

2026-12-30: clipsync part 0b (security page) done on `docs/security-page` (draft PR), not merged. `docs/security.md`
lists what is and is not protected; 2 leaks found and fixed (B79 token in DEBUG logs, B80 plain text in the old
`relay_url` mode), not installed on any device.
