# 2026-12-30: a new Android install switched itself to Shizuku mode after one save (B71)

Done by Claude Code, unattended, from Harsh's work queue (item `clipsync-shizuku-mode`). Approved by Harsh on
2026-12-25 11:35 IST ("Yess to all").

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-30, 15:13 IST to (end below) |
| Model | Claude Sonnet 5.6 (`claude-sonnet-5-6`), effort high; Claude Code 2.1.358 |
| Repo, branch | `clipsync-lab`, `clipsync-shizuku-mode`, worktree `~/Documents/GITHUB PROJECTS/clipsync-lab-wq-shizuku` |
| Base | `origin/main` at `132b448` |
| Laptop | Main laptop `harsh`, HP Laptop 15-fd1xxx, Intel Core Ultra 7 155H (16 cores, 22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic |
| Load | 6.9 at the start, 17.6 at 15:24, 13 to 15 `claude` processes: other runs were busy. Nothing here is a timing measurement |
| Device used | Android 15 (API 35, google_apis x86_64) emulator 37.3.10, Pixel 7 profile, headless, in its own network namespace with fresh data. **His phone and tablet were not touched** |
| Tools | JDK 21.0.13; before the change: Gradle 8.11.1, AGP 8.9.3, Kotlin 2.1.20 |

## Read before starting

The work-queue reports of `ux-audit-devices`, `clipsync-bugs-failure-tests` and `burn-m3-audit`, their records and
branches, `STATUS.md`, handbook `09`, `android/README.md`, the git log of the Android app.

## Done / To do / Bugs (kept during the run)

**Done**
* Worktree and branch. Baseline of the unchanged app: 204 Kotlin tests, 0 failed, 2 skipped.
* Bug reproduced on the emulator, "before" screenshots taken.

**To do**
* Failing tests, then the fix.
* Material 3 Expressive setting in the green look.
* Emulator checks, "after" screenshots, docs, draft PR.

**Bugs**
* B71: cause found (below).

## The cause

`HelperStore.useShizuku` had no stored value on a new install and worked one out on every read:
`legacy.contains("urls")`, meaning "this install was set up before the built-in helper existed". Saving the
settings writes `urls`, so the first save ("Save only", "Save and start background sync", a join, or
`DebugConfigActivity`) turned the answer to Shizuku. `SyncService` then listened for Shizuku instead of starting
the built-in helper, and the set-up button disappeared.

The same happened to someone who set up the helper first and saved afterwards, if the mode had never been written.
