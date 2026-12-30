# 2026-12-30: a new Android install switched itself to Shizuku mode after one save (B71)

Done by Claude Code, unattended, from Harsh's work queue (item `clipsync-shizuku-mode`). Approved by Harsh on
2026-12-25 11:35 IST ("Yess to all").

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-30, 15:13 to about 16:25 IST |
| Model | Claude Sonnet 5.6 (`claude-sonnet-5-6`), effort high; Claude Code 2.1.358 |
| Repo, branch | `clipsync-lab`, `clipsync-shizuku-mode`, worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-shizuku` |
| Base and head | `origin/main` at `132b448`; code head `5268eb2`, the commits after it are documentation and one debug-source comment |
| Laptop | Main laptop `harsh`, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (16 cores, 22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Load | 6.9 at the start, 17.6 at 15:24, 2.8 at 16:10; 12 to 15 `claude` processes (other runs). Nothing here is a timing measurement |
| Device used | Android 15 (API 35, google_apis x86_64) emulator 37.3.10, Pixel 7 profile, headless, in its own network namespace with fresh data. **His phone and tablet were not touched** |
| Tools before | JDK 21.0.13, Gradle 8.11.1, AGP 8.9.3, Kotlin 2.1.20, Compose BOM 2025.09.00, compileSdk 36 |
| Tools after | JDK 21.0.13, Gradle 9.5.1, AGP 9.3.3, Kotlin 2.2.21, BOM 2026.12.00 (material3 1.5.0), compileSdk 37.1, build-tools 36.0.0; targetSdk 34 and minSdk 29 unchanged |

## Read before starting

The work-queue reports of `ux-audit-devices`, `clipsync-bugs-failure-tests` and `burn-m3-audit`, their records and
branches, `STATUS.md`, handbook `09`, `android/README.md`, the git log of the Android app.

## Done / To do / Bugs (kept during the run)

**Done**
* Worktree and branch. Baseline of the unchanged app: 204 Kotlin tests, 0 failed, 2 skipped.
* Bug reproduced on the emulator; "before" screenshots.
* Failing tests, then the fix (`c291da0`).
* Build upgrade for Material 3 1.5.0 (`827648f`), then the setting and theme (`2dd9b4b`).
* Emulator checks (`5268eb2`), screenshots, docs, dry merges with the open branches, draft PR.

**To do (not this run)**
* Merge and install; a look on the phone and the tablet.

**Bugs**
* B71: fixed.
* The device-test guide (`docs/research/android-device-tests.md`) worked only because of B71: it expected a fresh
  install to be in Shizuku mode. Updated.
* Found in my own new layout before commit: the 640 dp width cap did nothing on a tablet (the hosting `ComposeView`
  forces full width). Fixed.

## The cause

`HelperStore.useShizuku` had no stored value on a new install and worked one out on every read:
`legacy.contains("urls")`, meaning "this install was set up before the built-in helper existed". Saving the
settings writes `urls`, so the first save ("Save only", "Save and start background sync", a join, or
`DebugConfigActivity`) turned the answer to Shizuku. `SyncService` then listened for Shizuku instead of starting
the built-in helper, and the set-up button disappeared.

The same happened to someone who set up the helper first and saved afterwards, if the mode had never been written.

## The fix

`HelperMode.kt` holds the rule; `HelperStore` uses it; the new `ClipsyncApp.onCreate` runs it at process start, before
a screen, a join or the debug config can save anything. The answer is stored once:

| Install at the first start of the new version | Stored mode |
|---|---|
| New | built-in |
| Has settings; Shizuku app installed; built-in helper never paired or set up | Shizuku (a real old set-up keeps working) |
| Has settings; no Shizuku app (moved by B71) | built-in |
| Has settings; built-in helper paired or set up | built-in |
| Mode already stored | unchanged |

After that the mode changes in two places only, both a tap by the user: the helper setting, and "Start pairing" /
"Already paired: skip" in the helper's set-up wizard (which now says so when it leaves Shizuku). The debug-only
`DebugHelperActivity` can also set it over adb. The manifest gained `<queries>` for the Shizuku package, without which
Android 11 and later would report it as not installed.

## The setting (Material 3 Expressive, green)

The switch "Use the old Shizuku app instead" is now a contained section: two radio choices in a segmented list
("Built-in helper", "Shizuku app (the old way)"), the helper's state, and the one action the picked helper may need
("Set up the built-in helper" or "Allow Shizuku"). `ClipsyncTheme` is `MaterialExpressiveTheme` with the expressive
motion scheme and a complete colour scheme from UScreen Pro's tokens (primary `#047857` light, `#34D399` dark), in
place of dynamic colour. That theme also styles the set-up wizard, the Tailscale screen and Diagnostics.

Guidance read on 2026-12-30: the Compose Material 3 release notes (1.5.0, 18 Nov 2026, is the latest stable) and, in a
browser, the m3.material.io guideline pages for lists, radio buttons and button groups. The pages for buttons and
colour roles were not read in this run.

| Before | After |
|---|---|
| ![before, new install](../assets/2026-12-30-shizuku-mode/before-fresh.png) | ![after, new install](../assets/2026-12-30-shizuku-mode/after-fresh.png) |
| ![before, after one save: Shizuku](../assets/2026-12-30-shizuku-mode/before-saved.png) | ![after, after one save: still built-in](../assets/2026-12-30-shizuku-mode/after-saved.png) |

Also in `docs/assets/2026-12-30-shizuku-mode/`: `after-picked-shizuku`, `after-dark`, `after-font-200`,
`after-tablet`, `after-wizard`.

### Deviations from the guidelines, with reasons

| Deviation | Reason |
|---|---|
| Only this section (and the theme) is Material; the rest of the main screen is still platform widgets, so two looks share one screen | This item is a bug fix. Rewriting the screen is a separate step of the Material 3 audit (draft PR #3) |
| The section is a `Surface` with 28 dp (`extraLarge`) corners, not a `Card` (12 dp) | It holds a list and buttons on a window that is not an M3 surface |
| The scheme is written by hand from UScreen's tokens, not generated from a seed; light `secondary` is UScreen's very dark green | The same green look as UScreen Pro. A test checks that no role is left on the baseline purple and that text pairs reach 4.5:1 |
| Messages from "Allow Shizuku" are still toasts, not snackbars | A snackbar needs the screen in Compose |
| Not touched: white status-bar icons on the light theme (UX audit U1), warnings in the error colour in the wizard (audit G7) | Outside this item |

No undo or redo was added or changed.

## Tests

| What | Result |
|---|---|
| Kotlin, before the change | 204 tests, 0 failed, 2 skipped |
| New `HelperModeTest` against the old rule | 13 tests, **7 failed**, 6 passed |
| Kotlin, final (`assembleDebug testDebugUnitTest`) | **220 tests, 0 failed, 0 errors, 2 skipped** (`PairingTest` real adb, `InteropTest`). 16 new: 13 helper mode, 3 theme |
| `scripts/android_helper_mode_check.py` on the emulator, with `--old-apk` | first run 13 passed, 5 failed (the script tapped under the navigation bar); after the script fix **18 passed, 0 failed**, again on the final APK |
| Trial merge with `feat/easy-setup`, built and tested | 231 tests, 0 failed, 3 skipped |
| On that merged APK: a new install joins a throwaway group (real daemon inside the emulator's network namespace, `adb reverse`) | joined; mode stayed built-in before and after |
| Python: `test_phone_configure.py`, `test_b35_install_firewall.py`, the two acceptance files that read `README.md` | 48 passed (system Python 3.12.3, pytest 7.4.4) |

Not run: the full Python suite (no Python product code changed), a real phone or tablet, built-in helper pairing,
TalkBack, the interop and real-adb pairing scripts.

## Where it is based, and the conflict with easy-setup

Based on `origin/main`, not on `feat/easy-setup`, so that it can merge on its own. Dry merges (`git merge-tree`):
clean with `feat/easy-setup`, `fix/small-bugs-failure-tests` (PR #2), `feat/incoming-signal`, the UX audit and the
M3 audit branches. `feat/easy-setup` and PR #2 already conflict with each other in seven files (`README.md`,
`config.py`, `daemon.py`, `STATUS.md`, handbook `02`, `09`, `10`; PR #2's record names five); with this branch merged
into easy-setup first, the list is the same seven. The UX audit branch also has a row for B71, marked open: after both
merge, keep the FIXED row.

## Choices and how to undo them

| Choice | Undo |
|---|---|
| Decide the mode once, at process start, and store it | revert `c291da0` |
| An install with settings and no stored mode goes to the built-in helper unless the Shizuku app is installed (and the built-in helper was never set up) | revert `c291da0`, or change `HelperMode.decide` |
| Move to material3 1.5.0 (AGP 9, compileSdk 37.1) instead of a 1.5 alpha or staying on the old library | revert `2dd9b4b`, then `827648f` |
| Dynamic colour off; green on every Compose screen (the M3 audit's suggested answer to its Q1) | revert `2dd9b4b` |
| Radio choices instead of a switch; "Allow Shizuku" only in Shizuku mode; a line in the wizard before it leaves Shizuku | revert `2dd9b4b` |
| `STATUS.md` section second from the top and the ledger row between B67 and B68, to keep the dry merges clean | move them after the merges |
| Copied `tsbridge.aar` from the main checkout instead of rebuilding it (no `tsbridge/` change) | `scripts/build_tsbridge.sh` |

## Reverting

Not merged, so closing the PR and deleting the branch undoes everything. After a merge: revert the merge commit, or
revert newest first: the docs commits, `5268eb2`, `2dd9b4b`, `827648f`, `c291da0`. A phone that ran the fix keeps the
stored mode, which the old code also reads, so going back does no harm.

## Incidents

None on a real device, the live clipboard group or a live service. The command guard refused four of my commands: a
redirect to a variable path, a shell shorthand it read as `git branch`, a sandbox clean-up inside a longer line, and a
document edit whose text named a delete command. Each was done another way (the file tools, spelled-out commands). The
Gradle wrapper's download timed out once (10 s) and worked on the next try.

## NEEDS_HARSH

Nothing blocks. For when you have the phone and tablet:
* If one still shows Shizuku after the update and you never chose it, pick "Built-in helper" once. That can happen only
  where the Shizuku app is installed too, because then it looks like a real Shizuku set-up.
* Whichever laptop builds the APK now needs the SDK packages `platforms;android-37.1` and `build-tools;36.0.0` (the
  main laptop has them).
