# Overnight run: fixes, Win11Clip, real-phone checks, merge candidate

| | |
|---|---|
| Date | 2026-12-05 |
| Time (IST) | about 20:40 to 22:40 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort high |
| clipsync branch | `feat/overnight-fixes`, from `feat/recopy-dedupe` @ `6094ae6` |
| Win11Clip branch | `feat/clipsync-ignore-next`, from `fix/paste-diagnosis` @ `36fc739` |
| Phone | Galaxy A55 (`RZCX809Y0FT`), Android 16, Shizuku running |
| Laptop | GNOME Shell 46, Wayland, Python 3.12.3; second env Python 3.13.17 |

Harsh was away, so nothing could be asked. Nothing was pushed, nothing was merged into
`main`, nothing was installed system-wide, no `sudo`, the TV box was not touched.

## Readings taken where the instructions could go two ways

1. **Setup screen after install:** investigated from the phone's log first. It was not a data
   loss (see Phase 1); the two real problems found next to it were fixed.
2. **"Paste a history item"** (Win11Clip): every path where Win11Clip sets the clipboard in
   order to paste, including the emoji and symbol pickers and GIFs.
3. **"Paste through Win11Clip's own action":** not possible (new build not installed, popup
   needs a person), so a manual test calls the same function with the real clipboard.
4. **Failover on one laptop** (no TV box): the "preferred hub" was a separate relay process on
   the laptop; the phone was given both addresses for that check and set back afterwards.
5. **Bugs found during the phone checks** were fixed, each in its own commit, because the
   goal asks for a tested merge candidate.
6. **Your daemon** was restarted at 22:02, not at the end: input on the laptop showed it was
   in use.
7. **Merge candidate** was made with git plumbing, so the checked-out files (which your running
   daemon and the `clipsync` link use) did not move.

## Baseline (before any change)

| Env | Result | Duration |
|---|---|---|
| 3.12 + websockets 10.4 | 556 passed | 96.18 s |
| 3.13 + websockets 15.0.1, no Pillow | 550 passed, 6 skipped, 1 warning | 115.34 s |

Kotlin: 38 tests, 37 passed, 1 skipped. Both repos were clean. Installed app: 0.0.1-spike,
versionCode 1, signature `c3c9c0d1`, identical to the last build. Shizuku running. Your daemon
ran `phone-test.toml` on 192.168.1.32:48765. Memory: 5.5 GiB available, swap full.

## Phase 1: the setup screen after `adb install -r` — DONE

The phone's log (not cleared at that point) shows: `adb install -r` finished at 20:33:17 and
kept the data; at 20:33:25 the home screen launcher started an uninstall, which completed; a
fresh install followed at 20:33:30. So the setup screen was the correct screen for a newly
installed app. Not a signing key, backup rule or storage problem.

Reproduced `install -r` of the same APK: the settings file was byte for byte unchanged. But two
real problems showed:

* **B26:** after an update the service did not start again, and opening the app did not start
  it either. Fixed (`f24649c`), checked on the phone: after `install -r` the service came back
  about 18 s later; after a force-stop, opening the app resumed sync.
* **B27:** the setup screen looked unconfigured even when saved (token and key boxes are left
  empty on purpose). It now says whether settings are saved and whether sync is on (`1d0345f`).

## Phase 2: Win11Clip tells clipsync about pastes — DONE (not installed)

Record: `Win11Clip/docs/experiments/2026-12-05-clipsync-ignore-next.md`. Commits `d58d33c`,
`510798c`. Tests 125 passed + 1 failed before, 135 passed + 1 failed after (the same
machine-dependent test). Live: two pastes of older items made the phone acknowledge 0 and 2
bytes; a copy 374; a paste with the setting off 374. Needs: install the deb, and link the new
wrapper `scripts/clipsync-cli` as `~/.local/bin/clipsync` (`pip install --user -e .` is
refused by this Ubuntu, so the handbook's old advice was wrong).

## Phase 3: open bugs

| Bug | Result |
|---|---|
| B10 stuck client survives `HubServer.stop()` | **Fixed** `753e033`. The port could already be rebound (B14); on websockets 15 never-reading clients stayed connected. Test failed 2/2 on 3.13 before, passes on both |
| B25 phone drops a value equal to the last synced one | **Fixed** `49ed7c4`, checked on the phone with the helper killed. Left: changes the helper cannot read (Android's auto-clear) are still unseen |
| B20 GIF/WebP comes back as PNG | **Fixed** `1203181`, checked on the phone with a GIF: the laptop still held `image/gif` afterwards. WebP read-back not run separately |
| B23 identical set invisible to polling | **Not changed.** The X selection timestamp would not help: `arboard` 3.7.0 (Win11Clip) serves no `TIMESTAMP` target. Change events (XFixes) would be a new subsystem, with a risk that Mutter re-taking ownership makes a paste sync. Needs a design decision |
| B15 event channel loses a publish before a close is noticed | **Not changed.** Needs acknowledgements in the protocol; the daemon uses the state channel, which resends |
| B13 asyncio `__del__` TypeError noise on 3.13 | **Cause found, not changed** (see Phase 6). Not reproduced at first (one watched full run, 8 repeats of G1); the final gate showed it once, which led to a reproducer |
| B11 A7 load flake, B12 G7 stall | **Not reproduced.** A7 and both G7 tests: 15/15 alone, 3/3 with 20 busy processes (3.12). Learned for B12: `test_g7_clean_shell_has_no_logging_noise` runs the whole suite in a child process with captured output, so a stall "in G7" can be any test |

## Phase 4: real-phone checks

APK rebuilt from the branch and installed with `adb install -r`. "Acked" is bytes the phone
acknowledged on its connection, "received" bytes the laptop got from it.

| Check | Result | Evidence |
|---|---|---|
| a) laptop text to phone | PASS (one unexplained miss, below) | phone: `hub clip received: text/plain, 17 bytes`, about 386 bytes acked |
| b) phone text to laptop | PASS | laptop received 524 bytes; laptop clipboard equal to the value |
| c) copy B then A again | PASS | A arrived both times |
| d) same item twice | PASS | second time 0 to 2 bytes, both directions |
| e) `ignore-next` then set | PASS | daemon `not sent: ignore-next`; 0 to 2 bytes; next copy arrived |
| f) `send` when equal to current | PASS | daemon `send requested: sent`, about 387 bytes acked |
| g) file copy in the file manager | **NOT RUN** | Files cannot be driven without a person. Stand-ins below |
| h) `CLIPSYNC-TEST-PW` both ways | PASS | phone side marked sensitive, as password managers do |
| i) images both ways | PASS | laptop PNG 7788 bytes received and read back by the helper unchanged; GIF stayed a GIF; phone PNG (2527 bytes) and WebP (converted to PNG) reached the laptop clipboard |
| j) hub killed, failover, failback | **FAIL, then PASS after fixes** | see below |

**Unexplained miss (a):** in the repeat on the final build, the first laptop copy after a
daemon restart did not reach the phone and the daemon logged nothing. Eleven later laptop
copies arrived. It was not reproduced (6 further copies reached the X clipboard within 0.5 s);
the laptop was in use around then.

**g stand-ins:** an offer of only `x-special/gnome-copied-files` sent nothing. A local file
list offered with plain text but **without** that marker (made with `wl-copy -t
text/uri-list`) was sent as text: logged as B28.

**j, first runs:**

* Failover itself worked: the phone moved to the laptop's address in 2 s and the laptop took
  over 58 s after the kill (design: about 30 s to notice plus 30 s of debounce).
* **B29:** after the app's settings were saved while sync was running, the helper was not
  connected (2 of 3 tries): phone to laptop silently stopped. Fixed `4cb5581`; 6 of 6 saves
  connected, and a killed helper now comes back by itself.
* **B30:** after the preferred hub returned, the phone stayed on the laptop's hub, which no
  longer served anyone: nothing synced either way. Two causes, two fixes: the demoted hub kept
  its clients (`08fccf3`), and the phone retried the next address after any drop (`be97e0b`).

**j, final run:** hub killed 21:55:10, phone on the laptop in 2 s, laptop hub at 21:56:07,
text both ways; hub restarted 21:56:31, phone back on it after 38 s, text both ways.

**B32, found while reading phone logs:** `scripts/phone_configure.py` put the token and E2E key
on an `adb shell` command line, which the phone's `adbd` writes to the system log. Fixed
(`cd0950f`): the command goes over standard input; no log line holds either value. The phone's
log buffers were cleared. The values were throwaway test values and never appeared in this
run's output, commits or records.

Checks a to i ran on builds before `cd0950f`, which changes no app or daemon code.

## Phase 5: merge review (read only)

**The stack is linear:** every tip is an ancestor of the next, no merge commits.

| Branch | Tip | Commits on the previous |
|---|---|---|
| `main` (= `origin/main`) | `475b700` | |
| `diag/clipsync-audit-2026-12-04` | `a21c096` | 5 |
| `fix/p0-websockets-and-ports` | `c90ecab` | 5 |
| `fix/p0b-flakes-and-preflight` | `21b9b1f` | 7 |
| `fix/p0c-restart-loop-and-sigterm` | `87e8102` | 3 |
| `feat/android-spike` | `f531d7c` | 10 |
| `feat/images-and-b14` | `da51af3` | 7 |
| `feat/phone-verify-b17` | `75d9321` | 7 |
| `feat/recopy-dedupe` | `6094ae6` | 10 |
| `feat/overnight-fixes` | `cd0950f` (code), then the commit with this record | 11 code commits and 1 docs commit |

`main..feat/overnight-fixes` by area:

At `cd0950f` (the docs commit adds only `docs/` and `README.md`). 65 commits.

| Area | Files | Lines added | Lines removed |
|---|---|---|---|
| `android/` | 49 (1 binary) | 3774 | 0 |
| `docs/` | 35 | 4443 | 15 |
| `tests/` without acceptance | 21 | 2662 | 42 |
| `tests/acceptance/` | 9 | 65 | 100 |
| `clipsync/` | 8 | 846 | 64 |
| `scripts/` | 6 | 556 | 7 |
| `meshcore/` | 7 | 486 | 164 |
| root files | 3 | 57 | 14 |
| `deploy/` | 3 | 28 | 2 |
| `examples/` | 3 | 15 | 7 |
| **Total** | **144** | **12932** | **415** |

**Worth knowing before merging**

* `.mcp.json` is committed at the root (since `32035bc`) with the path
  `/home/harsh/.local/bin/gortex`.
* One binary: `android/gradle/wrapper/gradle-wrapper.jar`.
* The phone's serial number is in five files under `docs/`; `/home/harsh` and private LAN or
  tailnet addresses appear in docs and some tests. The repo is on GitHub: decide before a push.
* No added TODO/FIXME or debug prints in product code.
* **Secrets:** all commits of all refs (251 at scan time) were searched for the two real values
  in this laptop's clipsync config: none. Strings shaped like keys or tokens occur only in
  tests, examples, test vectors and the README. The TV box has no config to compare with.
* No `Co-Authored-By`, generator line or session link in any commit since `main`, in either
  repo.
* Dependency rule holds: `meshcore` does not import `clipsync`; only `hub.py` and `link.py`
  import `websockets`; `meshcore/crypto.py` imports `cryptography` lazily
  (`clipsync/crypto.py` imports it at the top, as on `main`).
* **Frozen acceptance tests:** S1 to S14 are all present and no assertion in them changed
  (only the port helper moved to `tests/ports.py`). Across `tests/acceptance`: two assertions
  changed the expected default port 8765 to 48765 (`64ceeb0`, B1) and one wait assertion was
  added to the exploratory failover test; the rest is test timing and port helpers
  (`24959ed`, `3e67db3`, `5f1167f`, `4cb4179`, `ac7c931`, `fc19b5c`, `4777e3e`). Nothing in
  this run touched `tests/acceptance`.

## Phase 6: full gate

On `cd0950f`, one suite at a time.

| Env | Run | Result | pytest time |
|---|---|---|---|
| 3.12.3, websockets 10.4 | 1 | 563 passed | 138.88 s |
| 3.12.3, websockets 10.4 | 2 | 563 passed | 168.60 s |
| 3.12.3, websockets 10.4 | 3 | 563 passed | 149.09 s |
| 3.13.17, websockets 15.0.1, no Pillow | 1 | 557 passed, 6 skipped, 2 warnings (one is B13) | 203.42 s |
| 3.13.17, websockets 15.0.1, no Pillow | 2 | 557 passed, 6 skipped, 1 warning | 181.97 s |
| 3.13.17, websockets 15.0.1, no Pillow | 3 | 557 passed, 6 skipped, 1 warning | 183.65 s |

No red run. The runs were slower than the baseline (96 s and 115 s) with swap full.

| Other | Result |
|---|---|
| Kotlin `testDebugUnitTest --rerun-tasks` | 52 tests, 51 passed, 1 skipped, 0 failed (83 s) |
| Interop on 3.12 | Python received 4 of 4 |
| Interop on 3.13 | Python received 4 of 4 |
| `smoke_two_processes.py` (3.12) | PASS in 2.48 s, `TEXT-RETRY 0`, `FAILOVER-RETRY 0`, failover done at 2.12 s |

### B13, found after all

The one B13 warning came from the S11 failover test, so the state suite
(`tests/acceptance/test_meshcore_state.py`) was repeated on 3.13: **4 of 12 runs showed it on
the baseline `6094ae6` and 4 of 12 on `cd0950f`**, so this run's changes neither caused it nor
changed how often it happens. A probe on garbage-collected transports showed the cause: a
connection arrives just as the hub's server closes, CPython 3.13 fails
`assert self._sockets is not None` in `Server._attach` partway through building the transport,
and the half-built object's `__del__` then calls `_detach`, which raises the `TypeError`. The
socket is closed before that line, so it is noise only. Not changed: the race is inside
asyncio and a workaround would reach into its internals.

## Phase 7: merge candidate

**Dry run** in a throwaway `git clone --local` under `/tmp`: `git merge --no-ff` of
`feat/overnight-fixes` (`cd0950f`) into `main` (`475b700`) had **no conflicts**, and the merged
tree is identical to the feature tip. The gate once on the merged clone (`ada7ff6`):

| Check on the merged tree | Result |
|---|---|
| Python 3.12 | 563 passed in 195.26 s |
| Python 3.13 | 557 passed, 6 skipped, 4 warnings (three tests grouped under one B13 warning, one deprecation) in 215.05 s |
| Kotlin with interop on 3.12 | 52 tests, 0 failed, 0 skipped (the interop script runs the otherwise skipped test); Python received 4 of 4 |
| Interop on 3.13 | Python received 4 of 4 |
| Smoke | PASS in 3.23 s |

**Candidate:** branch `merge-candidate/2026-12-05` = the same `--no-ff` merge of the final
`feat/overnight-fixes` tip into `main` (first parent `main`). It differs from the tested tree
only in `docs/` and `README.md`. `main` was not touched; nothing was pushed.

### Merge risks, most likely first

| # | Risk | How to check |
|---|---|---|
| 1 | Win11Clip: until the new build is installed **and** the wrapper is linked, pasting an older item still syncs. The link points into this checkout, so switching to a branch without `scripts/clipsync-cli` silently turns it off | `clipsync ignore-next; echo $?` prints 0 while the daemon runs; paste an older item and watch the phone |
| 2 | Your daemon: it loads the checked-out code when it starts, and the unit started by this run is gone after logout or reboot | `systemctl --user is-active clipsync-daemon`; `ss -ltn \| grep 48765` |
| 3 | Phone APK: already built from the merged app code. A later build signed with a different key would force an uninstall, which loses the settings | Keep `~/.android/debug.keystore`; `adb install -r` must say `Success` |
| 4 | A config that relies on the old default port 8765 (now 48765, B1). The configs found here all set their ports explicitly | `grep -nE "port\|ws://" ~/.config/clipsync/*.toml` |
| 5 | systemd units: no installed clipsync unit was found on this laptop; `deploy/` changes apply only at a future install | `systemctl list-unit-files \| grep -i clipsync` |
| 6 | TV box: nothing is installed there, so the merge changes nothing on it. Python 3.13 with websockets 15 is covered by env B, not by the box itself | At install time, run the deploy dry run first |

## Bugs

| ID | Summary | State |
|---|---|---|
| B10, B20, B25 | (above) | fixed this run |
| B26, B27 | service not resumed after update; setup screen looked unsaved | found and fixed |
| B28 | a local file list with plain text but no GNOME marker is sent as text (seen with a stand-in; other file managers not tried) | **open**, new |
| B29 | helper not connected after saving settings while running | found and fixed |
| B30 | phone stranded after a failback | found and fixed |
| B31 | `Transport disconnected after poll` warning repeats about 4 to 5 times a second while a member has no hub (263 lines in one failover); code unchanged since 2026-10-27, cause not looked into | **open**, new |
| B32 | token and key written to the phone's log by `phone_configure.py` | found and fixed |
| B4, B6, B11, B12, B13, B15, B21, B23 | see handbook `09` | open, unchanged |

## Incidents, including my own mistakes

* Two pieces of my checking code gave wrong results before I caught them: `wl-paste -t
  text/plain` cannot read an `xclip`-written clipboard (it looked as if phone to laptop
  failed), and a substring match made it look as if the phone had failed back after 32 s when
  only the laptop had.
* I assumed the phone retried the preferred address after a drop. It did not; the first B30
  fix alone left the phone stranded and the second run showed it.
* I measured failover after 55 s, before the design's 60 s had passed.
* Before B32 was noticed, the token and key were written to the phone's log each time I
  configured it.
* `pkill -f` with a pattern that matched its own shell stopped one command half way.
* The command guard refused seven commands: a variable-built executable, `rm -rf` on a
  variable path, two redirects to computed paths, a here-document with backticks, a
  `git show <ref>:<path>` redirected onto the same path, and a doc-editing script whose text
  quoted a delete command (nothing would have been deleted). It also timed out once before it
  could check a command. Each was done the safe way instead (literal paths, or the file editor
  tool).
* **Your clipboard was overwritten many times** with `CLIPSYNC-TEST-*` values and test images,
  and so was the phone's. At about 22:00 the laptop was in use while a probe ran; something
  copied then (about 4 KB) synced to the phone as normal daemon behaviour. I stopped writing
  to the clipboard.
* The phone app was reinstalled, reconfigured, force-stopped and its helper killed several
  times; `adb logcat -c` was used (including once for all buffers).
* I started and stopped daemons and two test hubs; the first full gate was stopped by me
  after about 90 s to add the B32 fix, not because anything failed.

## Not verified

* Check g in the real Files app on this build (it passed earlier the same day, on
  `01c5845`).
* A paste from the installed Win11Clip, its pickers and GIFs, and the new settings screen.
* WebP round trip (only GIF), images from real phone apps, phone reboot, Quick Settings tiles,
  boot receiver after a real reboot.
* Failover between two real machines, the TV box, systemd units.
* The restarted daemon unit does not survive logout or reboot.

## Reverting

Each fix is one commit; `git revert <hash>` on the branch.

| Commit | What it undoes | Note |
|---|---|---|
| `git revert cd0950f` | B32 | puts the secrets back on the command line |
| `git revert be97e0b` and `git revert 08fccf3` | B30 | revert both |
| `git revert 4cb5581` | B29 | |
| `git revert 3f1b286` | debug clip text value | |
| `git revert 1203181` | B20 | |
| `git revert 1203181` then `git revert 49ed7c4` | B25 | `49ed7c4` alone conflicts; B20 builds on it |
| `git revert 341f1d2` | `clipsync-cli` | breaks the Win11Clip link |
| `git revert 753e033` | B10 | |
| `git revert 1d0345f` | B27 | |
| `git revert f24649c` | B26 | |

Each was simulated with `git merge-tree`: no conflicts except as noted. The reverted trees
were not built or tested.

## Merging (not done; for Harsh)

Finish the merge (from the repo folder; `main` need not be checked out):

```bash
git tag pre-merge-2026-12-05 main
```

```bash
git fetch . merge-candidate/2026-12-05:main
```

The second command only fast-forwards; it refuses if `main` has moved.

Undo it (adds one revert commit; merging the branch again later then needs that revert
reverted):

```bash
git switch main
```

```bash
git revert -m 1 --no-edit merge-candidate/2026-12-05
```

Nothing was pushed. Before you push, look at the paths, serial number and `.mcp.json` noted
in Phase 5.
