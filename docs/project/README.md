# clipsync: project handbook (START HERE)

This folder is the single source of truth for the clipsync project: what we are building, why,
what exists today, how it works, what is broken, what is decided and what is next.

**Anyone who works on this project reads this folder first.** That means Harsh, Claude chat,
Claude Code, DeepSeek/dsh, agy, and any other agent. If a file here disagrees with an older
doc elsewhere in the repo, **this folder wins** (the older docs are linked as evidence, see
`12-sources-and-provenance.md`).

Last full rewrite: 2026-12-05 (written from both original DeepSeek design chats, the repo
docs, and the code on branch `feat/phone-verify-b17`, last commit `75d9321`).

---

## 1. One paragraph summary

clipsync keeps the clipboard of Harsh's devices (Samsung phone, Ubuntu laptops, later a
tablet, other computers and a family member's devices) in sync. Copy on one device and it is
there on the others, in both directions, with no button, no share sheet and no
notification. Text and images work today (verified on a real phone with test clips); files
and contacts come later. One device is the **hub** (normally the always-on TV box). If the hub
dies another device takes over by itself. Everything is end-to-end encrypted and the hub only
sees ciphertext. It must also work with no internet (hotspot, plane Wi-Fi).

## 2. Reading order

| # | File | Read it when you want to know |
|---|---|---|
| 01 | [01-vision-and-requirements.md](01-vision-and-requirements.md) | Why this exists, every requirement, every non-goal, Harsh's rules |
| 02 | [02-architecture.md](02-architecture.md) | The parts, how they fit, hub, groups, layers, wire format overview |
| 03 | [03-how-it-works.md](03-how-it-works.md) | Step by step flows: copy, receive, echo, rejoin, failover, images |
| 04 | [04-coordination-hub-and-ranking.md](04-coordination-hub-and-ranking.md) | Hub election, rank, perm/temp, naming service, panel, merges |
| 05 | [05-android.md](05-android.md) | The Android app, Shizuku helper, why Android is hard, tiles, reboot |
| 06 | [06-laptop-and-win11clip.md](06-laptop-and-win11clip.md) | The Linux daemon, clipboard backends, Win11Clip integration, the re-copy rules |
| 07 | [07-technology-stack.md](07-technology-stack.md) | Every technology, version, and why it was chosen |
| 08 | [08-status-built-vs-planned.md](08-status-built-vs-planned.md) | Exactly what is built, verified, designed, or missing |
| 09 | [09-known-issues-and-exceptions.md](09-known-issues-and-exceptions.md) | Every bug, limit, edge case and failure mode, with fixes |
| 10 | [10-roadmap-and-decisions.md](10-roadmap-and-decisions.md) | What is decided, what is open, what to build next, in order |
| 11 | [11-operations-testing-and-deploy.md](11-operations-testing-and-deploy.md) | How to run, configure, deploy, test, and what the gates are |
| 12 | [12-sources-and-provenance.md](12-sources-and-provenance.md) | Where each fact came from, history of the project, old docs map |
| 13 | [13-agent-rules.md](13-agent-rules.md) | Rules every AI agent must follow in this repo |
| 14 | [14-backlog.md](14-backlog.md) | Harsh's later ideas with his reasons; nothing in it is built |

## 3. How to keep this folder alive (mandatory)

1. **Before work:** read this README and the files relevant to your task, plus
   `08-status-built-vs-planned.md` and `10-roadmap-and-decisions.md`.
2. **After every run that changes behaviour, design or status:** update the affected files
   in this folder in the same branch. At minimum update `08` (status), `09` (bugs) and `10`
   (roadmap/decisions). A run that changes code but not these files is not finished.
3. **Keep facts dated.** Anything uncertain is labelled `UNVERIFIED`, `DESIGNED ONLY`,
   `BUILT, NOT RUN ON A DEVICE`, or `VERIFIED <date>`. Do not write "works" without a date and
   a source.
4. **Do not duplicate run records.** The per-run detail lives in `docs/experiments/` (one file
   per run). This folder holds the stable picture and links to those records.
5. **Never silently change a decision.** Decisions are in `10`. To change one, write the new
   decision with the date and the reason, and move the old one to "superseded".
6. Chat summaries can be wrong; the code and the tests are the final evidence. If you find a
   disagreement, fix the doc and note it in `09` if it is a real bug.

## 4. Status legend used everywhere

| Label | Meaning |
|---|---|
| `VERIFIED <date>` | Run for real and observed (device, laptop, or full test run) |
| `TESTED` | Covered by automated tests (loopback / fakes), not necessarily on real hardware |
| `BUILT, NOT RUN` | Code exists and compiles/loads, never run on the real target |
| `DESIGNED ONLY` | Written down and agreed, no code |
| `IDEA` | Discussed, not agreed or not specified |
| `DECIDED` | Harsh made the call (see `10`) |
| `OPEN` | Needs a decision |

## 5. Glossary

| Term | Meaning |
|---|---|
| **Device** | One machine running clipsync (phone, laptop, TV box, tablet) |
| **Group** | A set of devices that share one token and one E2E key (Harsh's group, mom's group). One hub can serve several groups, fully isolated |
| **Hub** | The device that forwards frames for the group right now. Normally the TV box. Elected, can change |
| **Relay** | A hub process that is not a member of any group (role `relay`). It never decrypts and has no key. The TV box runs this |
| **Member** | A normal device. Can be elected hub if it is willing (`will_hub`) |
| **Mesh / meshcore** | The generic networking layer in `meshcore/`: identity, hub election, ordering, encryption of payloads, discovery, state channel. Rule (2026-12-18): a reusable library with no clipboard dependency |
| **clipsync** | The clipboard application in `clipsync/` that runs on top of meshcore |
| **Join / approve** | How a device gets into a group: the new device shows a code, a device of the group types it (2026-12-24) |
| **Code** | 8 characters on the new device's screen, valid 10 minutes, for one device |
| **Device list** | Who is in the group, signed by its devices. Each device keeps a copy; nobody can change it unseen |
| **Revoke** | Take a device out. The others get a new token and key by themselves |
| **State channel** | One last-writer-wins value (the clipboard) kept in sync across devices; a newer value replaces the older one |
| **Event channel** | Designed channel for "deliver once, queue while offline, expire" messages (notifications, later). Not built |
| **HLC** | Hybrid logical clock: timestamp (wall ms + counter) used to order writes without synced clocks |
| **LWW** | Last writer wins |
| **Perm / temp rank** | Perm = number from the naming service (authoritative, designed only). Temp = locally set rank. Order is perm, then temp, then device id |
| **Naming service** | Optional small service that hands out perm numbers. Designed, deliberately not built yet |
| **Panel** | Optional web page served by the hub showing devices, order, routing, events. Designed, not built |
| **Shizuku** | An Android app that lets a normal app run code with shell privileges. clipsync uses it to read the clipboard in the background |
| **Helper** | The small process clipsync runs under Shizuku (shell uid) that reads the clipboard and nothing else |
| **Win11Clip** | Harsh's own clipboard history manager for Ubuntu (separate repo). clipsync will integrate with it |
| **TV box / rk3188-box** | Harsh's always-on old Android TV box running Debian. Intended hub. Also hosts the MCP gateway |
| **dsh / agy / CC** | Harsh's DeepSeek harness / Antigravity (Gemini builder) / Claude Code. Agents that have built parts of this repo |
