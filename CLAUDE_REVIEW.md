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

### 2. Guest endpoint has no send rate limit

The token entropy is strong, but once a legitimate link is shared or leaked, the current tests explicitly allow repeated sends with no cooldown. Consider a lightweight per-token throttle (for example one accepted send every 5-15 seconds) while keeping previews responsive.

### 3. Owner panel trust model / CSRF

The README correctly says never publish port 8081 because the owner panel has no password. Please review whether trusted-LAN-only is sufficient. A cross-origin HTML form can still POST to a local service even when JavaScript cannot read the response. If worth the complexity, consider same-origin validation and/or a CSRF token. Do not over-engineer unless the actual exposure justifies it.

### 4. NASCAR live polling during a race

Sources.look() fetches the live NASCAR feed every ticker loop while self.racing is true, which is roughly every 10 seconds. LIVE_IDLE=60 only limits idle polling. This may be intentional for flag/lap responsiveness. Confirm whether 10 seconds is acceptable to the undocumented source and whether failed refreshes should retain prior live state longer.

### 5. dim(parts) assumes non-empty input

ticker.dim() indexes small[0]. Current callers appear to provide populated parts, so this may be safe today. Please confirm there is no reachable empty-list path. A defensive early return for empty parts would make future cards safer.

### 6. Simultaneous interrupt precedence

Please reason through and ideally test:
- timer final minute + outage
- timer done + owner message
- timer done + guest message
- live NASCAR flag change + timer
- Show it now + new outage
- any of those at <=5% brightness

Current high-level precedence appears to be: off/0% -> timer takeover -> Director logic (show/news/message/race/card/clock). That means timer takeover wins over everything. This may be exactly right; it should just be intentional and tested.

### 7. Show it now while timer takeover is active

Because timer takeover happens before Director.pick(), a last-minute or finished timer can block a manual show-now card until the timer leaves takeover state. Confirm the owner page makes that understandable rather than looking like the button failed.

### 8. Card frequency versus duration

Cards have per-card display duration, but long-term usefulness would improve if some cards also had a minimum revisit interval. Examples: weather-now frequent, 3-day forecast less frequent, Pi-hole infrequent, countdowns infrequent, stocks conditional, race cards more frequent on race day. This is a future enhancement, not a required rewrite.

### 9. CI

A lookup for .github/workflows returned 404, so there does not appear to be GitHub Actions CI. Consider a minimal workflow that runs: python3 -m unittest on push and pull request, assuming no tests require real Bluetooth hardware or secrets.

### 10. Minor cleanup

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