# 2026-12-08: built-in Tailscale (tsnet) spike

## Harsh: the live sign-in (about 3 minutes, at the tablet)

The app has never joined your real tailnet. These steps are the missing test. The new build is
installed, the built-in Tailscale is off, and the app is connected to the box through the
Tailscale app as before. Leave the Tailscale app on.

1. Open **clipsync**. Under "Tailscale in this app" it says "Off: clipsync uses the Tailscale
   app." Tap **Set up (no Tailscale app needed)**.
2. Tap **Sign in with Google (easiest)**. A Tailscale page opens in a browser tab. Sign in with
   the account that owns your tailnet and approve the device if the page asks.
3. The app comes back by itself and says **Connected as clipsync-sm-x616b** (a `-1` suffix
   would mean the name was already taken), with a "Turn off key expiry" card.
4. Tap **Open the Machines page**, find that machine, three-dot menu, **Disable key expiry**.
   Go back to clipsync and tap **Done**. (**Remind me later** brings the reminder back after a
   day.)
5. Prove the clips go through the app's own node: turn the Tailscale app **off**, copy a word on
   the laptop, and paste it on the tablet. Your A55 gets that copy too. Turn the Tailscale app
   on again if you want it.
6. If anything fails, tell the next session what the screen said. To undo: Tailscale settings,
   **Sign out and forget this device**, then remove the machine in the Machines page if it is
   still listed.

The auth-key way instead of step 2: admin page, Settings, Keys, Generate auth key; add a tag
(put it in `tagOwners` first), Reusable off, Ephemeral off; in the app tap **Use an auth key**,
paste, **Join**. Do not replace your access policy.

## Run

* Model: Sonnet 5.5, effort high; no switch to Opus (the gomobile build worked first time).
* Branch `feat/embedded-tailscale` off local `main` (`9150d03`). Nothing pushed.
* Step 0: `feat/ordering-and-acks` was not in `main`, so it was merged (`--no-ff`, `9150d03`).
  Revert point: tag `pre-embedded-tailscale-2026-12-08` (= `815f4b7`, `main` before the merge).
* Tablet `R52X708AEHK` (SM-X616B, Android 16), on USB and Wi-Fi, not rebooted. The Tailscale
  app was installed and connected throughout. A55 not used or changed. Box and laptop Tailscale
  not touched.
* Design: [../design/embedded-tailscale.md](../design/embedded-tailscale.md).

**How the node was tested.** Every embedded-node test used a fake tailnet: Tailscale's own test
control server plus a relay and a peer on the laptop's LAN address, in front of a temporary hub
with a fake clipboard and throwaway secrets. So no test clip could reach the A55. Nothing was
registered with Tailscale.

## Research

Verified from source (`tailscale.com` v1.106.4) or the current docs:

* `tsnet.Server` gives userspace networking inside the process, no `VpnService`. Bound into the
  app with gomobile. (`tailscale-android`'s libtailscale is the other route: a full VPN app
  core, not used.)
* Licence: BSD 3-Clause, "Copyright (c) 2020 Tailscale Inc & contributors", with a patent
  grant. Added to `NOTICE`; the licences of all 27 linked components ship in the APK.
* Browser sign-in: a node that needs login reports a one-time URL in `Status().AuthURL`;
  success is state `Running`.
* Auth key: `Server.AuthKey`, used only when the node is not already signed in. A refused key
  leaves `NeedsLogin` with an error message.
* Expiry: an expired key puts the node back in `NeedsLogin`; `Self.KeyExpiry` gives the date.
  Default expiry is 180 days (kb/1028).
* Tagged devices: key expiry is disabled by default when a tag is applied **and the device
  authenticates with it for the first time** (kb/1028, kb/1068). Re-tagging in the admin page
  does not change expiry until the device authenticates again.
* Disable expiry: Machines page, the machine's menu, Disable Key Expiry.
* Access rules (grants) only add access; while a `*` to `*` rule remains, a narrow rule does
  not restrict the device (kb/1538).

**Not verified:** anything against Tailscale's real control server (the page's wording, the
`-1` suffix, tagged expiry in practice); whether `autogroup:member` leaves out tagged devices.

## Measurements (tablet)

### Size and memory

| | Without | With | Difference |
|---|---|---|---|
| Debug APK (clean build) | 27,071,727 B | 46,467,694 B | +19,395,967 B |
| Same APK, zlib-compressed | 9,208,372 B | 16,189,068 B | +6,980,696 B |
| App PSS, home screen after 120 s | 77,640 KB | 109,851 KB (115,576 KB 30 s later) | +32 to 38 MB |
| App RSS, same moment | 190,932 KB | 225,544 KB | +34,612 KB |

`libgojni.so` is 19,001,392 B, arm64 only.

### Cold start (force-stop, open, until "hub connected")

| Setup | Runs | Result |
|---|---|---|
| Built-in off, real box through the Tailscale app | 5 | 0.78 to 0.98 s, median 0.82 s |
| Built-in on, before the fix | 36 | 31 at 1.04 to 1.24 s, **5 at 11.0 to 11.2 s** |
| Built-in on, after the fix | 30 | 0.98 to 1.21 s, median 1.08 s, none slow |

The two setups use different hubs (the box through the Tailscale app; a temporary hub on the
LAN), so compare them only roughly.

Cause of the 11 s starts: the node started with no default interface, sent its register request,
and was then told `wlan0`. It took that for a network change, closed the request and retried
10 s later. Fixed by naming the interface before the node starts.

One further "not connected within 60 s" result was the script's fault: the shell helper restarted
the app between the force-stop and the timer. The script now checks for that.

### Wi-Fi off and on (built-in on, one clip copied on the laptop while off)

| Off for | Tablet had an address again | Clip arrived | Connection |
|---|---|---|---|
| 15 s (3 runs) | 3.53 s after "on" | 13.36, 13.37, 13.38 s | the old one survived |
| 90 s (1 run) | 3.47 s | 4.68 s | new |

After a short drop the clip waits for the TCP retransmission timer (B53). Moving between two
Wi-Fi networks and mobile data: **untested**. The same test through the Tailscale app: not run.

### Battery, about one hour idle

**Not an idle, screen-off figure.** The screen stayed on for both hours: the tablet is set to stay
on while plugged in, and other apps on it relit and held the screen. Those settings were left
alone. USB stayed attached with `dumpsys battery unplug`, so there is no measured battery drop
(0 mAh discharge); the figures are Android's per-app estimates. The sync service was in the
foreground for the whole of both hours.

| One hour, clipsync's own use | Built-in off (real box) | Built-in on (fake tailnet) |
|---|---|---|
| CPU time | 1.6 s | **22.4 s** |
| Estimated power | 0.186 mAh | **0.570 mAh** |
| Wi-Fi received / sent | 3.76 MB / 214 KB (3 clips arrived) | 1.74 MB / 1.17 MB (no clips) |
| Tailscale app, estimated | 2.15 mAh | 0.181 mAh |

The extra 0.38 mAh an hour is small against the 10,090 mAh battery, but the node does about 14
times the CPU work and sends steadily while idle. The two hours had different hubs and traffic,
so read the Tailscale app row only as "it was running". With the built-in node and the Tailscale
app both on, both cost power.

### Clips through the embedded node only

| Direction | Item | Result |
|---|---|---|
| laptop to tablet | text, 23 B | pass, confirmed by the tablet |
| laptop to tablet | PNG, 18,564 B | pass, confirmed by the tablet |
| tablet to laptop | text, 23 B | pass |
| tablet to laptop | PNG, 873 B | pass |

### With the Tailscale app at the same time

The Tailscale app stayed connected (`tun1`) while the built-in node ran: no conflict seen. The
two were on **different** tailnets (real and fake), so two machines of one device on one tailnet
is untested. The built-in node is named `clipsync-<model>`, which the Tailscale app does not use,
so no name clash is expected.

### Fallback through the Tailscale app (real box)

| Check | Result |
|---|---|
| Built-in off | connects directly (the 5 cold starts above) |
| Built-in on but not signed in | connects directly, 0.2 s after the node says it needs sign-in (10 s before fix 5) |
| Built-in connected but the hub is not its peer | the forwarder refuses (Go test); the client takes the next address (Kotlin test). Not run on the tablet |
| Key expired, falling back to the real box | not run on the tablet |

### Sign-in screens (tablet, fake tailnet)

| Check | Result |
|---|---|
| Browser sign-in, app returns by itself | pass (after fix 2 below) |
| Expiry card: Done, Remind me later | pass (after fix 3 below) |
| Key expired: "Sign in again" on the main screen, one notification after 15 s | pass |
| Sign-in page closed: "Sign-in was not finished." | pass |
| Text that is not a key; a refused key ("invalid authkey") | pass |
| Good key: "Key expiry is off"; key deleted from storage | pass |
| No network | pass, at once (after fix 4 below) |
| Sign out removes the node's state | pass |
| No browser installed | **untested** |

The app's own log never held the key (the only log lines with it were `adbd` recording the
typing commands of this test).

Found on the tablet and fixed before commit:

1. The 11 s cold starts, above.
2. With a very fast sign-in the app stayed behind the browser tab.
3. "Done" saved but the card stayed on screen.
4. Offline, the message took 30 s: the Tailscale app's VPN counts as a network.
5. Signed out, the service still waited 10 s for the node before using the Tailscale app.

## Tests

| Suite | Result |
|---|---|
| After the merge: 3.12 | 659 passed |
| After the merge: 3.13 | 4 runs: 2 with 653 passed, 6 skipped; 2 with 652 passed, 6 skipped, **1 failed** (B52) |
| After the merge: Android | 148 tests: 146 passed, 2 skipped |
| Final: 3.12 | 3 runs: 2 with 659 passed; 1 with 658 passed, 1 failed (B52) |
| Final: 3.13 | 4 runs: 3 with 653 passed, 6 skipped; 1 with 652 passed, 6 skipped, 1 failed (B52) |
| Final: Android (clean build) | **168 tests: 166 passed, 2 skipped, 0 failed** |
| Interop check against the Python hub | 4 of 4 items, last one confirmed |
| Go bridge (production build tags) | 5 tests passed; `TestHarness` skipped (manual) |

No Python source changed in this run.

## Downloads made

Android NDK r28c (Google, via `sdkmanager`, 2.2 GB unpacked), Go modules and gomobile from
`proxy.golang.org`, all into a `/tmp/w11c-sandbox.*` folder removed afterwards; `androidx.browser`
1.8.0 from Google's Maven. Go 1.27.4 was already on the laptop.

## Go / no-go

**Go** for keeping it as an opt-in second path and doing the live sign-in. **No-go** for making
it the default or dropping the Tailscale app fallback until the live sign-in and a few days of
real use have passed.

Main risks:

1. **Never run against real Tailscale.** Sign-in, NAT traversal, relays, and two machines of one
   device on one tailnet are untested; so are mobile data and a change of Wi-Fi network.
2. **Screen-off idle is untested.** Android may throttle the node in Doze; the tablet would not
   let its screen stay off.
3. **We become the updater.** A Tailscale security fix reaches this device only through a new
   clipsync build; the Tailscale app updates itself.
4. **Cost:** +19 MB APK, +32 to 38 MB memory, and every build needs Go and the NDK (the library
   is not committed).
5. **Access:** browser sign-in gives the device your account's whole reach; any app on the device
   can open the loopback port (the hub still needs its token); node keys are stored
   unencrypted in app-private storage.
6. arm64 only; only `ws://` hubs.

## Left on the tablet

The final build, built-in Tailscale off, real box settings restored, sends on. `CLIPSYNC-TEST-`
entries and test PNGs are in its clipboard history. The logcat buffer was enlarged to 4 MB (it
resets at reboot).
