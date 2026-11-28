# U.S. election-night map and seat-bar audit

October 29, 2026. Requested scope: Senate and governor national-state shading; House district shading inside a state; national Senate/House seat totals; smooth changes when results and calls arrive. This document is an audit and implementation plan. No application code, election results, call policy or UI styling was changed.

## What already exists

There is an existing partial plan. `improvements.txt:2593–2617` specifies partial-strength leader colors for LIVE races, full party colors for CALLED races, and chamber bars counting only called/final seats. The `LIVE RESULTS ANIMATION` section around `improvements.txt:10020–10258` specifies in-place animation, exact final totals, reduced motion and broadcast safeguards. These establish useful requirements, but do not mean the requested national/district behavior is implemented.

| Requested behavior | Current implementation | Audit conclusion |
|---|---|---|
| Senate/governor state is light blue/red while a party leads an uncalled race | `statusColor()` at `app/static/js/map_app.js:2123–2160` returns the same `STATUS_COLORS.PAST` for LIVE and CALLED. The state API summary at `app/api/routes_map.py:313–325` has no leader or called-party fields. | Missing. Browser fixtures returned green `#06d6a0` for DEM LIVE, REP LIVE, DEM CALLED and REP CALLED. |
| Called state becomes the winning party's solid color | Same status resolver; key-race gold takes precedence at `map_app.js:2146`. | Missing. A synthetic called key race remained gold `#ffd166`. |
| House district overview uses light leader/full called-winner colors | `renderDistricts()` at `map_app.js:35874–35900` calls the same status resolver. `_district_status_props()` at `routes_map.py:2493–2521` supplies status/key-race/close-time metadata, not leader/call fields. | Missing. County-level vote shading already exists, but is a different view. |
| Senate and House bars allocate called seats to the appropriate party | `/api/us/chamber-call-counts/{office_type}` at `routes_map.py:1694–1716`; `app/services/chamber_call_counts.py:39–88`; shared `renderChamberBalanceBar()` at `map_app.js:29633–29720`. | Partially implemented. The basic called-seat accounting/render path exists, with correctness and refresh gaps below. |
| Bar grows and seat number ticks up smoothly | `renderChamberBalanceBar()` replaces segment and number `innerHTML`; `.senate-balance-segment` at `app/static/css/style.css:3565–3575` has no width transition. | Missing for these bars. A browser fixture moved from 35% to 36% by replacing the segment node; computed transition duration was `0s`, with zero active animations. |
| Open national map and district overview update as calls arrive | `handleLiveMessage()` at `map_app.js:38248–38256` only refreshes the currently selected race in state mode. Reconnect resynchronization at `:38126–38141` refreshes a national view, but ordinary national race-update messages do not. | Missing for ordinary national and unselected district-overview updates. Browser spies observed zero refresh calls in both contexts. |
| Existing result-panel animations can be reused | `app/static/js/live_result_motion.js` animates candidate/reporting bars and numbers. `CONTAINER_ID` at `:320` and `installAll()` at `:362–364` do not install this on chamber-balance bars. `map_transitions.js` handles navigation/control-driven color changes. | Reusable machinery, not a completed chamber-bar or live-map update implementation. |

The active periodic country-results refresh at `map_app.js:38050–38074` is for selected international country views. It is not a national U.S. refresh timer. A comment describing chamber counts as “live” or “polled” is insufficient: the renderer fetches counts when invoked, but the regular national update path does not invoke it for race updates.

## Additional issues the implementation must fix

1. **Voting House seats versus delegate contests.** The live House count endpoint returned `totalRaces: 436`, while `us_house_balance.json` defines 435 voting seats. A read-only database query identified D.C. district `98`, race `567`, as an included `HOUSE` general contest. Its eventual call must not contribute to a 435-seat voting-control bar. Preserve the delegate's own map/result page. More generally, count distinct eligible chamber seats for the displayed cycle/term, not every matching general-election row.
2. **Historical winner can be counted after a correction.** `chamber_call_counts.py:59–67` uses an unordered `.first()` over all statewide snapshots marked `winner=True`. An isolated in-memory fixture contained an older Democratic winner and a later corrected Republican winner. The existing authoritative `statewide_latest_snapshots()` resolved the later Republican winner, but the bar helper counted the old Democratic one. This is a reproduced behavior, not evidence that a production race has already been miscalled.
3. **Fetch failure looks like call retractions.** `fetchChamberCallCounts()` at `map_app.js:29620–29623` substitutes zero calls after a failure. A browser fixture showed a Senate total of 36 drop back to its 34-seat baseline on a simulated network failure. Preserve the last valid totals on outages; only a validated call withdrawal/correction may reduce a party's count. Also check HTTP status and validate payload fields instead of treating any JSON as valid counts.
4. **Geometry/status caches need separate invalidation.** `fetchDistricts()` at `map_app.js:36000–36019` returns cached merged geometry/status indefinitely. A fresh call must refresh the small status payload while retaining cached geometry, rather than simply calling this cached function again.
5. **Broadcast snapshots can capture intermediate bar text.** `remote_sync.js:678–685` observes text and attribute changes; its map serializer at `:694–699` clones `#map`, while `:728` applies `LiveResultMotion.canonicalHtml()` only to other regions. Chamber bars are inside the map. New animations therefore need explicit settled-value serialization for these elements and must not replicate animation frames or disturb pen/fullscreen behavior.

At the read-only snapshot, the Senate baseline was 100 seats, 35 up, 34 Democratic-caucus and 31 Republican-caucus seats not up. The House baseline was 435 seats, all up. These are the program's existing sourced baselines, not new values to hardcode. The endpoints returned zero party calls; some uncontested races already have CALLED status but no winner snapshot. Resolve valid calls from the program's actual accepted call evidence, never by assuming a candidate has won from status or a vote lead alone.

## Implementation plan

### Stage 1 — One authoritative election-night display summary

Add a shared backend resolver for the displayed GENERAL contest and its accepted result/call evidence. Use existing call policy and latest/authority-aware snapshots (`app/services/race_calling_service.py:349`); do not build another projection model or infer a call from percentage reporting. Reuse the resolver for map properties and chamber accounting so they cannot disagree about who won.

Add result-summary fields to the existing state and district status responses, retaining every current public property and the geometry/status endpoint split. Suggested additive block:

```text
election_result:
  race_id, election_year, election_type
  phase                         # upcoming / awaiting / live / called / unavailable
  has_votes, tied, leading_party
  called_candidate_id, called_party
  call_characterization, call_basis, source_as_of
  revision
```

The revision should reflect accepted backend state, not animation time or a timestamp scraped from displayed text. Use consistent field names across the two map levels. Batch lookups across states/districts; avoid one result-history query per polygon. Preserve progressive/split poll-close rules, primary/runoff supersession, special-election geography and the existing election-year request scope.

Resolve the physical seat and current cycle explicitly. Senate class distinguishes separate Senate seats. A primary, pending runoff, earlier special and November general for the same term must not each award a chamber seat. Exclude D.C./territory nonvoting delegates from the voting House balance without deleting their contests. Count each eligible winner once. If two Senate contests share a state, select the displayed contest through existing main/special context; if an overview truly combines them, expose the per-race summary and use an existing mixed-result pattern/tooltip when they disagree. Never average two separate races' vote percentages to invent a statewide winner.

Keep the existing baseline contract (`notUp + accepted calls`). Preserve documented caucus treatment of seats not up; explicitly distinguish party from caucus for independent winners and retain the existing third-party segment. Do not silently convert an independent winner to DEM or REP. The sum of secured, unresolved and other voting seats must equal the chamber's total. A bad 436-seat input must raise an operational validation issue and retain last-good display data; clamping a negative unresolved value to zero is not a repair.

Acceptance: isolated fixtures prove latest corrected winner selection, one seat per contest/term, delegate exclusion, pending runoff stays unresolved, authentic no-vote calls work when accepted evidence exists, primary wins do not count as November seats, and separate year/office contexts stay isolated. Senate totals reconcile to its supplied total; House totals reconcile to 435 eligible voting seats for the current baseline. Test no-vote CALLED-without-winner as unresolved rather than inventing a winner.

### Stage 2 — Apply the requested light-versus-solid map rule

Create a shared U.S. result-display color resolver for the national Senate/governor state view and the within-state House district overview. Keep `statusColor()` compatibility for other maps, primaries and special-status views; apply the new rule in the appropriate result context.

| Accepted display state | Fill |
|---|---|
| No election or polls not yet closed | Existing no-data/upcoming treatment |
| Polls closed, no usable votes/leader yet | Existing neutral/awaiting treatment; no invented blue/red |
| Uncalled with a real leading party, including “Too Close to Call” | A fixed light tint of that party's map color |
| Uncalled tie or unresolved leader | Neutral; tooltip states tie/awaiting evidence |
| Accepted call with an identified winner | Full winner-party color, regardless of who temporarily leads reported votes |
| Valid call withdrawal/correction | Recompute from the new accepted state: light/neutral if withdrawn, or the corrected winner's solid color |

Use the program's current DEM blue `#2166ac`, REP red `#b2182b`, independent/other mapping and existing tint machinery. The uncalled tint must be fixed and visibly lighter than a called fill: a huge early vote lead must not look called. If a named tilt swatch is not already defined, derive one shared light tint from the existing palette and review it at normal map size. Do not introduce a separate competing palette or use polling/forecast probabilities as election-night votes.

Retain “Too Early to Call” versus “Too Close to Call” text from the existing characterization service; the light fill means **leading, not awarded** in either case. After valid election-night data exists, key-race gold must not override leader/winner fill; preserve its importance cue through existing border/tooltip treatment. Update `nationalStatusLabel()`, the map key and district tooltip together so every displayed fill has the correct explanation. Preserve existing county-level margin/flat/votes-left tools and unrelated maps.

Acceptance: synthetic DEM/REP/independent lead, lead reversal, tie, awaiting returns, call, call reversal, keyed race and mixed-Senate fixtures produce the intended colors and tooltips. Governor results never change a Senate or House seat total. A close but uncalled race never adds a secured seat.

### Stage 3 — Refresh open overviews when accepted results change

Extend `handleLiveMessage()` and reconnect handling. For relevant updates on a U.S. national Senate/governor view, refresh its small result summaries; for a national Senate/House view, refresh the chamber totals. When the House district overview is open, refresh only that state's district status summaries. Keep the selected-race detail refresh already implemented.

Invalidate/merge status data separately from immutable geometry caches. Patch existing keyed SVG fills and bar nodes; do not rebuild the full map, refit its projection, reset zoom/selection, clear pen marks or touch fullscreen. Coalesce event bursts into a bounded refresh (for example a 200–300 ms debounce with a maximum wait and one request in flight). If another change arrives while fetching, run at most one follow-up fetch. Refresh the bar on call-only/status changes even when vote counts are unchanged.

Include a visible-view fallback refresh, for example every 15–30 seconds, plus a catch-up on reconnect/visibility/network recovery. Treat that timing as a proposed setting, not a measured latency result. Use year/office/state/selection generation tokens and accepted revisions so older asynchronous responses cannot overwrite a newer view or call. Return map/call totals from a consistent accepted revision or reconcile mismatches before publishing them together.

Keep the last good map/totals on network, HTTP or schema failures, using the existing stale-data/tooltip conventions. Do not zero out valid calls or replay animation for an unchanged poll. Fullscreen/navigation remain under the user's control.

Acceptance: mocked live events change an already-open national map, both national seat bars and an open House district overview without clicking/reloading. Primary or different-office events do not redraw unrelated views. Duplicate bursts add a seat only once; call-only updates are visible; late responses, dropped sockets, outages and rapid navigation preserve correct final state. Record request counts to verify no request per district or animation frame.

### Stage 4 — Animate the existing maps, seat segments and numbers

Preserve fonts, sizes, party colors, majority markers, current checkmark policy, bar placement, tooltips, portraits, map shapes and sidebar layout. This is motion added to the established UI, not a redesign.

- Keep stable, keyed D / unresolved / other / R segment nodes, including zero-width segments. On a valid call, grow the winning party's segment by the exact seat amount while shrinking unresolved by the same amount. Keep D anchored at its existing end and R at its existing end. Preserve the overall denominator.
- Interpolate segment width/transform with CSS or Web Animations, starting around **500–650 ms** with a restrained ease-out. Transition map fill over approximately **300–450 ms** using/reusing `map_transitions.js` for accepted live updates rather than only button clicks. Do not blank/fade the entire map for a new batch.
- Tick each existing numeric total through whole integers to its exact target on the same timeline. A one-seat change is one increment; a batch of three can display three integer steps within the transition. No fractional seats, overshoot, sound, bounce or flashing overlays.
- Initial load, navigation, chamber/year change or broadcast join is a baseline: show the true current totals directly rather than pretending previously called seats have just been won. An unchanged response produces no motion. A rapid new update retargets from the currently visible position; a valid retraction can animate downward.
- Keep accepted numeric state separate from rendered intermediate text. Seat arithmetic, projections, exports and remote snapshots must read accepted values. Extend the motion/snapshot helpers deliberately; adding generic result attributes to a chamber bar does not make its update path correct by itself.
- Honor `prefers-reduced-motion`, hidden tabs and disabled/failed animation support by immediately showing final values. Cancel/settle effects on navigation and free references; never queue an unbounded series of one-seat effects.
- For laptop/tablet broadcasting, send a bounded semantic old/new result patch with context/revision if both endpoints should animate. Otherwise transmit settled canonical map/bar markup and draw a correct baseline on the receiver. Extend `remote_sync.js`'s map snapshot path to settle these bar counts. Prefer native CSS/Web Animations for visuals; do not mutate/send map markup on every frame. Preserve existing sanitization and pen/fullscreen ownership.

Acceptance: browser tests show the same bar and polygon nodes survive; intermediate widths/numbers move; final totals exactly match accepted backend counts; no motion occurs for identical data or baseline loads. Test both parties and independent wins, simultaneous batches, call flips/retractions, reduced motion and a mid-animation broadcast join. A two-device rehearsal verifies no per-frame network flood, stale intermediate totals, overlapping maps, lost pen strokes or fullscreen exit.

## Validation performed and limits

**198 existing tests passed**: `tests/test_live_result_motion.py`, `tests/test_routes_map.py`, `tests/test_calendar_service.py`, `tests/test_race_calling_service.py`. These cover existing behavior; they do not certify the missing feature.

Browser-only synthetic probes reproduced identical LIVE/CALLED fills, key-race gold override, bar node replacement/no animation, zero national/district-overview event refreshes, and a false count reduction after a simulated fetch failure. Evidence is in `data/election_night_display_audit/browser_probe.json`. An in-memory database reproduced stale-winner counting; no real winner or call was changed. Actual election-night returns, fully implemented new animations and a physical laptop/tablet rehearsal were not performed in this audit.

Implementation order: authoritative accounting first, result summaries and shading second, live refresh third, animation/broadcast integration last. Add focused tests at each gate and retain the existing regression suite. No new paid feed, AI polling service or animation dependency is required for these display changes.
