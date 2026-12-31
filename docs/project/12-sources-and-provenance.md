# 12. Sources, history and provenance

Where every claim in this folder came from, how the project got here, and what each older
document is now worth. Rule: **`docs/project/` wins** over any older doc. When an older doc
disagrees, fix the older doc or mark it superseded.

## 1. Project timeline

| Date | What happened |
|---|---|
| about 2026-10 | Original design chats with DeepSeek (two exports, below; exact dates are not in the exports I used). Hub election, ordering, naming service, panel, routing, announcements designed on paper |
| 2026-10-28 | Security review item H15, later logged as B4 (bearer token in cleartext) |
| early 2026-12 | Orchestrated research and laptop build: research docs, protocol, engine, relay, daemon, 460 tests |
| 2026-12-04 | Audit and plan; P0 (websockets 15 and ports), P0b (flakes, B8 deadlock), P0c (restart loop, SIGTERM); Android spike |
| 2026-12-05 | Images and B14; phone-verify, B17, B19; B20/B21 logged; Harsh's re-copy rulings; this handbook |
| 2026-12-05 (night) | Overnight run: B10, B20, B25 and B26, B27, B29, B30, B32 fixed; Win11Clip `ignore-next`; real-phone failover; merge candidate (`docs/experiments/2026-12-05-overnight-run.md`) |

Branch chain (none merged into `main`): `main` then `fix/p0-websockets-and-ports` then P0b then P0c then the android spike then `feat/images-and-b14` then `feat/phone-verify-b17` then `feat/recopy-dedupe` then `feat/overnight-fixes` (2026-12-05). Branch while first writing: `feat/phone-verify-b17`.

## 2. Primary sources

### The two DeepSeek design chats (uploaded 2026-12-05)

| File | What it is | What survived into the handbook |
|---|---|---|
| `66991785-DeepSeek_Continuing-clipsync-chat_20261205-1614.json` | The long design chat: layers, hub election, ordering key, naming service, panel, routing preferences, proximity, announcements, test-first method | Ordering key and `will_hub`, "the sort is the merge", fallback to forced hub, naming service as "ship it, don't host it", routing AND rule, announcement tiers, the lesson that tests decide |
| `33514378-DeepSeek_Cheaper-DSH-loop_20261205-1613.json` | Second design chat (DSH loop thread) that also covers the clipsync plan; read for the clipsync parts (extracted into `B_clip.txt` during the review) | Same decisions as the first chat where they overlap; prompt-writing conventions (headers, effort levels) |

Where the chat spec and the repo disagree, **the repo's `coordination-v2.md` wins**: the chat
spec had two sources of truth for roster/ordering and was reworked. The handbook records what
survived and the reasoning (see `04`).
The chats are not stored in the repo. Keep the original exports; they are the only record of
the reasoning behind some rejected options.

### Repo documents (read in full unless noted)

| Doc | Role now |
|---|---|
| `docs/design/coordination-v2.md` | Authoritative design for election, ordering, roster. Summarised in `04` |
| `docs/design/target-architecture-and-roadmap.md` | Target picture and roadmap P0 to P8. Summarised in `02`, `10` |
| `docs/design/meshcore-state.md` | State channel, HLC, wire frame, tests S1 to S14 |
| `docs/design/meshcore-groups.md` | Multiple groups on one hub |
| `docs/design/meshcore-lan.md` | Addresses, discovery, hotspot procedure |
| `docs/design/meshcore-phase2a.md` | Earlier phase (part read) |
| `docs/design/android-app.md`, `android-wire-format.md` | Android app and wire details |
| `docs/design/interfaces.md` | Frozen module contracts (skimmed by headings) |
| `docs/android-side.md` | Phone steps (older, untested at the time) |
| `docs/research/*` | Why sync breaks, the 10-option comparison, the agy probe (skimmed; provenance only) |
| `docs/orchestrator/*` | Plan, decisions, needs-human, final report of the first autonomous build (skimmed) |
| `docs/experiments/*.md` | One record per run. These are the evidence |
| `docs/experiments/STATUS.md` | Running bug and status ledger. Mirrors `08` and `09` |
| `docs/xclip-manual-checklist.md` | Manual laptop verification |
| `README.md`, `deploy/README.md`, `examples/*` | Run and deploy instructions. Mirrored in `11` |

Code read for this handbook: `meshcore/` (about 4.3k lines), `clipsync/`, `android/` (structure
and key classes), `scripts/`, `deploy/`, `tests/` (names and counts).

### Other sources

* Harsh's rulings in chat (re-copy rules, files as a separate action, offline-rejoin thinking, "Quick Share"). Recorded in `01`, `03`, `06`, `10`.
* `~/Documents/project-tracker.md` on the main laptop: cross-project to-do list.
* The Win11Clip repo and its own tracker (separate project).

## 3. Status of the older documents

| Doc | Status |
|---|---|
| `README.md` (repo root) | Still accurate for running the laptop path; its status paragraph is old (460 tests, "never run on a device", "no TV box"). Needs a pointer to `docs/project/README.md` |
| `docs/android-side.md` | Superseded by `05-android.md` for design; keep for exact steps |
| `docs/design/*` | Valid design records. If they conflict with `docs/project/`, `docs/project/` has the newer decision |
| `docs/orchestrator/*` | History. Do not edit |
| `docs/research/*` | History and justification. Do not edit |
| `docs/experiments/*` | Immutable run records. Add new files; correct only with a dated addendum |

## 4. How facts are marked in this folder

* **VERIFIED**: seen working on a real device or process, with a record in `docs/experiments/`.
* **TESTED**: passes automated tests only.
* **BUILT**: code exists, not exercised end to end.
* **NOT RUN / DESIGNED ONLY / IDEA / DECIDED / OPEN**: as in the README legend.

If you cannot point to a record for a VERIFIED claim, downgrade it.

## 4b. 2026-12-06 status-routing run

* Source: the pasted prompt "CC-clipsync-status-routing" (Harsh), run by Sonnet 5.5. Record `docs/experiments/2026-12-06-status-routing.md`; design `docs/design/status-protocol.md`.
* The colour palette names crimson and brown, the guessing of a device's kind, and the shape of the hub view are CC's choices, not Harsh's rulings.
* B36 comes from the installer's first real run and a probe on the box (systemd 257), not from documentation.

## 4c. 2026-12-06 embedded-helper run

* Source: the pasted prompt "CC-clipsync-embedded-helper" (Harsh), run by Opus 5.5. Record `docs/experiments/2026-12-06-embedded-helper.md`; design `docs/design/embedded-helper.md`; attributions in `NOTICE`.
* Protocol facts come from AOSP source read on 2026-12-06: `packages/modules/adb` (pairing, STLS, keys), `frameworks/base` `AdbService`, `AdbDebuggingManager`, `ClipboardService`; SPAKE2 from BoringSSL `crypto/curve25519/spake25519.cc` (Apache-2.0). Our pairing is proven against the laptop's real `adb pair` (platform-tools 34.0.4), not only against our own server.
* Licences read from the GitHub repos on 2026-12-06: Shizuku Apache-2.0, Shizuku-API MIT, dadb Apache-2.0, libadb-android NOASSERTION with an LGPL-3.0 dependency (`spake2-java`), Kadb Apache-2.0, Conscrypt Apache-2.0.
* Phone facts (A55, One UI 8.0.5): the option name "Disable adb authorisation timeout" comes from the en-GB strings in the phone's `SecSettings.apk`; the setting value from `settings get`. The "Never sleeping apps" path is from One UI documentation, **not** seen on this phone.
* The Android 11 to 15 table is from source and documentation, not from devices.

## 4d. 2026-12-06 launch-fix run

* Source: the pasted prompt "CC-clipsync-helper-launch-fix" (Harsh, from chat Claude's live finding), run by Sonnet 5.5. Record `docs/experiments/2026-12-06-helper-launch-fix.md`.
* B45 evidence (hang-up after 0.05 s / 0.12 s leaves no helper; logcat "WIFI TLS disconnect" 0.27 s after "adbd service requested") is chat Claude's, reported in the prompt. This run did not re-run the USB repro; it verified the fix with the app itself on the phone.

## 4e. 2026-12-24 easy-setup run (pairing and device setup)

* Source: the pasted prompt "CC-clipsync-easy-setup" (Harsh), run by Opus 5.6. Record `docs/experiments/2026-12-24-easy-setup.md`; design `docs/design/easy-setup.md`.
* The pages below were found with a web search on 2026-12-24 and used through the search excerpts, **not read in full**. The LocalSend, Syncthing and OWASP numbers were not checked against the live page.

| Topic | Source | Used for |
| --- | --- | --- |
| KDE Connect | [verification key mix-up, bug 501352](https://bugs.kde.org/show_bug.cgi?id=501352), [2016 thread "Security and TOFU"](https://mail.kde.org/pipermail/kdeconnect/2016-November/001723.html) | a key pair per device, a check value the user compares |
| Syncthing | [configuration reference](https://docs.syncthing.net/users/config.html) (`introducer`, `skipIntroductionRemovals`) | the device list, removals included, travels to every device |
| Tailscale | [auth keys](https://tailscale.com/kb/1085/auth-keys/), [device approval](https://tailscale.com/docs/features/access-control/device-management/device-approval) | one command plus one approval |
| Magic Wormhole | [known vulnerabilities](https://magic-wormhole.readthedocs.io/en/latest/attacks.html), [client protocol](https://sources.debian.org/src/magic-wormhole/0.18.0-1/docs/client-protocol.rst) | one-time short codes, few tries, the server is not trusted |
| Signal linked devices | [Google Threat Intelligence, 2025-02-19](https://cloud.google.com/blog/topics/threat-intelligence/russia-targeting-signal-messenger) | a scanned QR code must still ask, with the device's name |
| LocalSend | [protocol](https://github.com/localsend/protocol) | multicast discovery on a LAN |
| SPAKE2 | [RFC 9382](https://www.rfc-editor.org/rfc/rfc9382.html) | key confirmation in both directions; a slow hash for the code |
| PBKDF2 rounds | [OWASP password storage cheat sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) | 600 000 rounds of HMAC-SHA256 |
| Android key agreement | [KeyAgreement](https://developer.android.com/reference/javax/crypto/KeyAgreement): ECDH from API 11, XDH from API 33 | P-256 and not X25519 |
| Harsh's MCP gateway | `~/mcp-gateway-repo` (MIT), read in the repo | code format and limits; the QR encoder (see `NOTICE`) |

## 5. Known gaps in provenance

* Test counts for older branches are quoted from their run records, not re-run for this handbook.
* The offline-rejoin and Quick Share thinking exists only in chat and in the 2026-12-05 tracker entry.
* The status feed and routing rules were checked live only against a probe member on the laptop; the phone was not involved (B40).
* Some Android internals (hidden-API calls, helper handshake) were summarised from the Kotlin tests and docs, not re-read line by line.
* The DeepSeek chats' prompt-writing conventions overlap with Harsh's stored preferences; the chat is not the source of truth for those.
