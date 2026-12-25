# UX audit: the Android app on a tablet (25 Dec 2026)

A fresh, critical pass over what a user sees. No product code was changed.

**What was looked at:** the APK installed on the SM-X616B (`0.0.1-spike`, built from `feat/easy-setup` `20d5db6`,
which has "Join a group"; `main` does not have that screen yet). It was copied into a throwaway Android 16 emulator
(2560x1600, density 340) with no network and fresh data, so nothing could reach a real group. Nothing was changed on
the real tablet. No clipboard item was sent anywhere.

The screen is marked secure, so these captures were taken through the emulator's console. They hold test data only.

## Counts

| Broken | Confusing | Ugly | Polish | Total |
|---|---|---|---|---|
| 4 | 5 | 4 | 3 | 16 |

## Top 3 fixes

1. Stop a new install switching itself to Shizuku mode (B1). Behaviour.
2. Check the address, token and key before saving them over good ones (B2). Behaviour.
3. Let a new device use the built-in Tailscale to join (B3). Behaviour.

## Broken

### B1. Saving once switches a new install to the old Shizuku mode and hides the helper setup

On a fresh install the screen says "Built-in helper: setup needed" and has a "Set up the built-in helper" button.
Press "Save only" (even with the fields empty), reopen, and it says "Using the old Shizuku app (start it after each
reboot)." The button is gone.

![Fresh install on the left, after one "Save only" on the right](assets/ux-audit-2026-12-24-devices/helper-mode-flips.png)

`HelperStore.useShizuku` defaults to "true if an `urls` setting exists", meant for installs older than the built-in
helper. A new install gets that setting the first time it saves. Joining saves too (`GroupStore.joined`), and the
join screen then says "set up the helper on the first screen", where there is no longer a button (read from the code;
a join could not be completed without a hub). The same line is on `main`.

Fix: decide once, on the first start of this version, and store the answer. Add a test for "new install, save".

### B2. A mistyped token or key replaces the working one

`save()` in `MainActivity` stores the fields and only then checks them. A bad address or E2E key is already saved
when "Check the address, token and key" appears. The old key is never shown, so it cannot be typed back. Read from
the code.

Fix: check first, save only what passed, and say which field is wrong.

### B3. A new device cannot use the built-in Tailscale to join

Its screen says "First save the hub address, group token and E2E key on the main screen", which are the things that
joining is meant to deliver. It has no button and no way forward. Without the Tailscale app, a new device away from
home cannot join.

![The Tailscale screen on a new install](assets/ux-audit-2026-12-24-devices/tailscale-dead-end.png)

Fix: allow signing in to Tailscale before any group settings exist, with a button back to "Join a group".

### B4. Typed settings are lost when the tablet rotates

Type a hub address on the first screen, rotate, and the field is empty. The views are built in code with no ids, so
Android cannot restore them.

Fix: give the fields ids, or build the screen in Compose with saved state. Keep the token and key out of saved state.

## Confusing

- **C1. The first screen is a developer form.** Join, Tailscale, hub addresses, token, E2E key, two ids, two save
  buttons, stop, helper, five helper buttons and a switch are all on one page. "Mom mode", "tiles", "E2E key" and
  "Shizuku" mean nothing to a new user. Fix: one screen with status and "Join a group"; put the rest under
  "Advanced". Rename "Save only (tiles / mom mode)" to "Save".

  ![The first screen](assets/ux-audit-2026-12-24-devices/main-screen.png)

- **C2. A tablet is called a phone.** The device id starts as "phone", and the helper wizard says "Phone to laptop",
  "About phone" and "This phone". The app already tells the two apart for the device name (`DeviceName`). Fix: use it
  for the words and the id.
- **C3. The app never says whether it is connected.** The first screen says only that background sync is on. The
  connection state is in the notification, as "Hub: disconnected:" and an exception text. Read from the code. Fix:
  "Connected to ..." or "Can't reach the hub since 10:42" at the top of the screen.
- **C4. A code and a countdown appear before anyone has been reached.** Typing `hello-there` as the address showed a
  code and "Waiting for the approval…"; the error came afterwards. A user may already be typing the code on the
  laptop. Fix: "Contacting the hub…" first, and show the code once the hub answers.

  ![A code for an address that does not exist](assets/ux-audit-2026-12-24-devices/join-waiting.png)

- **C5. Joining needs an IP address and a terminal.** The user must know the hub's address and run `clipsync approve`.
  Fix: find hubs on the network and offer them, or scan a QR code shown by the laptop.

## Ugly

- **U1. In the light theme the status bar icons are white on white.** The clock, Wi-Fi and battery vanish on every
  screen.
- **U2. Two different apps.** The first screen uses old framework widgets with grey all-caps buttons; the other
  screens use Material 3, in the system's dynamic colour (blue here). None of it is Material 3 Expressive, and the
  brand green is not used. Fix: one Compose UI with `MaterialExpressiveTheme` and the green of UScreen Pro.
- **U3. "Join a group" has its title twice**, in the app bar and again below it.
- **U4. Buttons and fields run the full width of the tablet.** Fix: a centred column of at most 640 dp.

## Polish

- **P1.** The first screen blocks screenshots even though its secret fields are empty, so a user cannot send a picture
  when asking for help. Block them only while a secret is visible.
- **P2.** The helper wizard has nine steps. The "why we ask" pages could share a screen with their button.
- **P3.** "Paste images as: Original format" is a button that changes its own label when pressed. Use a menu.

## What works well

The join screen's error ("No clipsync answered at that address. Is the laptop on, and on the same network or
tailnet?") and the wizard's one-action failure cards are clear. Dark theme and the largest font size showed no
clipping on the first two screens.

## Not checked

- A completed join, sync, the notifications, the Quick Settings tiles, pairing for the helper, and Diagnostics: they
  need a hub or a real device.
- On the phone (it is on the old laptop): all of the above at phone width.
