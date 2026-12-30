# Docs

Start with the handbook, [`project/README.md`](project/README.md): it is the single source of truth and wins over
every other file here. The rest is evidence, design detail and history.

| Folder or file | What it holds | Edit it? |
|---|---|---|
| [`project/`](project/README.md) | The handbook, files 01 to 14: vision, architecture, how it works, status, bugs, decisions, operations, agent rules, backlog | Yes, after every run (rules in `project/13-agent-rules.md`) |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | Code layout: which folder and module does what | When modules move or are added |
| [`experiments/`](experiments/README.md) | One record per run, and `STATUS.md`, the running list | Add a record per run; update `STATUS.md` |
| [`design/`](#design) | Designs, contracts and wire formats | When a design changes (frozen contracts: only additive changes) |
| [`research/`](#research) | Research and the hand-run device test plan | Add findings |
| [`xclip-manual-checklist.md`](xclip-manual-checklist.md) | Manual checks of the xclip backend on the real laptop session | When the backend changes |
| [`archive/`](archive/README.md) | The first phone guide and the orchestrator files of the first build | No: history |

## Design

| File | What |
|---|---|
| [`target-architecture-and-roadmap.md`](design/target-architecture-and-roadmap.md) | Target architecture, gap analysis and roadmap (2026-12-04) |
| [`coordination-v2.md`](design/coordination-v2.md) | meshcore + clipsync modular design (v2.1) |
| [`interfaces.md`](design/interfaces.md) | Module contracts of the first prototype |
| [`meshcore-phase2a.md`](design/meshcore-phase2a.md) | Elected hub over the relay (contract) |
| [`meshcore-groups.md`](design/meshcore-groups.md) | Groups (contract) |
| [`meshcore-lan.md`](design/meshcore-lan.md) | LAN transport and discovery (contract) |
| [`meshcore-state.md`](design/meshcore-state.md) | State channel (LWW + HLC) |
| [`delivery-acks.md`](design/delivery-acks.md) | Delivery acknowledgements, retries, read before overwrite |
| [`status-protocol.md`](design/status-protocol.md) | Status feed, routing rules and pause (protocol v1) |
| [`android-app.md`](design/android-app.md) | Android app design (spike, 2026-12-04) |
| [`android-wire-format.md`](design/android-wire-format.md) | Wire format a non-Python client must match |
| [`embedded-helper.md`](design/embedded-helper.md) | The built-in helper: one APK, no Shizuku app |
| [`embedded-tailscale.md`](design/embedded-tailscale.md) | Built-in Tailscale in the app (spike) |

## Research

| File | What |
|---|---|
| [`clipboard-sync.md`](research/clipboard-sync.md) | Why sync breaks on GNOME Wayland and Android, options compared, the recommendation |
| [`agy-options-landscape.md`](research/agy-options-landscape.md) | Raw survey of options (reviewer corrections at the top) |
| [`agy-probe-android-clipboard.md`](research/agy-probe-android-clipboard.md) | Android background clipboard limits |
| [`android-seamless-clipboard.md`](research/android-seamless-clipboard.md) | Automatic phone-to-laptop copy without a tap |
| [`android-device-tests.md`](research/android-device-tests.md) | Device tests Harsh runs by hand |
