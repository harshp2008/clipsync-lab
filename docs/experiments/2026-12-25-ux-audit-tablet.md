# UX audit of the Android app on the tablet (2026-12-25)

* **Time:** 07:32 IST start (one queue run for three apps); the clipsync part about 07:55 to 08:10 IST.
* **Model:** Claude Sonnet 5.6 (`claude-sonnet-5-6`), Claude Code.
* **Branch:** `docs/ux-audit-2026-12-24-devices` from `origin/main` `132b448`. The APK audited was built from
  `feat/easy-setup` `20d5db6`.
* **Machine:** hostname `harsh`, HP laptop, Intel Core Ultra 7 155H (22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS,
  GNOME Shell 46.0, kernel 7.0.0-56-generic. Emulator: Android 36 x86_64, 2560x1600, density 340.

## Asked and done

A critical UI/UX audit of the clipsync app installed on the tablet. The APK was copied off the tablet and run in an
emulator inside its own network namespace, with fresh data. Screens: first run, main screen, Join a group (with a
made-up address), the helper wizard up to step 4, the Tailscale screen, rotation, dark theme with the largest font.

## Counts

16 findings: 4 broken, 5 confusing, 4 ugly, 3 polish. No test suite was run: no code changed.

## Bugs

New, all open: B71, B72, B73, B74 (see `docs/project/09-known-issues-and-exceptions.md`). None fixed.

## Choices, and how to undo them

* Numbered from B71 because `feat/easy-setup` already uses B70. Undo: renumber in `09` and the audit.
* Captured secure screens through the emulator console. Only the emulator and test data were involved.

## Incidents

None on a real device or on the live clipboard group.

## Revert

`git revert` the commits of this branch, or close the pull request and delete the branch.

## Not verified

A completed join, sync, notifications, tiles, helper pairing, Diagnostics, anything on the phone.
