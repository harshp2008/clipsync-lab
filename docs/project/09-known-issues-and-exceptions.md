# 09. Known issues, limits, exceptions and fixes

Part 1 is the bug ledger (IDs match `docs/experiments/STATUS.md`; keep them in sync).
Part 2 is permanent platform limits. Part 3 is the failure-mode table (what happens, what the
user sees, how to fix). Part 4 is edge cases that were reasoned out. Update this file when a
bug is found or fixed.

## 1. Bug ledger

| ID | Found | Summary | Status | Fix / where |
|---|---|---|---|---|
| B1 | 2026-12-04 | Default port 8765 taken by `mcpproxyd` (laptop and box); Tailscale serve owns 8766/443 on the box | FIXED on `fix/p0-websockets-and-ports` | Defaults TCP 48765 / UDP 48766; preflight names the process holding the port |
| B2 | 2026-12-04 | Code used the pre-14 `websockets` API; Debian trixie ships 15.0.1 so every network test failed | FIXED (P0) | Both 10.4 and 15.0.1 supported |
| B3 | 2026-12-04 | Test L8 used a fixed port | FIXED (P0) | Uses port 0 |
| B4 | 2026-10-28 (H15) | Bearer token crosses `ws://` in cleartext; LAN sniffer can join the hub, see metadata and spam (cannot read or forge clips) | **OPEN** | Planned: challenge-response `HMAC(token, nonce)`; use tailnet/trusted LAN until then |
| B5 | design | Hub register is memory-only | ACCEPTED | Members re-push on attach |
| B6 | 2026-12-04 | Legacy single-relay path and duplicate crypto still present (`relay_server/transport/cli`, `peer.py`, `crypto.py`, `mesh_transport.py`, about 40 legacy tests) | OPEN (P7) | Delete after the Android client is proven |
| B7 | 2026-12-04 | Test port race | FIXED (P0b) | |
| B8 | 2026-12-04 | **Election/link deadlock froze a running node.** Still live on `main` | FIXED on P0b branch | Also: late reconnect after stop, link thread death on cancel, traceback on taken port, half-started node after failed start |
| B9 | 2026-12-04 | SIGTERM during startup | FIXED (P0c) | Daemon and test |
| B10 | 2026-12-04 | A stuck client can keep the hub port bound after `HubServer.stop()` returns. By 2026-12-05 the port was already reusable (B14); never-reading clients stayed connected on websockets 15 | FIXED (`feat/overnight-fixes`) | `stop()` aborts every connection that did not close (`meshcore/hub.py`) |
| B11 | 2026-12-04 | Load flake A7 partition; G3 and exploratory parts fixed | OPEN, likely fixed 2026-12-23 on `fix/timing-bugs-2026-12-23` (`2be5dab`) | A7 fails when a hub needs more than the 50 ms probe timeout to answer; now 1 s. That it caused the original failure is not proven |
| B12 | 2026-12-04 | One 300 s G7 stall, no stack, never seen again | OPEN (unknown; the G7 clean-shell test runs the whole suite in a child with captured output, so the stall can be any test) | |
| B13 | 2026-12-04 | asyncio `_SelectorTransport.__del__` TypeError noise on 3.13 during hub flapping | OPEN (noise only; cause found 2026-12-05, seen in 4 of 12 runs of the state suite) | A connection arrives while the hub's server closes: `Server._attach` asserts, and the half-built transport's `__del__` raises. Inside CPython 3.13 |
| B14 | 2026-12-04 | A gracefully stopping hub could accept a reconnect while closing | FIXED (`feat/images-and-b14`) | Hub stops listening before closing clients; regression test |
| B15 | 2026-12-04 | Old event channel: a publish before the link notices a close is lost | OPEN, low (the state channel the daemon uses resends; a fix needs acknowledgements) | `meshcore/link.py` |
| B16 | 2026-12-05 | Phone APK was signed with a deleted throwaway key so `adb install -r` failed | FIXED | Debug builds pinned to `~/.android/debug.keystore`; one reinstall done |
| B17 | 2026-12-05 | Laptop images over 6,000,000 bytes were refused by the phone side limit | FIXED (`feat/phone-verify-b17`) | `clipsync/imagefit.py` shrinks before send |
| B18 | 2026-12-05 | A6 test's 50 ms probe timed out under load (became 8 times more frequent after B14) | FIXED (test uses 1.0 s) | |
| B19 | 2026-12-05 | Images of about 1 MiB or more written with xclip left the laptop clipboard stuck (readers hang); existed on every earlier branch and `main` | FIXED | Written with `wl-copy` above 1,000,000 bytes (Wayland); on plain X11 the image helper serves it, and without the helper the write is refused (B77) |
| B20 | 2026-12-05 | A received GIF/WebP was re-encoded by the phone on read-back and returned as PNG | FIXED (`feat/overnight-fixes`; GIF checked on the phone) | The bytes are compared with the received clip before any conversion (`SyncState.isSameImage`) |
| B21 | 2026-12-05 | An image referenced only inside a clip's HTML cannot be read if its provider is not exported (Android grants item URIs only). Logged, not sent. Samsung Notes' real shape unknown | OPEN (Android limit) | |
| B22 | 2026-12-05 | A file copy in Nautilus synced the **full file paths** as text (it offers them next to `x-special/gnome-copied-files`); present on every earlier branch | FIXED (`feat/recopy-dedupe`) | File-manager copies are ignored (`clipsync/clipboard.py`) |
| B23 | 2026-12-05 | The laptop polls content, so setting the clipboard to what it already holds is invisible: an armed `ignore-next` is then left for the next real copy (3 s), and re-copying an ignored paste is not sent | OPEN (limit of polling; needs a design decision) | `clipsync send`. The X selection timestamp would not help (`arboard` serves no `TIMESTAMP`); change events would be a new subsystem. Win11Clip skips the call when nothing would change |
| B24 | 2026-12-05 | The `wayland` backend treated an empty clipboard as a backend error (from the code and wl-paste's "Nothing is copied" message; not run against a real wl-paste) | FIXED (`feat/recopy-dedupe`) | Read returns "nothing" |
| B25 | 2026-12-05 | The phone ignored a value equal to the one it last synced, even if its clipboard had since changed without syncing | FIXED (`feat/overnight-fixes`; checked on the phone) | The skip applies only while the helper watches. Changes it cannot read are still unseen |
| B26 | 2026-12-05 | After `adb install -r` the service did not start again, and opening the app did not start it | FIXED (checked on the phone) | `Resume.kt`: `MY_PACKAGE_REPLACED` and app open |
| B27 | 2026-12-05 | The setup screen looked unconfigured although saved (secret boxes are left empty) | FIXED | Status line (`SetupStatus.kt`) |
| B28 | 2026-12-05 | A local file list offered with plain text but without the GNOME file-copy marker is sent as text (seen with `wl-copy -t text/uri-list`; other file managers not tried) | OPEN | `clipsync/clipboard.py` prefers `text/plain`; needs a rule for text that is only `file:` paths |
| B29 | 2026-12-05 | Saving settings while sync ran often left the helper unconnected: phone to laptop silently off | FIXED (checked on the phone) | Bind again until connected (`SyncService`, `Retry.kt`) |
| B30 | 2026-12-05 | After a failback the phone stayed on the demoted hub and synced with nobody | FIXED (checked on the phone) | Demoted hub drops its clients; phone tries the preferred address after a working link drops |
| B31 | 2026-12-05 | `Transport disconnected after poll` repeats 4 to 5 times a second while a member has no hub | FIXED 2026-12-06 (`feat/tvbox-install`; test `tests/test_b31_disconnect_log.py`) | `clipsync/daemon.py`: logged once when it starts, then at most every 30 s with a count; "connected again" once. The loop timing is unchanged on purpose (the 0.2 s pass is how a hubless member keeps queuing copies) |
| B32 | 2026-12-05 | `scripts/phone_configure.py` put the token and E2E key on an `adb shell` command line, which the phone writes to its log | FIXED (checked on the phone) | Command goes over standard input |
| B33 | 2026-12-06 | A hub bound to the tailnet address can start before the address exists: exit 1, and after 10 tries (about 100 s) systemd gives up | FIXED 2026-12-06 (`install.sh` drop-in plus `wait_for_address.py`; the box has run it since Harsh's hand install on 2026-12-06) | `deploy/box/install.sh` |
| B34 | 2026-12-06 | `phone_configure.py` takes the hub URL from the config's `bind` | OPEN, low (reduced 2026-12-06: `--fallback-config` now sends a second address, so the phone has the box first and the laptop second; the app's `urls` already accepts several and cycles; test `tests/test_phone_configure.py`) | Use `deploy/box/member-phone.toml`; the first address is still the first config's `bind` |
| B35 | 2026-12-06 | The box drops inbound traffic by default (nftables), so the hub port 48765 was closed to the tailnet, and the unit waited for `network-online.target`. Both were fixed on the box by hand first; the installer did neither (the prompt that asked for this called it "B34"; that ID was already taken) | Firewall part FIXED and run on the box 2026-12-06 (`feat/tvbox-install`; `tests/test_b35_install_firewall.py`). The `network-online.target` part did not work as first built: see B36 | `deploy/box/install.sh`, `nft_rule.py`: tailnet accept rule in `/etc/nftables.conf` (backup first) and in the running ruleset. Record: `docs/experiments/2026-12-06-status-routing.md` |
| B36 | 2026-12-06 | An empty `After=`/`Wants=` in a systemd drop-in did not remove the shipped unit's `network-online.target` on the box (systemd 257), so B35's second half and the hand-made drop-in did nothing. Found by the installer's own post-check on its first real run; the old test only read the script text | FIXED 2026-12-06 and run on the box (`7409125`, merged `37d972f`; test runs the filter on the real unit file) | `deploy/box/install.sh`: the installed unit is the shipped one minus those two lines |
| B37 | 2026-12-06 | `to` can only name devices the sender has heard of: while a send rule is off, a brand new device gets nothing from that sender until the roster lists it | OPEN, low | `docs/design/status-protocol.md` part 3 |
| B38 | 2026-12-06 | The legacy `RelayTransport` cannot address clips, so send rules do nothing there (receive rules and pause work) | OPEN, low | Only the mesh transport carries `to` |
| B39 | 2026-12-06 | The hub now also sees content type and encrypted size of each clip it routes (it already saw who and when). Not content. 2026-12-08, delivery acks: also which members support acks, and which device confirmed which clip and when (a held, locked or slow device shows as a late or missing one) | BY DESIGN, documented | A group can leave `mime` out; `docs/design/delivery-acks.md` |
| B40 | 2026-12-06 | The phone was not checked with `phone_configure.py --fallback-config` or the status feed (no adb device; the Android app does not send `kind` or `status_sub` yet) | OPEN | Needs the phone plugged in; Android work for the feed |
| B41 | 2026-12-06 | The suite's guard that the real state dir is untouched fails while the live laptop daemon runs on the new code (it rewrites `known_devices.<group>.json` in `~/.local/state/meshcore` every 60 s). The suite itself writes nothing there. Also one unexplained set-up ERROR in `test_resilience_acceptance.py` (sigterm while retrying) in that run, not reproduced | FIXED 2026-12-07 on `fix/laptop-unit-b41` | The guard counts only the test process's own writes (`tests/state_guard.py`); see the 2026-12-07 record |
| B42 | 2026-12-06 | Embedded helper: `pkill -x clipsync-helper` never matched (an `app_process` child keeps `comm` = `main`), so a relaunch would leave two helpers. Found on the phone | FIXED on `feat/embedded-helper` | `HelperLauncher`: `pkill -f '^clipsync-helper'` (anchored so the launching shell survives) |
| B43 | 2026-12-06 | Embedded helper did not hand its binder to the app after the app process died: `isBinderAlive` stays true until a call fails, and a locked phone makes none. Found on the phone | FIXED on `feat/embedded-helper` | `ClipHelperService.setSink` links to the sink's death; `hasLiveSink()` also pings. Verified with `am crash` |
| B44 | 2026-12-06 | After switching back to the Shizuku path, `HelperManager` kept reporting its last embedded state (e.g. Running) in diagnostics and the debug facts | FIXED on `feat/embedded-helper` (2026-12-06, launch-fix run) | `start()` in Shizuku mode resets the state to `NotSetUp`; diagnostics print "not used (old Shizuku app mode)"; the Settings switch resets it |
| B45 | 2026-12-06 | **The launch command was killed by our own hang-up.** The first command ran `pm grant` before the launch; the app closed the adb connection about 0.3 s after "adbd service requested", adbd killed the shell, `app_process` never started: no `clipsync-helper` log line, state Starting -> Died every about 11 s forever. USB repro: hang up after 0.05 s or 0.12 s = no helper; wait for the command to end = helper starts. Found live by chat Claude over Wireless debugging (Harsh got through setup once by retrying) | FIXED on `feat/embedded-helper` (code; shell wait and order verified on the phone) | Launch first, `pm grant` after; `HelperLauncher.launch` keeps the connection open until EOF or 15 s and fails with the redacted output if `launched=1` is missing; `pkill` only for a helper unattached longer than the attach timeout; paired phone stays in `Starting` (never back to pairing). Design 3.4 and 3.7 |
| B46 | 2026-12-06 | Found while fixing B45, on the phone: after `am force-stop` + reopen the app launched a second helper before the surviving one had re-attached (a second `start()` skipped the 3 s first look), leaving two `clipsync-helper` processes | FIXED on `feat/embedded-helper` | `step()` waits out the first-look window when paired and unattached; verified: one helper after force-stop and after kill |
| B47 | 2026-12-07 | `test_g7_clean_shell_has_no_logging_noise` failed in one of six full 3.13 runs on the merged tree; output not captured | OPEN, likely fixed 2026-12-23 | G7 runs the whole suite inside, so any flaky test fails it. 5 captured runs under load: no logging noise, one failure, which was A5 (B52), now fixed. `docs/experiments/2026-12-23-timing-bugs.md` |
| B48 | 2026-12-07 | About 20 `helper died` entries in the phone's diagnostics in under 16 hours; those seen recovered by themselves | CLOSED 2026-12-08: cause known, mitigated, not preventable (merged `2740fa3`) | Cause: an adbd restart kills everything in adbd's cgroup (platform limit, section 2). The app relaunches in about 3 s and reads the clipboard once on reattach (`2026-12-07-helper-died-b48.md`, `2026-12-07-helper-survives-adbd.md`). The 18 older deaths fit but have no logs |
| B49 | 2026-12-07 | Shizuku fallback did not start when the Shizuku server was started after the app and the mode was switched by the debug activity (facts still said Running); worked after app restart and with the on-screen switch | OPEN, low | Restart the app |
| B50 | 2026-12-08 | After Wi-Fi came back the helper was not relaunched: mDNS discovery returned a port nothing listened on and only the first answer was tried (tablet) | FIXED on `feat/helper-offline-fallback` | All announced ports are tried; record `docs/experiments/2026-12-08-helper-offline-fallback.md` |
| B51 | 2026-12-08 | The device list has no `tablet` kind: `HELLO_KINDS` is phone/laptop/relay/other and the app sends no kind, so the hub guesses "phone" | FIXED on `feat/ordering-and-acks` (box hub updated) | Kind `tablet`, sent as phone + `subkind`; `docs/design/status-protocol.md` |
| B52 | 2026-12-08 | `test_a5_handback_after_debounce_and_flap_without_migration` fails sometimes on 3.12 and 3.13 | FIXED on `fix/timing-bugs-2026-12-23` (`2a496c3`, `b1838ac`) | Test timing, product unchanged: events counted too early, and a 50 ms probe timeout |
| B53 | 2026-12-08 | After a short Wi-Fi drop a clip waits about 10 s after the address returns | FIXED on `fix/timing-bugs-2026-12-23`: Python (`67b3b7e`) TESTED; Android (`a3ae59c`) built 2026-12-24 and **VERIFIED on the tablet**: 15 s and 40 s Wi-Fi drops, clip 1.09 s and 1.13 s after the network was back (built-in Tailscale path) | TCP waits about as long again as the outage lasted. A link that is completely silent during a check is dropped (Python); a changed or returned network means a new connection (Android) |
| B54 | 2026-12-18 | Samsung's own cross-device clipboard (phone and tablet on one Samsung account) re-posts each device's clip on the other through `com.samsung.android.honeyboard.provider`; with Always PNG the bytes differ, so phone and tablet sent each other's copy in a loop | FIXED on `fix/image-sync-and-ui` | Read-back alias + 5 s keyboard re-post window; `docs/experiments/2026-12-18-images-and-ui.md` |
| B55 | 2026-12-18 | `DeliveryTracker` resent a big clip while it was still uploading, then reconnected and killed the upload (phone → hub) | FIXED on `fix/image-sync-and-ui` | Retry waits while the send queue shrinks; reconnect after 20 s without progress |
| B56 | 2026-12-18 | When Samsung sync brought an image to the tablet before clipsync, the tablet sent it again | FIXED on `fix/image-sync-and-ui` | An image announced in the last 120 s is not resent |
| B57 | 2026-12-18 | Phone link dropped once (`SocketTimeoutException`) during a 27 MB frame (16 MB image); reconnect and resend worked, notice showed it | OPEN (likely explained) | Hub deflate at ~1.8 MB/s per recipient plus B61's resend. Hub compression off (D9) and B61 fixed on 2026-12-18; not seen since. Close once it stays away in use |
| B58 | 2026-12-18 | Box hub logs a new connection (or a failed handshake) about every 10 s | FIXED on `fix/timing-bugs-2026-12-23` (`039cfdc`); stops once the **laptop** daemon is updated | The laptop's own check of the relay opened a new websocket on every heartbeat; it now pings on the open one |
| B60 | 2026-12-18 | The tablet sent a shrunk keyboard copy of an image the hub had just announced, so every 16 MB photo went out twice | FIXED on `fix/image-sync-and-ui` (`b1cbd11`) | `SyncState.wasAnnouncedImage` in `SyncService.publishLocal` |
| B61 | 2026-12-18 | The sender resent a big clip the hub already held while receivers were still downloading; the hub forwarded the whole frame again (laptop to phones 8 MB: 35 s instead of 13) | FIXED on `fix/image-sync-and-ui` (`c13a85d`) | After `clip_held` with devices waiting, wait 2 s plus 4 s per MB before a resend (`meshcore/delivery.py`, `wire/Delivery.kt`) |
| B62 | 2026-12-23 | After one failed first connect to an elected relay nothing tried again | FIXED on `fix/timing-bugs-2026-12-23` (`090ecf4`) | `meshcore/node.py` |
| B63 | 2026-12-23 | On reconnect a device uploaded clips of other authors, which the hub threw away | FIXED, same branch (`ef6fd8b`) | `meshcore/node.py` |
| B64 | 2026-12-23 | The hub kept a device that vanished without a close "online" and queued clips for it | FIXED, same branch (`7da5b8d`, `55e1dad`) | Kernel keepalive: given up after about 7 minutes (`meshcore/hub.py`) |
| B65 | 2026-12-23 | The laptop resent an image that was still uploading, then cut the connection (the laptop side of B55) | FIXED, same branch (`d58ba0e`, `9af3984`) | The resend wait starts once the clip has left; 5 MB at 200 kB/s 39.6 s, now 25.4 s |
| B66 | 2026-12-23 | One failed clipboard write on the receiving laptop lost the clip | FIXED, same branch (`ef4a391`) | Retried after 1, 2, 4, 8 and 16 s (`clipsync/engine.py`) |
| B67 | 2026-12-23 | Android: a hub handshake that is never answered left the app "connecting" for good | FIXED (`5bee6c0`), built and unit-tested 2026-12-24 (`anUnansweredHandshakeIsGivenUp`); installed on the tablet | 10 s limit (`HubClient.kt`) |
| B68 | 2026-12-23 | A laptop daemon that starts puts its old clipboard over the group's newest clip (18 of 20 starts in a local test) | FIXED on `fix/startup-failback-2026-12-23` (`4e3e1bc`, 2026-12-24; behaviour change approved by Harsh, decision 27 in `10`) | The clipboard at the start is held until the hub has answered; the group's clip wins. A copy made while clipsync was off is not sent (accepted). `tests/test_b68_startup_clipboard.py` |
| B77 | 2026-12-25 | On plain X11 (no `WAYLAND_DISPLAY`) without the image helper (no python-xlib), a received image over 1 MB was written with xclip and the clipboard stuck (B19's hang). Numbers B70 to B78 come from the plan (branch `docs/clipsync-plan`, PR #5) | FIXED on `feat/incoming-signal` (`1d13a57`) | The write is refused with an error naming python-xlib; the engine retries and the incoming feed ends the entry `failed` `write_failed`. `tests/test_b19_xclip_large_write.py` |
| B78 | 2026-12-25 | No early signal for an incoming item on the local feed, so Win11Clip's loading tile never showed for a real image | FIXED on `feat/incoming-signal` (feature) | `incoming` feed; record `2026-12-30-incoming-signal.md` |
| B69 | 2026-12-24 | **Not clipsync (home network):** two devices on the same access-point radio (`C0:D7:AA:D4:F2:73`, 5 GHz ch 161, the mesh node at `192.168.1.2`) cannot reach each other, though each reaches every other host; a LAN hub on the laptop is then unreachable from a phone on that radio | OPEN, environment | Seen after a Wi-Fi drop moved the tablet onto the laptop's radio. The tailnet path works. Check the router's client-isolation setting for that radio |
| B70 | 2026-12-24 | On an X11 desktop with both xclip and wl-clipboard installed, the automatic backend chose wl-clipboard, which cannot work without Wayland | FIXED (`c4cd264`); in `main` and deployed to both laptops 2026-12-31 | `clipsync/clipboard.py`; `test_b70_x11_desktop_with_both_tools_uses_xclip` |
| B81 | 2026-12-31 | Every member kept every clip it had received (images included) in memory until its link closed: `Link` queued each frame for `recv()` and also gave it to the `on_payload` callback, and the `Node` never calls `recv()` | **FIXED and DEPLOYED** 2026-12-31: `main` `e124d11` (PR #11) on the box and both laptops | A frame given to the callback is not queued (`meshcore/link.py`, `tests/test_b81_link_inbox.py`). Old daemons grew about 3 MB per received 2 MB image; new ones did not (deploy record on PR #12) |
| B82 | 2026-12-31 | A standby hub keeps the clients that connect to it while it is not the acting hub, so they get nothing from the group. After a 5 s box hub restart the tablet stayed on the main laptop's standby hub for over 100 s | OPEN | B30's `drop_clients()` runs only on a hub change, and the laptop never promoted. Workaround: restart the main laptop's daemon. Seen again 2026-12-31 15:00 after the easy-setup update of the box (the tablet came back when the Main daemon restarted at 15:01; `2026-12-31-easy-setup-merge.md`) |
| B83 | 2026-12-31 | Old laptop: a 2 MB image copied with `xclip` is sometimes not sent (`read: xclip timed out after 2 s`), and reads keep failing until something else is copied. 5 of 16 test images; main laptop 0 of 16 | OPEN | Likely the killed reader leaves the `xclip` owner stuck. Not tried with a copy from a real app. Seen before the B81 deploy too |
| B84 | 2026-12-31 | `test_election_finishing_during_stop_does_not_reconnect` fails under load (`node.stop` over 5 s): 2 of 180 runs alone, same rate with and without the B81 fix | OPEN, test or timing | `tests/test_p0b_regressions.py`. Did not fail in the six gate runs of 2026-12-31 (easy-setup merge) |
| B85 | 2026-12-31 | A laptop with a manual config (no `kind` line) lists itself in the signed device list as kind "other": `clipsync devices` shows "Laptop (other)" and "Old laptop (other)", while `clipsync status` says "laptop" | OPEN, display only | `meshcore/membership.py` writes `cfg.kind or "other"`; the clipsync layer has its own default. The entry is signed and stays; a fix would fill the kind from the clipsync config before `group_hello`, or let a later `add` update it. Not tried: whether a `kind` line in the member config is passed through |
| B86 | 2026-12-31 | A copy on a laptop is lost when a clip from another device is written to that laptop's clipboard before the daemon's next poll has read the copy (the window is one poll, 0.5 s by default): the write replaces it, and the copy is never sent. Seen as 3 of about 20 starts of the incoming-feed live check (file clipboards, 0.05 s poll), where a member copied just as another member's text reached it | OPEN, limit of polling (like B23) | `clipsync/engine.py` `poll_once` handles received frames before `_read_local`. Proposed fix: read the clipboard once more just before writing a received clip; if it holds an unsent local copy, keep it and send it (it is newer) instead of writing the received one. Needs care with last-writer-wins and the hub's replay; not done in the incoming-status run. The live check waits until every clipboard holds the same clip before each copy |
| (Win11Clip B59) | 2026-12-18 | Win11Clip killed (863 MB peak) while its history held 40 MB and 10 MB test image entries | OPEN | Win11Clip keeps images as base64 in memory and one JSON file |
| (Win11Clip B20) | 2026-12-05 | Original paste failure unreproduced; formatted text pastes plain; images over about 16 MB silently fail | OPEN | Separate repo tracker |

(Note: B20 appears in two trackers with different meanings. Always prefix "clipsync" or "Win11Clip".)

## 2. Permanent platform limits (cannot be fixed in code)

| Limit | Consequence | Mitigation |
|---|---|---|
| Android 10+ blocks background clipboard reads (focus rule) | No stock-app can be 100% automatic after a reboot | Shizuku helper (about 90 to 95%), QS tile as the always-working floor, visible "auto vs manual" status |
| Shizuku needs a restart after every phone reboot | "Phone to laptop paused" until one tap | Notification, rebind by itself, later a watchdog / self-contained helper |
| Clipboard reads return nothing while the phone is locked (AOSP `ClipboardService` checks `isDeviceLocked` for every caller, shell included) | A clip copied on a locked phone (e.g. by an app in the background) is not sent at that moment | Seen on the A55 2026-12-06. If the helper (re)attaches while locked, the app reads once at the next unlock; with a helper that stayed up, still not sent |
| A process started through adb stays in adbd's cgroup, and shell cannot move it; an adbd restart (USB mode change including tethering on and off, `adb tcpip`/`usb`) kills it. Same for the Shizuku server (A55, 2026-12-07). Unplug/replug with USB on charging only, Wi-Fi off/on, Wireless debugging off/on and screen lock do not restart adbd; a Wi-Fi network switch is untested (2026-12-08) | The helper dies at every adbd restart | Relaunch (about 3 s) and one clipboard read; Default USB configuration "Charging phone only" avoids the restart on unlock |
| Wireless debugging (embedded helper, Android 11+): Android switches it off on a new or untrusted Wi-Fi network, on a BSSID change, and at boot without Wi-Fi; a new network needs one "Always allow" tap | The helper keeps running, but restarting it needs Wireless debugging; one tap per new network | The app switches it back on itself (with `WRITE_SECURE_SETTINGS` granted once) and shows `NETWORK_NOT_TRUSTED`; design doc section 4 |
| Background clipboard reads need `READ_CLIPBOARD_IN_BACKGROUND` (`signature\|role`, refused by `pm grant`), the default keyboard, or window focus. Wireless debugging does not start without a Wi-Fi connection, own hotspot included (A55, Android 17, 2026-12-08) | No helper relaunch off Wi-Fi; app-ops do not help | Quick Settings tile (focus read); record `docs/experiments/2026-12-08-clipboard-access-research.md` |
| A force-stopped app gets no boot broadcast | No helper after reboot until clipsync is opened once | The wizard says so |
| Android 13+ clears the primary clip after about 60 minutes | The phone's clipboard is not a history | Do not design around it |
| Android Binder limit about 1 MB for the clip itself | Large clips cannot be carried raw | Image = file plus `content://` URI; bytes out of band |
| GNOME Mutter has no data-control protocol | `wl-paste` flickers and can hang | xclip via XWayland by default |
| xclip 0.13 cannot serve about 1 MiB or more | Large images get stuck | `wl-copy` above 1,000,000 bytes on Wayland; the image helper (python-xlib) on X11, else refused (B77) |
| Public Wi-Fi client isolation | No broadcast/multicast/direct traffic; discovery cannot work | Tailnet addresses, hotspot |
| Two devices on different networks with no internet | Cannot reach each other | No fix |
| Plane/flight with the box in luggage | No hub, no sync | Accepted; laptop can be hub if on the same link |
| iOS blocks background clipboard reads | iPhone only tap-based | Experimental later |
| Android allows one active VPN | Tailscale occupies it | |
| Tailscale key expiry (180 days default), CGNAT on many Malaysian ISPs | Box could need re-auth; DERP latency 200 to 900 ms | `tailscale netcheck`; fine for clipboard |
| Funnel free tier 1 GB/month | Only if Funnel is used | Prefer tailnet-to-tailnet (no cap) |
| LWW is not for concurrent text editing or counters | | By design |
| Built for a handful of devices | | By design |

**No password or secret protection (a limit by decision, not a bug).** clipsync cannot
reliably tell a password from other text, and only some apps mark theirs (Google Password
Manager in Chrome does not on the laptop, per Harsh). So it syncs whatever is copied, end
to end encrypted between your own devices. Passwords also land in each device's clipboard
history, if it keeps one.

## 3. Failure modes (what happens, what you see)

| Failure | What the system does | What the user / app sees |
|---|---|---|
| Publish before anyone attaches | Local register keeps it; pushed on attach | Copy arrives when a member attaches, latest only |
| Publish during hub handover | Local register; push on reconnect | Final value reaches everyone once, no retry (S2) |
| Frame lost in flight / link drops | Link reconnects, register re-pushed | Maybe a delay; never a lost latest value |
| Hub dies mid-forward | New hub elected, members push | Converge via LWW |
| Hub restart (empty memory) | Members push on attach | Converge, no manual step (S6) |
| Device vanishes without a close | The hub gives it up after about 7 minutes (B64) | It counts as online until then |
| Short network drop | Python: the link is dropped at the next check and reconnects (B53). Longer than about a minute: the laptop becomes its own hub; alone there, it checks every 2 s and goes back to the box without the 30 s wait (decision 28, 2026-12-24) | Clip within about 1 s (up to 5 s for a drop of about 8 s); about 1 s after a drop of 75 or 100 s (was 37 to 38 s; `2026-12-24-startup-failback-tablet.md`) |
| Clipboard write fails on receive | Retried for about 31 s, unless something newer comes (B66) | A short delay; one warning if it gives up |
| Member offline for a while | Only its latest local value exists there | Older copies skipped, never resurrected (S3) |
| Receiver missed values | Hub keeps one value per key | Snapshot on attach |
| Device clock more than 300 s ahead | Every frame re-checked and rejected, counted, rate-limited WARNING (once per 60 s per author); no quarantine | That device cannot win; recovers by itself once its clock is right, no restart (S13) |
| Own clock jumped backwards (resume, NTP) | Clock correction drops the self-authored future floor, keeps the accepted floor | Next copy accepted |
| Hub clock more than 300 s **slow** | Rejects honest copies | WARNING `rejected_skew` on the hub; fix NTP |
| Wrong e2e key member | Receiver drops, `dropped_undecryptable` | That member never applies state; hub may cache its ciphertext |
| Value above 8 MiB | `NodeError` at publisher; engine drops and warns | Loud error; node healthy; clipboard not corrupted (S9) |
| Image over 6,000,000 bytes | Shrunk; if Pillow is missing, not sent | Log line says why; "too large" notification still a to-do |
| More than 16 keys in a group | 17th key refused with a warning | `clipboard` unaffected |
| Old client in the group | Never receives state frames | Legacy broadcast unchanged (S10) |
| All devices restart at once | Registers empty | The hub answers with no clip, so each daemon sends what is on its clipboard (B68 rule: only when the group has no clip) |
| Laptop daemon starts while the group has a clip | The group's clip goes onto the laptop; the laptop's old clipboard is not sent (B68, 2026-12-24) | Something copied on the laptop while clipsync was off is not sent; copy it again |
| Exact tie between copies | Higher `author` wins | One copy wins everywhere |
| Hub port (TCP 48765) taken | Hub exits **code 3**; systemd does not restart (units back off 10 s, 10 starts per 600 s) | Phone only sees "connection refused": it tries the next candidate and says "hub unreachable"; fix is on the hub |
| Discovery port (UDP 48766) taken | Hub logs a warning and runs without discovery | Phone must keep static addresses as a fallback |
| Config error | Exit code 2 with a clear message (placeholders `CHANGE-ME` refuse to start) | |
| Shizuku not running | Phone to laptop silently pauses | Notification "start Shizuku"; QS tile still works |
| Helper dies or its bind is lost | Service binds again with growing delays (B29) | Notification for a few seconds |
| Helper reads a copied image URI | Opened under shell identity; fallback route logged | If both fail: content-free log line, nothing dropped silently |
| Copying a password or other secret (any device) | **Synced like any other clip** (known limit, not a bug) | Encrypted end to end |
| `clipsync send` / `ignore-next` with no daemon | Nothing | Exit 2, "daemon not running" |
| Second daemon in the same login session | Runs without a control socket, warns; the first keeps it | WARNING `no control socket` |
| Hub has no internet | Stays hub; sync unaffected; naming-service operations fail | New devices get temp IDs |
| Naming service down | Existing devices sync; new devices temp; no reorder | Panel greys out reordering |

## 4. Edge cases reasoned out (so they are not re-argued)

| Case | Rule |
|---|---|
| Two devices claim the same temp rank | `device_id` breaks the tie; panel warns the loser; no auto renumber |
| Newcomer with a typo'd rank 0 | Cannot outrank the TV box; sorts by the key and loses the tie |
| Device has no perm | Temp; always sorts after any perm |
| Offline device with a perm | Locked on the naming service; reorder returns 409; queue for reconnect |
| Hub flaps (dies, returns, dies) | 30 s debounce; no migration unless it survives 30 s. Exception (2026-12-24): a device that is its own hub with nobody attached leaves it at once, since nobody is disturbed |
| All devices `will_hub=false` | First reachable is forced to be hub, with a notification |
| Phone is hub and draining battery | Set `will_hub=false`; re-sort; handover after the debounce |
| Two simultaneous copies | HLC decides; same-ms tie broken by author |
| Same copy twice | Equal to the current top clip: nothing to sync (rule 2) |
| Paste of an old item by a manager that calls `ignore-next` | Not sent; the group keeps the old current value |
| Copy of the current value after an ignored paste | Equals the group's current value: not sent |
| Paste of the item already on the clipboard | Invisible; the arm stays up to 3 s (B23). Win11Clip does not call then |
| File copy in the file manager | Ignored, nothing logged |
| Echo through a normalising manager | Hash differs; goes round once then stops; keep image bytes verbatim |
| A demoted hub still has clients | It drops them; they look for the hub again (B30) |
| Duplicate frame / out-of-order frame | `msg_id` LRU; older versions ignored |
| 2v2 firewall split, both sides valid | Both elect locally; sort merges when they meet; perm beats temp; no fragment-size rule yet |
| Sender wants to send, receiver refuses | Nothing happens (AND rule; designed) |
| Timestamp skew between devices | HLC plus 300 s bound; not eliminated |
| Hub change | Clients reconnect, about 30 s degraded; event log lost on hub change |
| Daemon started from the wrong folder | `No module named clipsync`; run inside the repo or install with pip |
| Two daemons on the same ports | Stop one; a leftover test daemon blocks the next CC run |
| Tests of log output on this laptop | ROS pytest plugins make loggers non-propagating, so `caplog` sees nothing and "not logged" passes for the wrong reason: attach `caplog.handler` to each logger |

## 5. Process lessons (apply to agents)

* A rollback block pasted right after a successful install undid it; keep rollback commands clearly labelled and separate.
* A prompt run in the wrong project folder edited the wrong repo; pick the folder before pasting.
* Test flakes: first prove timing, then fix test timing only (see `13-agent-rules.md`).
* The command guard times out on very long shell commands and blocks `rm`, `mv`, `git checkout` on purpose.
* Never print Win11Clip's `history.json` (images are stored in it as text): 10.9 MB of output stuck the laptop's terminal server for hours on 2026-12-18. Count entries or show sizes only, and wrap every clipboard read in `timeout 5`.
* The command guard also blocks `tar ... | ssh`; copy a tar file with `scp` (see `deploy/box/README.md`).
