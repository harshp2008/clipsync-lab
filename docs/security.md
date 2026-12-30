# Security: what clipsync protects, and what it does not

Checked against the code on 2026-12-30. It describes this repository, not what is installed on any device: what
each device runs is in `docs/experiments/STATUS.md`, and the two fixes made while writing it (sections 4 and 11)
were installed nowhere on that date. Nobody outside the project has reviewed or attacked it.

## The short version

* What you copy is encrypted on your device and decrypted on your other devices. The TV box in the middle cannot
  read it.
* **Passwords and other secrets are synced like any other text.** clipsync does not filter them.
* Anyone who has your group's key is fully trusted. Anyone who has only the token cannot read your clips, but
  can see that you use clipsync and disturb it.
* The token travels unencrypted over `ws://`. Use Tailscale, or a network you trust.

## Words used here

| Word | Meaning |
|---|---|
| **group** | your devices that share a clipboard |
| **token** | a password for the group; a device needs it to connect to the hub |
| **key** (`e2e_key`) | the encryption key for the group's clips; the TV box never gets it |
| **hub** | the device that passes clips on: the TV box, or one of your devices when the box is away |
| **clip** | one copied item, text or image |

## How to read the references

`file::name` is a function, class or test in that file. To keep lines short, `app/` stands for
`android/app/src/main/java/app/clipsync/android/` and `apptest/` for
`android/app/src/test/java/app/clipsync/android/`. `tests/test_security_page.py` fails if a reference on this
page stops existing. It cannot tell whether the sentence above it is still true.

The Python tests run with `python3 -m pytest`. The Kotlin and Go tests are separate and were **not** rerun for
this page; the last recorded Kotlin run was on 2026-12-24 (`docs/project/11-operations-testing-and-deploy.md`).

## What is protected

### 1. Clips are encrypted before they leave a device

With Fernet (AES-128-CBC with an HMAC-SHA256 check), using the group key.

* Code: `meshcore/node.py::publish_state`, `meshcore/node.py::publish`, `meshcore/crypto.py::GroupCipher`,
  `app/wire/SyncState.kt::onLocalCopy`, `app/wire/Fernet.kt::Fernet`; in the old `relay_url` mode,
  `clipsync/engine.py::_enqueue`
* Tests: `tests/acceptance/test_meshcore_state.py::test_s8_groups_are_isolated_and_a_tapped_frame_carries_no_plaintext`,
  `tests/acceptance/test_meshcore_groups.py::test_g5_wire_frames_are_ciphertext_only`,
  `tests/test_wire_vectors.py::test_state_frame_vector_decodes_and_decrypts`,
  `apptest/WireVectorsTest.kt::fernetMatchesPythonByteForByte`,
  `apptest/ImageRoundTripTest.kt::theWireCarriesBase64InsideFernetNotRawBytes`,
  `tests/test_engine.py::test_encrypted_engines_sync`

### 2. A box that only relays never has the key

A relay config that contains a key is refused, by clipsync and by the TV box installer. When one of your own
devices stands in as the hub, it has the key anyway, because it is in the group.

* Code: `clipsync/config.py::load_config`, `meshcore/config.py::MeshConfig`, `deploy/box/install.sh`
* Tests: `tests/test_security_claims.py::test_a_hub_config_with_an_e2e_key_is_refused`,
  `tests/test_security_claims.py::test_the_box_installer_refuses_a_hub_on_every_address_or_with_a_key`

### 3. A wrong key or changed data is thrown away, never pasted

* Code: `meshcore/crypto.py::decrypt`, `meshcore/node.py::_handle_client_payload`, `app/wire/Fernet.kt::decrypt`,
  `app/wire/SyncState.kt::receive`
* Tests: `tests/test_crypto.py::test_tamper_detected`, `tests/test_crypto.py::test_wrong_key_detected`,
  `tests/acceptance/test_meshcore_groups.py::test_g5_wrong_key_is_dropped_and_counted`,
  `apptest/WireVectorsTest.kt::tamperedTokenAndWrongKeyAreRejected`,
  `apptest/SyncStateTest.kt::ownEchoWrongKeyAndFutureClockAreDropped`

### 4. Without a key, clipsync will not talk to another machine

The laptop refuses to start. `allow_insecure = true` turns this off, with a warning (see below). The phone app
has no unencrypted mode: it does not connect until it has a key.

* Code: `meshcore/node.py::start`, `clipsync/config.py::check_relay_url_encryption`, `app/ConfigStore.kt::load`
* Tests: `tests/acceptance/test_meshcore_groups.py::test_g5_missing_key_refuses_non_loopback_and_allow_insecure_warns`,
  `tests/test_relay_url_needs_key.py::test_relay_url_off_this_machine_needs_a_key`
* **No test** for the phone half: it needs Android's key store.

### 5. Only a device with the group token can connect

The hub answers anything else with "403 Forbidden" before the connection opens. `scripts/gen_secrets.py` makes a
long random token; clipsync accepts any token you write, so use that script.

* Code: `meshcore/hub.py::authorize`, `meshcore/link.py::ws_serve`, `scripts/gen_secrets.py::generate`
* Tests: `tests/test_relay_server.py::test_handshake_auth_missing_token_refused`,
  `tests/test_relay_server.py::test_handshake_auth_wrong_token_refused`,
  `tests/acceptance/test_deploy_smoke.py::test_d2_gen_secrets_prints_valid_secrets_and_writes_0600`

### 6. Two groups on one hub cannot see each other

For example yours and a family member's. Each has its own token and key.

* Code: `meshcore/hub.py::_handler`
* Tests: `tests/acceptance/test_meshcore_groups.py::test_g1_groups_are_isolated_on_one_hub`,
  `tests/acceptance/test_meshcore_groups.py::test_g5_forced_cross_group_delivery_cannot_decrypt`

### 7. A connection can send clips only under the name it connected with

This stops mix-ups, not an attacker: the name itself is whatever the device says (see below). The old
`relay_url` mode has no such check.

* Code: `meshcore/hub.py::_handler`
* Test: `tests/test_security_claims.py::test_the_hub_drops_a_clip_sent_under_another_device_id`

### 8. An old clip sent again is ignored, while the receiving app keeps running

Each clip carries a counter inside the encrypted part. After a restart the receiver has forgotten it (see below).

* Code: `clipsync/engine.py::_handle_frame`, `app/wire/SyncState.kt::receive`
* Tests: `tests/test_security_claims.py::test_a_replayed_clip_is_ignored_only_until_the_receiver_restarts`,
  `tests/test_engine.py::test_stale_and_out_of_order_seq_never_regress_clipboard`

### 9. A clip dated far in the future cannot lock your clipboard

A device with a badly wrong clock, or a lying one, cannot make its clip "newest" forever.

* Code: `meshcore/coordination.py::MAX_CLOCK_AHEAD_S`
* Tests: `tests/acceptance/test_meshcore_state.py::test_s5_a_clock_skewed_device_cannot_win_past_the_documented_bound`,
  `apptest/SyncStateTest.kt::ownEchoWrongKeyAndFutureClockAreDropped`

### 10. Oversized messages are refused

* Code: `meshcore/hub.py::_handler`, `meshcore/node.py::publish_state`
* Tests: `tests/test_relay_server.py::test_oversize_frame_closes_offender_with_1009`,
  `tests/acceptance/test_meshcore_state.py::test_s9_an_oversized_value_is_refused_loudly_and_the_node_stays_healthy`

### 11. What you copy, the key and the token stay out of the logs

Including at `--log-level DEBUG`, which printed the token until 2026-12-30.

* Code: `meshcore/link.py::_not_debug`, `clipsync/daemon.py`, `app/helper/ClipHelperService.kt::forwardTo`
* Tests: `tests/test_debug_log_secrets.py::test_debug_logging_never_prints_the_token_the_key_or_a_clip`,
  `tests/test_recopy.py::test_no_clipboard_content_or_secrets_in_logs`,
  `tests/test_config.py::test_load_config_never_leaks_secret`,
  `apptest/ClipPickTest.kt::logLinesCarryNoContent`

### 12. The status feed carries no clip content, and each device hears only about its own transfers

The feed is what a future device graph, or Win11Clip, reads: who is online and what was sent where.

* Code: `meshcore/hub.py::_emit_flow`, `meshcore/status.py::encode_status_flow`
* Tests: `tests/test_status_roster.py::test_no_status_message_can_carry_content`,
  `tests/test_status_routing.py::test_each_device_sees_only_its_own_flows_and_never_content`

### 13. Other users on the laptop cannot control your daemon or read what it writes

The control socket (used by `clipsync pause`, `send`, `status`) and the files clipsync writes (rules, known
devices, generated secrets) are readable only by you.

* Code: `clipsync/control.py::ControlServer`, `clipsync/rules.py::Rules`, `meshcore/status.py::_save`,
  `scripts/gen_secrets.py::write_new_file`
* Tests: `tests/test_recopy.py::test_socket_is_private`,
  `tests/test_recopy.py::test_socket_directory_is_created_private`,
  `tests/test_rules.py::test_pause_and_rules_survive_a_restart_in_a_private_file`,
  `tests/test_status_roster.py::test_colours_survive_a_restart_and_the_file_is_private`

### 14. LAN discovery only trusts announcements from your group

Each announcement is signed with the token and expires after 30 seconds. Discovery is off unless you turn it on.

* Code: `meshcore/discovery.py::decode_beacon`
* Tests: `tests/acceptance/test_meshcore_lan.py::test_l4_beacon_authentication_ignores_and_counts_bad_datagrams`,
  `tests/test_wire_vectors.py::test_beacon_vector_authenticates`

### 15. On Android, the token and key are stored encrypted and are not backed up to the cloud

They are wrapped with a key that stays in Android's key store. The key the app uses for its own helper (below)
is stored the same way.

* Code: `app/ConfigStore.kt::wrap`, `app/embedded/HelperStore.kt::adbKey`, `android/app/src/main/AndroidManifest.xml`
* Test: `tests/test_security_claims.py::test_the_app_has_no_cloud_backup`
* **No test** for the encryption at rest: Android's key store exists only on a device.

### 16. Other Android apps cannot use clipsync's doors

Apart from opening the app, the parts other apps could call ask for a permission that ordinary apps cannot get.
The helper also checks who is calling. A received image is handed to another app only when the clipboard service grants it for a paste. The
debug screens answer only `adb`.

* Code: `android/app/src/main/AndroidManifest.xml`, `android/app/src/debug/AndroidManifest.xml`,
  `app/helper/ClipHelperService.kt::onTransact`, `app/embedded/HelperLink.kt::HelperProvider`,
  `app/Clipboard.kt::ImageProvider`
* Tests: `tests/test_security_claims.py::test_every_component_another_app_can_reach_asks_for_a_permission`,
  `tests/test_security_claims.py::test_debug_screens_answer_only_adb`
* **No test** for the caller checks inside the helper: they need a device.

### 17. The built-in helper setup talks only to this phone

It finds Android's Wireless debugging on the network, ignores every address that is not the phone's own, and
pairing needs the six-digit code Android shows you.

* Code: `app/embedded/AdbMdns.kt::isOwnAddress`, `app/adb/Pairing.kt`
* Test: `apptest/adb/PairingTest.kt::aWrongCodeIsReportedAsWrongCode`
* **No test** for the own-address filter. The TLS link to adb does not check the other side's certificate, on
  purpose: the reason is written in `app/adb/AdbTls.kt::AdbTls`.

### 18. The built-in Tailscale reaches only your hub, and forgets the sign-in key

The app opens a port on the phone itself that leads to one tailnet address and nothing else. A sign-in key you
type is deleted once the phone has joined.

* Code: `android/tsbridge/tsbridge.go::Forward`, `android/tsbridge/tsbridge.go::carry`,
  `app/tailnet/TailnetController.kt::TailnetController`
* Tests: `android/tsbridge/tsbridge_test.go::TestTargetThatIsNotAPeerIsRefused`,
  `android/tsbridge/tsbridge_test.go::TestForwardAndCloseRules`,
  `apptest/tailnet/TailnetControllerTest.kt::theAuthKeyIsDeletedOnceJoinedAndNeverLogged`

### 19. The hub on the TV box is locked down

It runs as its own unprivileged user in a systemd sandbox. The installer refuses to listen on every address, and
the one firewall rule it adds lets in Tailscale only.

* Code: `deploy/clipsync-relay.service`, `deploy/box/install.sh::ensure_firewall_rule`
* Tests: `tests/test_security_claims.py::test_the_box_installer_refuses_a_hub_on_every_address_or_with_a_key`,
  `tests/test_b35_install_firewall.py`
* **No test** for the systemd sandbox settings.

## Not on `main` yet

The branch `feat/easy-setup` adds two protections: a device joins with a short code (an ECDH key exchange and a
slow hash) instead of copying secrets by hand, and a removed device is shut out by a new token and key. They are
**not** in this version and were not checked for this page. Add them above, with their code and tests, when the
branch is merged.

## What is NOT protected

### Passwords and secrets are synced

This is deliberate: there is no secret filter, and a password manager's "secret" mark is ignored. A password you
copy goes to every device in the group, encrypted on the way. There it sits on the clipboard like any copied
text: a clipboard history (Win11Clip, the phone keyboard) may keep it, and Android may show it in its paste
preview, because clipsync does not mark it sensitive. `clipsync pause on` or `clipsync ignore-next` on the
laptop stop a copy from being sent.

### The token crosses the network unencrypted (bug B4, open)

The hub speaks `ws://`, without TLS. Someone on the same Wi-Fi who captures the traffic gets the token. With it
they **cannot read your clips**, but they can connect, see your devices' names and who sends what to whom,
collect the encrypted clips, pretend to be a hub or a device, and flood the hub. Over Tailscale the whole
connection is encrypted and this does not apply.

A device also does not check who the hub is: whatever answers at the hub's address is sent the token. On a
network you do not know, that may be someone else's machine.

### The hub sees the outside of every clip

Who sent it, who got it, how big it is, when, the content type if the sending device states it, and each
device's name and kind. Only the content is encrypted.

That outside part is not protected against changes either. A hub, or anyone holding the token, can drop a clip,
delay it, change whom it is for, or send an old one again. A receiver that has restarted since will accept the
old one.

### Everyone with the key is trusted completely

There are no separate keys or signatures per device. A device, or a thief, with the token and key can read every
clip, put anything on your clipboards, and use any device's name, which gets past "do not receive from this
device".

### A lost or removed device keeps what it has

It keeps the clips it already received, and the token and key. In this version there is no "remove this device":
you make a new token and key and set them on every other device by hand. (Removal with a new key is built on
the branch `feat/easy-setup`, not merged.) A key that leaks later also opens any traffic recorded earlier.

### Encryption can be switched off

`allow_insecure = true` lets the laptop send clips in plain text. Without a key, clipsync also runs on one
machine (loopback). The check looks at the addresses written in the config, not at addresses LAN discovery
finds later.

### LAN discovery announces itself

With discovery on, anyone on the network sees your group's name, device ids and ports. From one announcement a
weak token can be guessed offline. A token from `scripts/gen_secrets.py` is far too long for that.

### No limit on a flood

The hub does not limit how many connections or messages a token holder may send.

### On the laptop

The config file with the token and key is plain text, and clipsync does not check its permissions: run
`chmod 600` on it. Any program running as you can read it, read your clipboard, and use the control socket.

### On Android

* **The app installed today is a debug build.** Anyone who can use `adb` on the phone can point it at another
  hub, and with a debugger can read its stored token and key.
* The last two received images are kept unencrypted in the app's private cache.
* With the built-in Tailscale, any app on the phone can connect to the local port that leads to your hub. The hub
  still asks it for the token.
* The built-in helper uses Android's **Wireless debugging** and switches it back on when it needs it (only paired
  devices can connect). clipsync keeps a paired key that gives it a shell on its own phone, so a tampered clipsync
  app would have that shell.

### PixelBoard (a later part, not used today)

The build plan adds a bridge to the PixelBoard keyboard patches. Their release signing key was once exposed
upstream and then rotated (PixelBoard issue #283, December 2026). That matters because the bridge is meant to
trust a keyboard by its signing certificate.

## Reporting a problem

Open bugs, B4 included, are in `docs/project/09-known-issues-and-exceptions.md`.
