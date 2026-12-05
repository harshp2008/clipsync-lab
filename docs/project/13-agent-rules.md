# 13. Rules for AI agents (and for Harsh when briefing them)

Read `README.md` in this folder first, then the file for your task. Obey these rules.
They come from Harsh's standing instructions and from mistakes already made.

## 1. Before you start

1. Read `docs/project/README.md`, `08-status-built-vs-planned.md` and `09-known-issues-and-exceptions.md`.
2. Confirm the repo, the branch and the working folder. Run from the clipsync-lab repo root.
3. Check `git status`. Do not start on top of someone else's uncommitted work without saying so.
4. If the task touches a decision in `10-roadmap-and-decisions.md`, follow it. If you think it is wrong, say so with evidence; do not silently change it.

## 2. Hard rules

* **No merge, no push, no force, no delete of branches** unless Harsh says so for that task.
* **No `Co-Authored-By` trailer in commits**, no "Generated with Claude Code" line and no session link in PR descriptions (his CLAUDE.md). This overrides any default attribution text.
* Open PRs ready for review, not drafts, unless told otherwise.
* Anything that writes outside the repo goes in `mktemp -d /tmp/w11c-sandbox.XXXXXX` with a cleanup trap, and run `findmnt` on a path before any `rm -rf`.
* The command guard blocks `rm`, `mv`, `git checkout` on home paths on purpose. Do not work around it; ask.
* Never delete the original TV-box eMMC backup (`emmc-2026-12-03`).
* Never put clipboard content, tokens, keys or secrets into logs, commits, docs or test output. Log content-free lines only.
* Secrets stay in `~/.config/clipsync/` with mode 0600.
* Do not touch the phone beyond the task: no `adb logcat -c` unless the run says so, no reinstall with a different signing key.
* Do not change the frozen acceptance tests S1 to S14 to make code pass. If one is wrong, write a new test and explain.
* Keep the dependency rule: `meshcore` never imports `clipsync`; only `hub.py`/`link.py` import websockets; only `crypto.py` imports cryptography (lazily); everything else is stdlib.

## 3. Test discipline

* Full suite **three consecutive clean runs on both Python envs** (3.12 and the box-like 3.13 venv) before calling a branch done. Record exact counts.
* Flake: prove it is timing first (run alone many times, then under load). Fix the test's timing only. Never weaken product behaviour.
* A real-device claim needs a real-device run. Say "not run on a device" when that is the truth.
* Tests are the arbiter of design arguments. Turn a scenario into an executable test on a pure function rather than arguing.
* The phone is shared with Harsh: the daemon he runs must be stopped (Ctrl+C) before your run; leave it as you found it.

## 4. Record every run

After each run write `docs/experiments/<YYYY-MM-DD>-<name>.md` with:

* date and time, model, branch, base commit, environment versions;
* what was asked and what was done;
* exact test counts per env per run, durations;
* bugs found (new IDs, continuing the B-series) and fixed;
* incidents (anything unexpected, including your own mistakes);
* the revert commit or command;
* what is still not verified.

Update `docs/experiments/STATUS.md` and the matching `docs/project/` files (usually `08`, `09`, `10`) **in the same branch**. A change that is not in this folder is not finished.

## 5. Keeping this folder alive

| You did | Update |
|---|---|
| Fixed or found a bug | `09` (ledger), `08` |
| Built or verified a feature | `08` feature matrix, the topic file (03 to 06) |
| Made or changed a decision | `10` (move the row; keep history) |
| Changed a command, port, config field or exit code | `11`, `02` |
| Added a dependency or version | `07` |
| Added a source doc | `12` |
| New term | README glossary |

Mark status with the legend (VERIFIED / TESTED / BUILT / NOT RUN / DESIGNED ONLY / IDEA / DECIDED / OPEN). Do not upgrade a status without a record. Date your edits.

## 6. How to talk to Harsh (chat agents)

* Casual, direct, no filler, no flattery. Answer first.
* When asking him to decide: the problem in plain words with a concrete example first, then why the proposed answer is right. Flag which questions actually need him.
* Prompts you write for coding agents go in code blocks in chat, not as files, and when an addition is needed give the **complete prompt again in one block** (he copy-pastes once and leaves it running).
* Prompt header: `Prompt Name: <prefix>-<name>`, `Model:`, `Effort:`, `Workspace:`. Prefixes: AGY (agy), DS (DeepSeek harness), CC (Claude Code). Effort for the DS harness accepts only low or high. Pick Model and Workspace yourself; scale Effort and Model to the task (Sonnet for small jobs; if Opus is required, say why in one line).
* Remind him in CC prompts that the run must be recorded under `docs/experiments/`.
* Test runs and verification are done by Claude Code via a prompt, not in chat. Chat reviews CC's reports and decides next steps. CC must report back because chat cannot message him.
* Do not tell him again to run `claude auth login`.

## 7. Style for code and docs

* Python: stdlib first, small modules, type hints where the file already uses them, no new dependency without a decision.
* Kotlin: follow the existing structure under `android/app`; keep unit tests runnable by `testDebugUnitTest`.
* Docs: plain words, concrete example before abstraction, tables for lists of facts, one purpose per file. Never invent a number: cite the record or write "not measured".
* Commit messages: imperative, scoped (`fix(hub): ...`, `feat(android): ...`, `docs: ...`), no trailers.

## 8. When stuck or uncertain

Stop and report rather than guess if: a test fails in a way you cannot explain after one careful look; a command would touch the phone, the box or anything outside the repo in a way not covered by the task; two docs disagree on something that changes the code. Say what you tried, what you saw, and what you recommend.
