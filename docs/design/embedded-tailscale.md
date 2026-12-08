# Built-in Tailscale in the Android app (spike)

Status: spike on `feat/embedded-tailscale`. Measurements and the go/no-go:
[../experiments/2026-12-08-embedded-tailscale.md](../experiments/2026-12-08-embedded-tailscale.md).

## What it does

The app joins the tailnet as its own node with Tailscale's `tsnet` (userspace networking, no
`VpnService`, so it does not take Android's one VPN slot). The node runs in the existing
foreground service. It forwards one `127.0.0.1` port to the hub's tailnet address, and the
Kotlin WebSocket client is given that loopback URL.

```
HubClient --ws://127.0.0.1:N--> tsbridge forwarder --WireGuard--> hub 100.x.y.z:port
        \--- ws://100.x.y.z:port (the configured URL, second in the list) ---> Tailscale app
```

It is off until set up. The configured URLs stay in the list after the loopback one, so the
path through the Tailscale app keeps working as the fallback.

## Pieces

| Where | What |
|---|---|
| `android/tsbridge/` | Go, bound with gomobile: start, status, login, logout, forward, network change |
| `tailnet/TailnetLogic.kt` | pure rules: phases, error texts, URL routing, hostname, key check |
| `tailnet/TailnetController.kt` | node lifecycle, sign-in, expiry notice; no Android types |
| `tailnet/Tailnet.kt` | the gomobile library, prefs, notification, default-network watch |
| `tailnet/TailnetSetupActivity.kt` | the two sign-in cards, Custom Tab, key screen, expiry cue |

## Android needs

- Go cannot list network interfaces as an app uid, so Java hands the list over
  (`netmon.RegisterInterfaceGetter`).
- Go cannot see the default route either. The app names the default non-VPN interface, and it
  must do so **before** the node starts (`Host.DefaultInterface`). Told afterwards, the node
  sees a network change, drops its in-flight register request and retries 10 s later
  (5 of 36 cold starts took about 11 s until this was fixed).
- A later change of network is passed on with `NetworkChanged`.

## Sign-in

- Browser: the node reports a one-time URL (`Status().AuthURL`); the app opens it in a Custom
  Tab and waits for the state to become `Running`.
- Auth key: pasted once, kept in Keystore-backed storage until the node has joined or the key
  is refused, then deleted.
- Expiry: an expired node key puts the node in `NeedsLogin`. The main screen says
  "Sign in again" and one notification is posted.

## Safety rules

- The forwarder serves one fixed address. `tsnet` would dial a non-peer over the phone's own
  network, so a connection whose source is not the node's own tailnet IP is closed.
- Nothing from the Go side is logged: the sign-in URL and the auth key must not reach logcat.
  Log upload to Tailscale is compiled out (`ts_omit_logtail`).
- Node keys sit in `noBackupFilesDir/tailscale`: app-private, kept out of backups, **not**
  encrypted by the Keystore.
- Any app on the device can connect to the loopback port. It gets a TCP path to the hub only;
  the hub still requires its token and the clips are still encrypted.

## Limits

- arm64 only.
- Only `ws://` hub URLs with a tailnet address (or `*.ts.net` name) are forwarded.
- The library adds about 19 MB to the APK and every build needs Go and the NDK.
