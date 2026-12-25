# 2026-12-25: How far the Android app is from Material 3 Expressive (code audit)

Audit only: no app code changed, nothing built, no phone or tablet used, no screenshots taken. Work-queue item
`burn-m3-audit` (the queued `m3-expressive-audit`), an unattended light run: read, write and git only.

Harsh, 25 Dec 01:24 IST: "All mobile apps must strictly follow Google 's MD3 expressive guidelines", with UScreen
Pro's green accent as the brand colour instead of blue.

## Run

| What | Value |
|---|---|
| Date and time | 2026-12-25, 12:44 to 13:10 IST |
| Laptop | Main laptop `harsh`: Intel Core Ultra 7 155H (16 cores, 22 threads), 22 GiB RAM, Ubuntu 24.04.5 LTS, GNOME Shell 46.0, kernel 7.0.0-56-generic (collected with `hostname`, `lscpu`, `free -h`, `/etc/os-release`, `gnome-shell --version`, `uname -r`) |
| Load | load average 5.27 / 2.85 / 2.28, 20 `claude` processes, a heavy run beside this one; 6.5 GB available |
| Repo, branch | `harshp2008/clipsync-lab`, `docs/burn-m3-audit` from `origin/main` `132b448` |
| Audited | `android/` at `132b448` (package `app.clipsync.android`) |
| Libraries | `android/app/build.gradle.kts:67-70`: Compose BOM **2025.09.00**, `material3` from the BOM (no pin), `activity-compose` 1.10.1 |
| Tests | none run (audit) |

## Sources

The Gateway app's M3 audit read the guidance the same morning (mcp-gateway, branch `docs/gateway-m3-audit`,
`docs/experiments/2026-12-25_0822_m3-audit.md`); this light run reuses that reading:
<https://developer.android.com/jetpack/androidx/releases/compose-material3>,
<https://m3.material.io/styles/color/roles>, <https://m3.material.io/styles/typography/type-scale-tokens>,
<https://m3.material.io/styles/shape/corner-radius-scale>, <https://m3.material.io/components/cards/guidelines>,
<https://m3.material.io/components/loading-indicator/overview>,
<https://m3.material.io/foundations/layout/applying-layout/window-size-classes>.

Key facts: material3 **1.5.0** (18 Nov 2026) is the latest stable and has `MaterialExpressiveTheme`, `ButtonGroup`,
`ToggleButton`, flexible top app bars and the expressive `ListItem` as stable API; `LoadingIndicator` is still
experimental. Error roles are for errors only; M3 has no warning role. Cards: 12 dp corners, at most 8 dp between
cards; "don't force content into cards". The BOM 2025.09.00 resolves material3 to the 1.3/1.4 line (UScreen's build
file says 1.3.x for that BOM; not re-checked against the BOM table here), **without** the expressive API.

## What the app has

Three UI technologies side by side:

1. **Main screen, platform Views** (`MainActivity.kt`, 249 lines): a `LinearLayout` of `TextView`, `EditText`,
   `Button`, `Switch` and `Toast`, with `textSize` literals (18, 18, 18, 16 sp at `MainActivity.kt:63`, `:68`, `:109`,
   `:116`) and the system theme `@android:style/Theme.DeviceDefault.DayNight` (`AndroidManifest.xml:25`). No Material
   library at all on this screen: it looks like whatever the phone maker's DeviceDefault is.
2. **Two Compose wizards**: Tailscale setup (`tailnet/TailnetSetupActivity.kt`, 428 lines) and the phone-to-laptop
   helper (`embedded/ui/HelperSetupActivity.kt`, 372 lines), plus `embedded/ui/DiagnosticsActivity.kt` (55 lines).
   They use `ClipsyncTheme` (`HelperSetupActivity.kt:362-372`): plain `MaterialTheme` with **dynamic colour** on
   Android 12+ and the baseline (purple) scheme below it; default type and shapes.
3. Tiles and the share trampoline (no UI of their own).

The Compose screens are clean M3 baseline: every text uses a type role (no `fontSize` literals), no colour literals,
no shape literals. Components: `Card` 5, `TextButton` 3, `Button` 3, `OutlinedButton` 2, `Surface` 2, `OutlinedCard`,
`OutlinedTextField`, `LinearProgressIndicator`, `CircularProgressIndicator`, `BackHandler` 2.

No screenshots of the app exist in the repo; none were taken.

## Gap list

Size: **S** under an hour, **M** a few hours, **L** a day or more.

| # | Area | Gap | Where | Size | Breaks |
|---|---|---|---|---|---|
| G1 | Colour | No brand colour: dynamic colour on Android 12+ (the wallpaper decides), baseline purple below. Harsh's rule is UScreen Pro's green (`#047857` light / `#34D399` dark). | `embedded/ui/HelperSetupActivity.kt:366-370` | S | the wizards' look on every phone (wanted). Share one scheme with UScreen's `Theme.kt` once that has a full scheme (UScreen record 133, C1). |
| G2 | Theme | `MaterialTheme`, not `MaterialExpressiveTheme`; no expressive motion scheme. | `embedded/ui/HelperSetupActivity.kt:371` | S | needs material3 ≥ 1.5.0 (G3) |
| G3 | Library | material3 from BOM 2025.09.00 (1.3/1.4 line); Expressive needs 1.5.0. | `android/app/build.gradle.kts:67-68` | S | a dependency bump; needs a build and the Kotlin tests |
| G4 | Whole screen | The main screen is platform Views on `Theme.DeviceDefault.DayNight`: no M3 type, colour, shape or components at all. Rewriting it in Compose is the biggest single item. | `MainActivity.kt:40-248`, `AndroidManifest.xml:25`, `:93`, `:100`, `:105` | L | every setting on the main screen; `FLAG_SECURE` and the secret `EditText`s must keep working |
| G5 | Type | Main screen section headers are `textSize = 18f` / `16f` literals; M3: titleMedium/titleLarge. | `MainActivity.kt:63`, `:68`, `:109`, `:116` | S | with G4 |
| G6 | Type | Wizard titles are `headlineSmall` + `FontWeight.SemiBold`: SemiBold (600) is outside M3's weights; Expressive gives `headlineSmallEmphasized` for this. | `tailnet/TailnetSetupActivity.kt:239`, `embedded/ui/HelperSetupActivity.kt:150` | S | none |
| G7 | Colour | **Warnings drawn as failures**: the DONE step lists `manager.warnings()` with `FailureCard`, which is `errorContainer`. M3: error roles for errors only. Same complaint as the Gateway app's bypass banner. | `embedded/ui/HelperSetupActivity.kt:261-262`, `:348-358` | S | a warning card (custom warn colour or `tertiaryContainer`) |
| G8 | Components | Choices are `OutlinedCard`s you tap; Expressive: a list of `ListItem`s, or radio rows, for a one-of choice. | `tailnet/TailnetSetupActivity.kt:311-316` | M | the Tailscale choose screen |
| G9 | Components | Main-screen `Toast`s for results; M3: `Snackbar` (with an action where it can be undone). | `MainActivity.kt:248` | S | with G4 |
| G10 | Components | `CircularProgressIndicator` for short waits; Expressive: `LoadingIndicator` (experimental). | `tailnet/TailnetSetupActivity.kt:407` | S | experimental opt-in |
| G11 | Components | Main screen `android.widget.Switch` rows, not M3 `Switch` in a `ListItem`. | `MainActivity.kt:146` | S | with G4 |
| G12 | Layout | No top app bar on any screen; the wizards put a headline in the scroll column with 20 dp padding (M3 compact margin 16). | `tailnet/TailnetSetupActivity.kt:233-240`, `embedded/ui/HelperSetupActivity.kt:145-151` | M | the wizard headers |
| G13 | Motion | Step changes jump (no `AnimatedContent` with motion-scheme specs); back is `BackHandler`, no predictive back. | `embedded/ui/HelperSetupActivity.kt:140`, `tailnet/TailnetSetupActivity.kt:231` | M | step transitions |
| G14 | Shape | Default shapes only: no Expressive shape scale or shape morphing on buttons. | `embedded/ui/HelperSetupActivity.kt:371` | S | with G2 |

**Count:** 14 gaps: colour 2, theme/library 2, type 2, components 4, layout 1, motion 1, shape 1, whole-screen 1.
S: 10, M: 3, L: 1 (G4).

## Suggested fix order (one queued run)

1. G3, G2, G1, G14: bump material3 to 1.5.0, `MaterialExpressiveTheme` with the green scheme (copy UScreen's tokens
   once they are a full scheme), expressive motion and shapes. Small, and it fixes the two wizards' look at once.
2. G7 (warnings in error red) and G6.
3. G4 with G5, G9, G11: the main screen in Compose. The biggest item; it needs the Kotlin tests and a phone check.
4. G8, G10, G12, G13.

## Questions for Harsh (NEEDS_HARSH, nothing is blocked)

- **Q1 Dynamic colour.** Today the wizards follow the wallpaper. Example: on a blue wallpaper the buttons are blue.
  *Suggested:* turn dynamic colour off and use the green brand scheme everywhere (his rule), as UScreen does.
- **Q2 Rewrite the main screen?** It works and is plain. *Suggested:* yes, in Compose, after the theme step, because no
  M3 rule can be met on platform Views without the Material Components library.

## Choices (with how to undo)

1. Audited `origin/main` in a worktree; the main checkout is on `fix/image-sync-and-ui` and was not touched. Undo: none
   needed.
2. Reused the Gateway audit's same-day reading of the guidance (light run). Undo: re-read in the fix run.

## Revert

Documentation only: revert this commit on `docs/burn-m3-audit`, or close the PR.

## Done / To do / Bugs

- [x] Library, theme, type, colour, shape, components, motion read from code at `132b448`; gap list; order; questions.
- [ ] Not done (light run): screenshots (none exist), a fresh read of the guidance pages.
- Bugs: none functional. G7 (warnings shown as failures) is a look bug worth fixing first.
