# Broadcast input and U.S. map performance â€” November 6, 2026

Implemented without changing the application's visual design or election data.

## Confirmed causes and fixes

1. **Broadcast waited for animations to finish.** A trailing 100 ms debounce
   restarted on every SVG animation frame. The eventual message contained the
   entire map, which the display sanitized, parsed and replaced. A local probe
   measured the first visible update about 700 ms after the first mutation.
   SVG transforms, opacity and colors now travel in small, coalesced updates
   every approximately 16 ms. Unchanged geometry is neither transmitted nor
   reparsed. Small panel changes publish independently of map animations.
2. **Current results required sorting historical snapshots.** Some individual
   races contain approximately 500,000 accumulated rows. Distinct geographic /
   candidate keys now lead to indexed lookups of their authoritative rows.
   National summaries use the same approach and a small statewide-only provider
   index. No results cache was added: committed batches and downward corrections
   remain visible on the next request. Existing finality, completeness, provider
   roster, year scope and ranked-choice behavior are preserved.
3. **Duplicate prefetches and obsolete paints.** A click-time prefetch and the
   destination view could fetch the same boundaries and race list concurrently.
   They now share pending requests. Prefetches do not render; county responses
   for a state/race the user has left cannot replace the current map. An older
   response for the same race cannot overwrite a newer response or its cache.
4. **Cursor pacing.** Hover publication changed from approximately 30 to 60
   updates per second. Stationary heartbeats do not duplicate active movement.

## Local measurements

These are measurements on this laptop, not tablet Wi-Fi latency guarantees.
The database benchmarks used the same isolated copy of real stored data.
No fabricated election results or estimated performance figures were used.

| Probe | Before | After | Correctness check |
| --- | ---: | ---: | --- |
| First mirrored animation change, localhost | 700 ms | 24â€“28 ms | Final transform received; no browser errors |
| Bytes sent for the same 30-step transform | 670,701 | 1,480 | Updates arrive during the animation |
| Current local returns, race 1283 | 8.20 s | 0.107 s | Identical selected snapshot IDs |
| Current local returns, race 6003 | 6.21 s | 0.059 s | Identical selected snapshot IDs |
| Current local returns, race 1768 | 4.84 s | 0.040 s | Identical selected snapshot IDs |
| National selection across 6,725 general contests | 11.90 s | 1.93 s | Every selected snapshot ID identical |
| House seat accounting | 6.58 s | 0.202 s | Identical totals and revision |

The per-race figures above time SQL selection, not an entire page load. Real
endpoint timings, SQL plans and browser traces are saved under
`output/audits/input_latency/`. Cold caches, concurrent work, device speed and
network conditions affect total navigation time.

## Safety and compatibility

- Attribute updates identify nodes in one specific full-map revision. An update
  from another revision is ignored. Structural changes and rejoining displays
  still receive complete sanitized snapshots; fullscreen and pen canvas persist.
- The relay and browser both restrict the fast channel to numeric presentation
  values, safe colors and SVG transforms. It cannot write HTML, event handlers,
  URLs, style declarations or arbitrary attributes. Display clients cannot use
  it to control other clients.
- Pending updates coalesce to the latest values under network backpressure;
  bounded packets avoid a queue of obsolete animation frames. Closing a session
  releases the added node references.
- Two additive indexes install idempotently on existing databases. History is
  retained. The initial installation can take several seconds; later starts
  skip indexes already present. PostgreSQL-compatible SQL is retained, although
  runtime benchmarks here used SQLite.
- Existing full-snapshot, navigation, pen, cursor and assistant messages remain
  supported. Refresh both devices after deployment so they use the new channel.

## Verification

Regression coverage includes real browser/WebSocket animation delivery,
structural resync, preserved fullscreen, both-direction stylus hover without
ink changes, rapid House state navigation, obsolete county responses, shared
prefetch requests, source-roster selection, official corrections, the matching
query plan, additive index migration and repeated initialization. Existing
calling, live updater, election-night summary, history and relay-security suites
were also run. The final combined browser run passed 19 checks; after the last
county-ordering fix, all four focused broadcast/navigation checks passed again.
The deployed server returned HTTP 200 for tested map/status endpoints and
reported no failed or stale workers. See JUnit XML and live verification files
in the audit directory.

An older `test_house_loading.py` run passed its Texas geometry and rapid-state
checks but failed its unrelated assertion that Louisiana must currently have a
key-race flag. That assertion depends on mutable polling data. The dedicated
House navigation regression passes without relying on that flag; the flag and
its UI were not changed by this work.

## Operational note

End-to-end tablet latency still includes Wi-Fi, any VPN relay, browser rendering
and display refresh. A guaranteed couple of milliseconds is not realistic on
all connections. The fixes remove measured application delays; the 24 ms result
is a local two-browser measurement, not a measurement from the physical tablet.


## Website broadcast and international navigation follow-up ? December 3, 2026

Confirmed and fixed:

- Structural map changes previously restarted an 80 ms quiet-period timer. They now publish after a bounded 16 ms wait, coalescing changes and retaining socket backpressure. Continuous redraws no longer postpone the first display update until the redraw stops.
- The snapshot sender previously deep-cloned and indexed every warmed-up country's hidden SVG geometry before discarding it. It now prunes those subtrees before cloning, preserves referenced SVG definitions, and retains matching node IDs for subsequent small updates. Hidden geometry is transmitted when revealed.
- 58 static geography loaders now share concurrent downloads and JSON parsing. Each map retains its existing completed cache; live election result requests are not cached by this helper.
- Shared baked-inset requests have request and surviving-geometry guards. Clearing an inset, entering a child map, choosing a newer view or leaving the country prevents a late response from restoring old boxes.
- Delayed corner-placement passes no longer clear placement styles before checking whether the inset is hidden or the map is zoomed in.

Measured on this laptop, with actual same-origin WebSockets and two local Chrome contexts: final continuous structural-redraw probe recorded a median of 409 ms and maximum of 448 ms to painted display (15 samples). Warm country entry/exit including handoff animation: Peru 485/298 ms; Denmark 556/294 ms; Spain 859/306 ms; Morocco 656/309 ms. A separate laptop-to-live-site WebSocket ping/pong probe measured 38.7 ms median and 42.7 ms maximum (8 samples). These are different measurements; the ping is not full tablet-to-display latency, and the local browser measurements do not establish physical-tablet/WAN performance. No before/after speedup ratio is claimed for this run.

Validation: 194 security/protocol/portrait checks and 9 final broadcast/navigation checks passed. Existing hover/scroll and six other fixed-layout country checks also passed. Algeria's test was corrected to allow neutral Party Strength where real local party votes are unavailable, then passed separately. JavaScript syntax and whitespace checks passed. OSV checked 84 pinned packages with zero unresolved advisories. A broader initial browser run stalled and was terminated; it is not counted as a passing suite. The subsequent tests used the isolated server with collectors disabled and did not modify election data.

Evidence: `output/audits/broadcast_international_2026-12-02/` contains raw measurements, JUnit reports, screenshots and `review.json`. Refresh both paired browsers after deployment. Existing styles, fullscreen behavior, ink, hover, scrolling, source vote figures and public pairing protections are preserved. Cold source requests and actual network/device contention can still exceed one second.
