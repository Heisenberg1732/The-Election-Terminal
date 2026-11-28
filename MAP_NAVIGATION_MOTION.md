# Shared map navigation motion

Interactive input update: wheel and +/- input now feed one bounded target,
interpolated in log scale on animation frames. This avoids per-wheel jumps and
queued/restarted transitions. D3 still owns pointer anchoring, zoom bounds,
drag/pinch, and all overlay transforms. Recenter uses a 220 ms ease-out; navigation
resets, direct manipulation, hidden pages and reduced motion cancel pending
input. Reduced motion applies the target immediately. Button and selector press
feedback lives in `ui_motion.js`, shared through the base template, with no action
delay, layout change or broadcast DOM mutations. The full 20-case browser suite
passed with these input changes.

The existing visual style, geography, result calculations and controls remain.
The presentation layer in `app/static/js/map_transitions.js` now provides a
340 ms eased camera movement with an overlapping 140 ms opacity handoff for
world → country → region/constituency, and Back.
It also handles election-map choices, year changes and U.S. state-legislative
chamber/district navigation through the same lifecycle. The existing U.S. D3
camera zoom remains; its delayed destination callback is part of the same
navigation intent, so it cannot start a second zoom.

Country and detail entry functions keep their arguments, return values, names
and arity. Manifest entries holding saved function references are updated to the
wrapped entry points too. Existing geographic/treemap and shading interpolation
continue to use their established durations.

The outgoing map stays visible until actual destination geometry is drawn;
fetches and rendering start immediately. A stationary viewport mask confines the
moving snapshot to the map, including when sidebars open. The live SVG, pen
canvas, fullscreen element, handlers and selection are retained. Temporary
snapshots and masks live outside `#map`, so broadcast snapshots do not transmit
the animation overlays or duplicate their definitions.

The incoming SVG and map widgets are held transparent through the projection
reset using temporary Web Animations effects, rather than inline hidden styles.
The incoming map is revealed at its final scale; there is no second scale-up.
Readiness checks include group camera/fade completion and stable geometry, and
wait for sidebar grid transitions before correcting a stale viewport fit. A new
click or Back cancels the old camera callback and all opacity holds. Geographic
shape clicks no longer start a competing recolor observer before navigation.
Existing map fetch/load promises are observed without replacing their return
values or adding downloads. This includes subdivisions fetched after a detail
outline is drawn. Synthetic initial-race clicks stay within the same navigation.

Back/new navigation, resize, hidden-page and reduced-motion changes cancel the
temporary effects. Observers, timers, animation frames and forwards-filled
camera animations are explicitly released. An unavailable destination has an
eight-second cleanup bound. These effects add no per-frame changes to the
application map DOM for broadcast to synchronize.

Validation: all **18 browser cases passed** across the final suite and the
focused delayed-Italy rerun, including world → Denmark →
election districts → constituency → Back, delayed Italy geometry in the 2027
context, interruption, reduced motion, fullscreen/pen-node identity, source-mask
cleanup, U.S. entry, geographic/treemap changes and final shading colors. Added
checks verify that delayed subdivisions stay hidden behind the outgoing map,
and that Back during a native zoom cancels its delayed entry. The early-vote
data/collector subset passed **46 tests**. JavaScript syntax checking passed.

These tests exercise representative renderers and the shared infrastructure;
they do not claim individual visual review of every election dataset. No
network-speed improvement is asserted. A local headless-Chrome Denmark district
capture measured a 10.8 ms click handler and saved frame samples under
`tmp/texas_motion_review`; that single capture is not a general performance
benchmark.
