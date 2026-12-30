# Experiment records

One file per run: what was asked, what was done, exact test counts, bugs, choices and how to undo them.
The running summary of all runs is [`STATUS.md`](STATUS.md); the stable picture is in
[`../project/`](../project/README.md).

## Naming and required content

* File name: `<YYYY-MM-DD>-<short-name>.md`, the date the run started (for example `2026-12-24-deploy-main.md`).
* Required content (rule 4 of [`../project/13-agent-rules.md`](../project/13-agent-rules.md)): date and start/end
  time IST, model, branch, base and head commits, a **Machine** block (hostname, CPU, cores, RAM, OS, GNOME version,
  kernel, collected with commands), tool versions, exact test counts per environment and run, bugs (B-series),
  incidents, choices with their undo, the revert commit or command, and what is still not verified.
* After writing a record, update `STATUS.md` and the matching `docs/project/` files in the same branch, and add a row
  below.

## Records

"Not recorded" in the Machine column means the record does not name the laptop; it is not guessed here.

| Date | Record | Machine |
|---|---|---|
| 2026-12-04 | [Audit, research and plan](2026-12-04-audit-and-plan.md) | not recorded |
| 2026-12-04 | [P0: websockets API and default ports](2026-12-04-p0-websockets-and-ports.md) | not recorded |
| 2026-12-04 | [P0b: flakes and port preflight](2026-12-04-p0b-flakes-and-preflight.md) | not recorded |
| 2026-12-04 | [P0c: restart loop and SIGTERM race](2026-12-04-p0c-restart-loop-and-sigterm.md) | not recorded |
| 2026-12-04 | [Android spike](2026-12-04-android-spike.md) | not recorded |
| 2026-12-05 | [Images both ways, and B14](2026-12-05-images-and-b14.md) | not recorded |
| 2026-12-05 | [Phone verify and B17](2026-12-05-phone-verify-and-b17.md) | not recorded |
| 2026-12-05 | [Re-copy dedupe](2026-12-05-recopy-dedupe.md) | not recorded |
| 2026-12-05 | [Overnight run: fixes, Win11Clip, real-phone checks, merge candidate](2026-12-05-overnight-run.md) | not recorded |
| 2026-12-06 | [Embedded helper: one app, no Shizuku](2026-12-06-embedded-helper.md) | not recorded |
| 2026-12-06 | [Helper launch fix (B45), wizard resume, B44](2026-12-06-helper-launch-fix.md) | not recorded |
| 2026-12-06 | [Status feed, routing rules, pause, box deploy](2026-12-06-status-routing.md) | not recorded |
| 2026-12-06 | [TV box hub: install preparation](2026-12-06-tvbox-install-prep.md) | not recorded |
| 2026-12-07 | [B48: why the helper dies](2026-12-07-helper-died-b48.md) | not recorded |
| 2026-12-07 | [B48: deaths after the unplug and USB setting change](2026-12-07-b48-usb-test.md) | not recorded |
| 2026-12-07 | [Can the helper survive an adbd restart?](2026-12-07-helper-survives-adbd.md) | not recorded |
| 2026-12-07 | [Persistent laptop daemon unit, and B41](2026-12-07-laptop-unit-b41.md) | not recorded |
| 2026-12-07 | [Merge `feat/embedded-helper` into `main`](2026-12-07-merge-helper-to-main.md) | not recorded |
| 2026-12-07 | [Bare TLS close is transient; phone check of the merged build](2026-12-07-tls-close-and-phone-check.md) | not recorded |
| 2026-12-08 | [Background clipboard reads without the helper](2026-12-08-clipboard-access-research.md) | not recorded |
| 2026-12-08 | [Built-in Tailscale (tsnet) spike](2026-12-08-embedded-tailscale.md) | not recorded |
| 2026-12-08 | [Offline fallback when there is no helper](2026-12-08-helper-offline-fallback.md) | not recorded |
| 2026-12-08 | [Merge `fix/helper-survives-adbd`; the remaining triggers](2026-12-08-merge-helper-survives-and-triggers.md) | not recorded |
| 2026-12-08 | [Read before overwrite, delivery acks, tablet kind](2026-12-08-ordering-and-delivery-acks.md) | not recorded |
| 2026-12-08 | [Test device moves to the tablet](2026-12-08-tablet-setup.md) | not recorded |
| 2026-12-18 | [Images in native format, one clipboard item, echo guard](2026-12-18-images-and-ui.md) | not recorded |
| 2026-12-18 | [Review of `fix/image-sync-and-ui`](2026-12-18-image-sync-review.md) | not recorded |
| 2026-12-18 | [Fix run after the review (B60, B61)](2026-12-18-fix-run.md) | not recorded |
| 2026-12-23 | [Timing and network bugs (B52, B47, B53, B58, B62 to B68)](2026-12-23-timing-bugs.md) | OLD-LAPTOP |
| 2026-12-24 | [Startup clipboard (B68), failback without the wait, tablet build](2026-12-24-startup-failback-tablet.md) | Main laptop |
| 2026-12-24 | [`main` deployed to the box hub and both live laptops](2026-12-24-deploy-main.md) | Main laptop (and OLD-LAPTOP for its daemon) |
| 2026-12-30 | [Codebase cleanup: dead code, layout, comments](2026-12-30-cleanup.md) | Main laptop (`harsh`) |

Records of runs whose branches are still open PRs (not on `main` yet) live on those branches.
