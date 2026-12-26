# Claude review handoff — LED sign / board repo

Repo reviewed: DSchmiedel25/board
Branch reviewed: main
Date: 2026-12-22

## Purpose

Please independently review the current LED-sign implementation and sanity-check the points below before making changes. The project already has timers, rain/freeze alerts, stock movers, guest messaging, per-card settings, live previews, Show it now, dim-mode rendering, NASCAR/dirt cards, and a broad ticker test suite.

Do NOT add calendar integration. Dave explicitly does not want/need calendar features.

## Read these first

- ticker.py — scheduler, rotation, interrupts, night/dim behavior, data refresh
- signpage.py — owner control page, timers, messages, previews, settings, quick actions
- signtimer.py — timer lifecycle and completion takeover
- signrain.py — rain/snow-soon and freeze-tonight logic
- signlink.py — Bluetooth/L2CAP protocol, MTU 185, rendering and shape limits
- guest.py — public guest-message endpoint behind Tailscale Funnel
- signstocks.py — stock mover logic
- test_ticker.py — scheduler/control/guest/timer tests
- README.md — deployment and operational model

## What looks solid

1. Timers are integrated: running state beside clock, last-minute takeover, completion flash, owner controls.
2. Rain/freeze alerts use real forecast data and are wired into ticker cards.
3. Dim mode now uses small red text at <=5%, matching the physical panel limitation that fewer lit LEDs matter more than darker RGB.
4. Guest messaging is separated from the owner panel: guest service is on 127.0.0.1:8082, owner panel is separate, guest tokens live outside the web-served data directory, and guest responses have sensible security headers.
5. /sign is now a real remote control: power, current preview, show-now, timers, messages, per-card settings, colors, brightness/night, scroll calibration, guest links/rules.
6. test_ticker.py has meaningful coverage of rotation, interrupts, night mode, messages, previews, guests, colors, timing, dim behavior, show-now, Jellyfin and stocks.

## Please check these carefully

### 1. Low-brightness timer completion flash

In ticker.choose(), completed timer flashes alternate between the normal/inverted timer render. At <=5%, only one alternating state is passed through dim(); the other can remain full-size while physical brightness is forced to 1%.

That may defeat the whole low-pixel night strategy. Please verify on the real panel. A safer night behavior may be to make BOTH completion frames sparse/red and flash by changing the pixel pattern rather than lighting a full 96x16 inverse frame.

### 2. Owner panel trust model / CSRF

The README correctly says never publish port 8081 because the owner panel has no password. Please review whether trusted-LAN-only is sufficient. A cross-origin HTML form can still POST to a local service even when JavaScript cannot read the response. If worth the complexity, consider same-origin validation and/or a CSRF token. Do not over-engineer unless the actual exposure justifies it.

### 3. NASCAR live polling during a race

Sources.look() fetches the live NASCAR feed every ticker loop while self.racing is true, which is roughly every 10 seconds. LIVE_IDLE=60 only limits idle polling. This may be intentional for flag/lap responsiveness. Confirm whether 10 seconds is acceptable to the undocumented source and whether failed refreshes should retain prior live state longer.

### 4. dim(parts) assumes non-empty input

ticker.dim() indexes small[0]. Current callers appear to provide populated parts, so this may be safe today. Please confirm there is no reachable empty-list path. A defensive early return for empty parts would make future cards safer.

### 5. Simultaneous interrupt precedence

Please reason through and ideally test:
- timer final minute + outage
- timer done + owner message
- timer done + guest message
- live NASCAR flag change + timer
- Show it now + new outage
- any of those at <=5% brightness

Current high-level precedence appears to be: off/0% -> timer takeover -> Director logic (show/news/message/race/card/clock). That means timer takeover wins over everything. This may be exactly right; it should just be intentional and tested.

### 6. Show it now while timer takeover is active

Because timer takeover happens before Director.pick(), a last-minute or finished timer can block a manual show-now card until the timer leaves takeover state. Confirm the owner page makes that understandable rather than looking like the button failed.

### 7. Card frequency versus duration

Cards have per-card display duration, but long-term usefulness would improve if some cards also had a minimum revisit interval. Examples: weather-now frequent, 3-day forecast less frequent, Pi-hole infrequent, countdowns infrequent, stocks conditional, race cards more frequent on race day. This is a future enhancement, not a required rewrite.

### 8. CI

A lookup for .github/workflows returned 404, so there does not appear to be GitHub Actions CI. Consider a minimal workflow that runs: python3 -m unittest on push and pull request, assuming no tests require real Bluetooth hardware or secrets.

### 9. Minor cleanup

The top docstring in ticker.py repeats the state.json / forecast / NASCAR explanation. Harmless, easy cleanup.

## Priority direction from Dave

1. Keep /sign as the single control center.
2. Keep/enhance quick controls.
3. Timers.
4. Rain/snow-soon alerts.
5. Strong priority/interrupt behavior.
6. Clock should dominate normal use.
7. Better ultra-dim/night behavior.
8. Guest-message controls.
9. Clear currently-showing status.
10. Display queue/history if useful.
11. Per-card frequency/minimum revisit intervals.
12. Conditional stock display rather than clutter.
13. Race-day behavior.
14. Household/network alerts.
15. Reusable card-layout helpers.
16. Bluetooth reconnect hardening.
17. Logging of why cards were shown/skipped.
18. Physical-panel validation after software changes.

Again: no calendar feature.

## Do not rewrite casually

- raw L2CAP/ATT path in signlink.py
- MTU 185 behavior
- 7280-byte buffer / 150-shape assumptions
- spacing/rendering behavior
- guest/owner port separation
- atomic JSON replace/locking model
- scheduler timing tied to measured dots-per-second

These areas reflect observed hardware behavior and should change only for a concrete reason with real-panel validation.

## Requested review outcome

Please leave one of these conclusions after review:

- Looks good as-is — no functional issue found; only cleanup suggestions.
- Safe patch set — small defensive/security/test improvements that do not materially change panel behavior.
- Behavior change proposed — describe the exact visible LED-sign behavior change before implementing it.

If making changes, preserve existing behavior where possible, run the full unittest suite, and add tests for any change in timer priority, guest behavior, dim mode, interrupts or scheduler timing.

## Suggestion box — fun / optional ideas

These are optional future ideas, not required fixes. Prioritize usefulness and keep the clock dominant. Do not add calendar features.

### Animated transitions between pages/cards

Use a short 0.5-1.5 second transition when switching from one normal card/page to the next.

Possible transitions:
- horizontal wipe
- center-out reveal
- pixel dissolve
- scan line
- subtle glitch/static flicker
- checkered-flag wipe for race content
- rain/snow transition into weather
- tiny car driving across before NASCAR/dirt cards
- heart transition before girlfriend messages
- satellite pass before Starlink/network content

Suggested setting:
- Off
- Subtle
- Fun

Urgent alerts should be able to skip the transition and appear immediately.

Because this sign is not a normal framebuffer, transitions can be implemented as short multi-frame Picture animations rather than true compositing of old/new screens.

### Fun animations

Good fits for 96x16:
- bouncing ball
- Pac-Man-style chase
- Knight Rider scanner
- Matrix-style rain
- snowfall
- fireworks
- lightning flash
- moon/cloud animation
- sunrise/sunset
- Christmas tree/lights
- Halloween pumpkin/ghost
- checkered flag
- green/yellow/red race flag animations
- tiny race car driving across
- UFO/dinosaur/ghost easter eggs
- bouncing DVD-style dot/logo
- animated equalizer
- Wi-Fi bars dropping during an outage
- satellite/dish animation for Starlink status

Prefer event-driven animations instead of constant animation.

Examples:
- checkered flag after a NASCAR finish
- snow animation when snow starts
- fireworks at midnight New Year's
- heart animation before girlfriend messages
- quick startup animation when the sign reconnects
- caution animation on NASCAR yellow
- countdown celebration when a countdown reaches zero

### Idle / screensaver behavior

If there is no active message, alert, timer, race, or especially useful card, optionally run a 5-10 second fun animation once in a while, then return to the clock.

This should be rare enough that the panel still feels like an information display rather than a toy.

### RSS / news feeds

Add a generic RSS/Atom engine instead of hard-coding each feed.

Potential categories:
- Tech / AI / cybersecurity
- General breaking news
- Local Capital Region news
- Motorsports
- Space/science
- Custom feeds entered from /sign

Recommended behavior:
- only show recent headlines
- deduplicate similar stories
- strip source boilerplate
- cap scrolling length
- remember already-shown headlines
- optionally show one headline every 15-30 minutes
- support per-feed enable/disable
- support per-feed frequency
- preview each feed card
- allow Show it now

A breaking-news-only mode may be more useful than constantly rotating headlines.

### Girlfriend / guest reactions

Since the guest link is currently only being shared with Dave's girlfriend, abuse/rate limiting is not a priority.

Optional guest reaction buttons:
- heart
- kiss
- laugh
- angry face
- celebration

Each reaction could trigger a short themed animation before the message.

Could also support quick canned messages/reactions without typing.

### Mini-scenes / modes

Add one-tap scenes that temporarily change enabled cards, brightness, animation style, and rotation behavior.

Examples:
- Race Night
  - prioritize race cards
  - use checkered/race transitions
  - suppress stocks
  - show green/yellow/checkered animations
- Christmas
  - snowflakes
  - Christmas countdown
  - festive transitions
- Quiet Night
  - minimal red-only clock
  - timers/messages/urgent alerts only
  - no novelty animations
- Storm Mode
  - emphasize weather alerts
  - rain/lightning animations
  - suppress low-value cards
- Party
  - more frequent fun animations
  - brighter colors
  - less utility clutter

### Weather personality

Optional weather-reactive visuals:
- rain streaks
- snowflakes
- lightning
- drifting clouds
- sunrise/sunset transitions
- moon phase
- freeze effect
- storm warning animation

Also consider useful weather cards beyond generic forecast:
- snow accumulation forecast
- air quality
- UV
- pollen
- road-condition alerts if a reliable feed exists

### Race-day enhancements

Ideas:
- race countdown animation in final hour
- green flag sweep
- yellow caution pulse
- red flag flash
- white flag animation
- checkered finish animation
- halfway / 10-to-go / final-lap milestones
- post-race winner card
- dirt-track event-day emphasis

### Network / home-status visuals

Potential event cards or animations:
- Internet down
- Internet restored
- Starlink online/offline
- Pi-hole paused/down
- Jellyfin unavailable
- multiple active Jellyfin streams
- service recovery animation
- optional internet-speed snapshot
- optional home network/device status

Prefer state-change alerts over constant "everything is fine" cards.

### Media / music

If media metadata is available:
- artist/title card
- animated equalizer
- album/track transition
- new movie/show added to Jellyfin
- active-stream count

### Package / travel / practical cards

Optional future ideas:
- package delivery status
- delivery approaching
- commute/travel time
- sunrise/sunset
- power outage / UPS runtime
- local closures
- road-condition alert

Only add these if data sources are reliable and they do not clutter the rotation.

### Mini-games / interactive toys

Potential phone-controlled extras:
- Pong
- Snake
- simple reaction game
- one-button runner
- pixel race

Keep these completely optional and separate from normal sign behavior.

### Design principle

The panel should gain more possible behavior without showing more clutter all the time.

Prefer:
- event-driven
- conditional
- short
- visually bold
- easy to read from across the room
- themed transitions only when appropriate
- instant bypass for urgent alerts

---

## Settings page cleanup and animated weather preview (2026-12-25)

Review baseline: `main` at `2c5d8f2713ec7422d91b407c84a2cdfe9d5aeaed`. PR #46 already combined the Sign and Pixoo module lists, #47 added Show Now, #48 added Pixoo Pi-hole, and #49 aligned the displays' day/night weather imagery. Build on those changes rather than recreating them.

**Goal:** make the phone control panel easy to operate with one hand, without removing functionality or changing the panel's physical behavior. Dave also wants the terminal-style weather to visibly type out in the settings-page preview.

### 1. Four top-level tabs

| Tab | What belongs there |
| --- | --- |
| **Now** | Live Sign and Pixoo previews, actual current content and connection/freshness, power control, quick brightness, Show Now (Sign / Pixoo / Both), quick timer/message, active timers and due reminders |
| **Modules** | Compact content rows, individual Sign/Pixoo enable settings, conditional display, rotation order, duration, pause/return, pairing and previews |
| **Media** | Full message composer, active message management, photos/clips, guest submissions, uploads and moderation |
| **Settings** | Day/night brightness and schedule, existing data sources (news, calendars, reminders, countdowns, holidays), guest link administration, device health, refresh/restart, wall layout/gallery links, scroll calibration |

Keep the existing owner panel URL and routes working. Do not add calendar integrations; calendar-related controls already present in the code can remain available. Distinguish the wall dashboard (separate layout editor) from the LED Sign and Pixoo; do not imply that it participates in Sign/Pixoo pairing.

Put the live previews and immediate actions first on Now. The full four-slider brightness editor and night hours should not push the live displays below the fold. Show risk information when meaningful, not as permanent clutter. Respect existing brightness/dim behavior and clarify the difference between dimming hours and actual sunset-based weather imagery.

### 2. Compact, expandable Modules

The current `modules.py` contains 16 content groups (plus fixed Clock and Messages); `ticker.py` defines 22 Sign cards; `together.py` defines 12 regular Pixoo screens. Each row currently displays its preview(s), toggles and Show Now buttons before the advanced details are expanded. On phones this is a long list, especially the five-card Weather group.

Instead show a short heading, compact Sign/Pixoo status or toggle, and a chevron. When expanded, reveal per-display previews, individual subcard toggles, Show Now, pause/resume, timing, conditional display, colors, styles and pairing. For a multi-card group preserve every individual switch, indicate mixed states, and avoid silently enabling/disabling all subcards. If a display does not support a module, show an unobtrusive N/A rather than a large empty card.

Example, not a mandate for exact styling:

```
WEATHER
  Weather         Sign: Mixed     Pixoo: On   >
  Weather alerts  Sign: On        Pixoo: On   >
  Power risk      Sign: On        Pixoo: On   >

RACING
  Live NASCAR     Sign: Off       Pixoo: On   >
  Next race       Sign: Off       Pixoo: Off  >
  Dirt tracks     Sign: On        Pixoo: On   >
```

Use small meaningful state labels: enabled, disabled, paused until [time], only when needed, and waiting for/stale data. Do not confuse a configured enabled card with one currently eligible to display. Retain the example-data indication. Keep tap targets at least 44px, readable contrast, keyboard-accessible controls, and remembered expansion state.

### 3. Separate browsing and rotation

Organize the normal list into convenient categories: Weather, Home/Network, Racing, Entertainment/Media, Information and fixed Clock/Messages. Browsing/filtering must never modify the stored order.

Use a distinct **Edit rotation** view with the existing accessible drag/arrow controls. The saved Sign order and Pixoo order must survive entering/leaving it; preserve the order of independently configured cards even if grouping would otherwise make them adjacent. Allow edits to the correct display, and make coupled behavior clear when applicable. Do not silently couple their independent rotation orders.

### 4. Move Match into Modules

Put the three existing `together.MODES` options in one clearly labeled selector near the top:

- Independent displays (On its own).
- Pixoo follows Sign, photos in between.
- Pixoo follows Sign, all enabled screens in between.

Show pairing override and dwell duration in the expanded module where it matters. Provide an advanced all-pairs overview if needed, but avoid maintaining duplicate edit forms. Preserve existing mappings, special alert/message behavior, fallback/solo screens, current priority hierarchy, disabled-screen skipping, and all existing pairing durations. Explicitly explain that matching is content coordination, not a claim that the two devices are physically synchronized to the frame.

### 5. Animated terminal-weather settings preview (requested)

**Current situation:** `pixooterm.py:screen(..., t, ...)` already renders a typed command, blinking cursor, weather artwork and incrementally typed answer. `pixoolook.py:_picture()` deliberately collapses animated frames to one middle PNG, and `_screens().weather()` passes a finished phase for the typed style. `control.py:pixoo_looks()` also treats the "both" (Take turns) option as modern-only for the preview. The effect on the Pixoo itself exists, but the settings-page weather thumbnail doesn't show the typing.

Show the real type-out sequence when the Weather module is open, or when the user taps **Play preview**. Reuse the existing renderer/data, keeping text and icons faithful to the actual device. Do not send preview frames to physical hardware.

- Pixoo: begin with the blinking prompt and `> WEATHER` typed a character at a time, load the sky scene, type conditions/temperature/feels-like/wind, then high/low or quip; show the final screen for a moment.
- Sign: preview its actual 96x16 VGA-font scroll/prompt behavior using `signterm.py` and the existing canvas rendering. If offering extra typing in the web preview, label it a web styling preview rather than claiming the Bluetooth sign can render that exact effect. The hardware's existing scrolling and blinking cursor must remain intact.
- Preview styles: Regular, Typed out, Take turns. The last should demonstrate both styles, or expose a preview toggle. Use the selected device's existing style/font settings rather than introducing new unrelated settings.
- Use actual weather when available; otherwise display a clearly marked example. Never change a real weather value just to produce animation.
- Include Replay and Pause, with no constant animation in collapsed sections. Respect reduced-motion preference by showing the final frame and allowing deliberate playback.
- Generate a small cached frame sequence or a tightly bounded animated image from existing renderers; reuse it on the browser. Prefer no additional Pi polling outside the Weather preview. Avoid rendering fresh frames per browser tick or repeatedly fetching the same forecast.
- A mock timing target: command ~1.3s, scene load ~0.7s, then the existing answer cadence; use the real renderer timings if they differ.

### 6. Scope saving to what changed (highest technical priority)

The current owner JS posts `new FormData(form)` and `new FormData(pix)` on changes. Hidden inputs and controls from other tabs remain included. `signpage._handle(..., "settings")` reconstructs colors, animate and durations; `control.Handler.do_POST` reconstructs all Pixoo screen toggles and resets `cfg["dwell"] = {}` before repopulating it from form values.

In particular `control.pixoo_sides()` renders a dwell slider even when the underlying config has no explicit override, using `DWELL_HINT`. Saving an unrelated change can therefore materialize all displayed default hints as fixed dwell values; contrary to the comment above `DWELL_HINT`, the full form submission doesn't know which slider was moved. Please verify/reproduce before fixing.

- Represent automatic (time-of-day/race-night) timings distinctly from explicit overrides. Provide Reset to automatic.
- Save only the setting(s) actually edited, merging with current settings under the existing safe write/lock mechanism. Patch-style semantics must distinguish absent field ("leave unchanged") from deliberately unchecked, cleared, or zero values. Keep existing full-form behavior compatible until all callers migrate.
- Avoid out-of-order autosave requests and stale tabs clobbering unrelated changes. Serialize/coalesce changes, show Saving / Saved / Couldn't save, and reload or roll back the failed control when necessary.
- Ensure no setting gets reset because its expandable section or tab is collapsed, not rendered, or a new category is selected. Preserve safe atomic storage, guest/admin separation, and the process isolation between control and renderer.

### 7. Preview and UI performance

`signpage.OWNER_SCRIPT` calls `look()` every 30s even outside Modules; Pixoo's `looks()` already gates on visibility and the Modules tab. `control.PIXOO_JS` fetches the live mirror every 2s whenever the document is visible, even when the Now panel is hidden. Make network polling and animation visibility-aware. Preview only the visible/expanded cards, avoid fetching the whole gallery/rendering all cards for a single static control change when feasible, and reuse cached frames. The existing 20s preview cache, 5s Now status and timer update, and IntersectionObserver are useful starting points. Do not poll the physical Bluetooth sign from the web panel.

### Suggested implementation order and regressions

1. Reproduce and test accidental dwell overrides and stale whole-form writes. Fix request scoping/merge semantics before lazy-rendering forms.
2. Restructure navigation and compact module rows, preserving routes, existing settings, per-card visibility and accessible controls.
3. Add per-module Match details and separate category browsing vs ordering.
4. Add the animated terminal-weather preview, including Take turns and reduced-motion, using the existing renderers.
5. Optimize polling and review real mobile layout at 375–430px widths and desktop.

Acceptance checks:
- On a phone, power, live displays, Show Now, message and timer are quickly accessible; all existing settings remain discoverable.
- All current control actions work after reload, including custom colors/fonts, schedules, pause/return, split cards, show-when-needed, photos, guest rules, match modes and wall links.
- Changing one module or brightness field doesn't alter other settings, clear the Pixoo pin, reset existing pause/return times, or overwrite automatic dwell rules.
- Two browser tabs changing different settings preserve both updates.
- Category browsing does not change order; explicit reorder saves correctly.
- Weather preview types out and can replay using saved weather styling without touching hardware; sample/stale status remains clear.
- Hidden tabs stop unnecessary preview requests and animations. Preview failure must not block settings or the display loop.
- Run existing offline tests, including `test_panel.py`, `test_modules.py`, `test_together.py`, `test_backon.py`, `test_needed.py`, `test_shownow.py`, `test_scroll_control.py`, `test_ticker.py`, `test_sundown.py` and the full suite (`python3 -m unittest`). Add focused regressions for scoped saving and preview modes. Test the actual owner page in a browser before hardware validation.

This is a review and implementation proposal, not a request to rewrite rendering/scheduling, expose new services, or replace the existing application. Please independently verify the findings against the latest checkout and make a small, reversible plan. No application code was changed in this handoff.

### Status (2026-12-25)

Done: scoped saving with automatic screen times (`together.merged`, `together.times`, `test_saving.py`), four tabs, Match inside
each module, the typed weather preview (`/pixoo/typing`), and polling only for the tab that's showing.

Left alone on purpose, because Dave asked for them this way: brightness stays at the top of Now, every module keeps its pictures
in view, and Change order moves a module on both displays. The typed-out weather is only on
the Pixoo: Dave had the sign's version taken out, since it could only scroll.
