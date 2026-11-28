# Input response and visual audit — 8 November 2026

This audit implements fixes, preserving the existing presentation and election
data. It concentrates on navigation, response to input, stale views, hover cards,
map drawing, polling-page loading, and desktop/tablet layouts. It is not a claim
that every possible application state or external election feed is bug-free.

## Measured improvements

Measurements were taken on this laptop in Chrome at 1440 × 1000. Map figures are
five synchronous **warm redraws**, not cold downloads, complete navigation time,
or tablet network latency. The laptop was also running the normal application;
absolute times vary with available memory and other work.

| Workload | Before | After | Evidence |
|---|---:|---:|---|
| World map redraw, median | 204.7 ms | 3.3 ms | `render_before.json`, `render_after.json` |
| U.S. national map redraw, median | 188.0 ms | 5.8 ms | Same files |
| 200 hover-card updates with 300 result rows | 572.7 ms | 15.9 ms | `reproduce_before.json`, `reproduce_after.json`; synthetic stress case |
| Poll directory SQL queries, repeat request | 868 | 19 | `polling_before.json`, `polling_after.json` |
| Poll directory request, repeat requests | 0.76–0.79 s | 0.31–0.34 s | In-process requests against the same copied database |

The complete polling-directory HTML was **byte-for-byte identical** before and
after the batching change: 367,557 bytes, SHA-256
`534b957e9635f96804473921cda1e01663a027c0cc1c84156594950601908134`.
No scoring, weighting, election figures, or table layout changed.

Artifacts and measurement scripts are in `output/audits/ui_response_2026-11-08/`.
Backups of the files changed in this audit are in
`output/backups/ui_response_20261108/`. These preserve the starting working-tree
versions, including pre-existing changes; they are not copies of Git HEAD.

## Confirmed issues and implemented fixes

Confidence is high for the findings below: each is supported by an original
failing browser regression, a recorded reproduction, or repeatable measurements.
Effort describes the implemented change, not an invitation to implement it again.

| Priority | Finding and user impact | Fix and source location | Effort |
|---|---|---|---|
| Critical | Live job health recorded event-loop stalls up to 64.5 seconds. Stack traces caught synchronous Russia HTTP requests, Sweden JSON serialization/writes, provider SQL configuration loads, legislative coverage checks and TLS-context creation on the server's main event loop. HTTP and WebSocket handling share that loop. | `JobRegistry.run_async_builder` in `app/services/job_registry.py:180` runs the five independent Sweden/Russia/Morocco/Israel/Holborn ingestion pipelines in tracked workers, each with its own async clients. `app/services/live_updater.py:694` moves the coverage pass to a worker. Three provider configuration loaders in `app/services/results_provider.py` now run off the event loop, serialize cache refreshes, and move Enhanced Voting's contest search off the loop. `ResultsProvider._ready_client` moves initial HTTP/TLS setup to a worker and shares the client across concurrent requests, including the Civic provider in `app/services/us_general_results.py`. Requests themselves stay on the original loop; certificate verification, source rules, cadences and returned data are unchanged. | Medium |
| High | Direct New Zealand → Vietnam entry left both country layers and both sidebar modes active. Older entry functions only hid a hand-maintained subset of other countries. | `prepareCountryMapEntry` in `app/static/js/map_app.js:3557` retires outgoing layers, mode/selection classes, labels and optional overlays. All 42 named country entries and four generic shell entries use it, after their existing guards. Sidebar-collapse preferences remain intact. | Medium |
| High | A ready map remained concealed behind the outgoing snapshot while optional city/place requests were pending, potentially until the eight-second failure cleanup. | `app/static/js/map_transitions.js:447` excludes optional city, place and time-zone helpers from navigation readiness. Geometry remains tracked, and real result fetching continues. | Small |
| High | County-map visibility waited for the state's race list. A late state-entry completion could hide the national map after the user left. | `app/static/js/map_app.js` `enterStateView` separates geometry reveal from race metadata, retains the returned promise's original completion contract, and checks entry generation/current view before fading layers. Race-list helpers do not hold the outgoing snapshot. | Medium |
| High | World and national redraws reprojected unchanged coordinates on every visit or update, causing long main-thread tasks. | `mapProjectionLayout` in `app/static/js/map_app.js:29231` keeps the current world/national projection and paths. Geometry identity, viewport size and reserved bar padding invalidate the cache. Fill/status painting still runs every time. Only two layout slots are retained. | Medium |
| High | A delayed Senate response could replace national data after switching to governor races. Concurrent cold requests also fetched the same office data twice. | `fetchNationalGeojson` in `app/static/js/map_app.js:2718` shares pending requests, adopts data only for the selected office, and invalidates pending generations when changing election years. Other-office data can populate its own cache without replacing the current view. | Medium |
| Medium | Old city results could overwrite the new state's markers; older district time-zone data could replace a newer district's lines. | City and time-zone loaders in `app/static/js/map_app.js` check request generation, view identity, state/district and map type before painting. Later resizes supersede earlier projections. | Medium |
| Medium | On tall displays, national bar re-layout compared raw bar clearance with padding that also included the normal map margin. The mismatch repeatedly triggered expensive redraws while idle. | `renderNational` compares the same effective padding on both sides. It also rejects calls after leaving the U.S. national view. | Small |
| Medium | Each pointer movement cloned every candidate-list row to find matching portraits. Cost grew with the amount of result content already loaded. | `listPhotoRegistry` / `invalidateTooltipPhotos` in `app/static/js/map_app.js:807` reuse the portrait lookup until relevant results, portraits or colours change. Same-task changes are handled; tooltip/SVG mutations do not invalidate it. Existing matching and map-colour rules remain. | Medium |
| Medium | Hover cards extended past the right/bottom screen edges, hiding result text. | `keepInsideViewport` in `app/static/js/map_app.js:874` positions cards within the viewport once per animation frame. `app/static/css/style.css:1868` bounds their width without changing their theme. | Small |
| Medium | The U.S. polling directory made three record queries for each race: 868 total queries on repeat requests. | `average_polling_many` in `app/services/polling_service.py:264` batches record reads and calls the exact same aggregate logic as individual race queries. `app/api/routes_map.py:943` uses the batch result. No cross-request average cache or freshness delay was introduced. | Medium |
| Medium | Provider caches loaded full county geometry while resolving names/FIPS. Fifteen lookup queries selected columns their callers never use, retaining avoidable geometry strings. | `app/services/results_provider.py` uses `load_only` for county name, FIPS and state FIPS. Michigan's county configuration eagerly loads those same fields instead of lazily loading full counties. A real ORM test verifies geometry remains unloaded and the identifying fields remain available after closing the session. | Small |
| Medium | Poll-grading suggestions could show results for an earlier search prefix. The old generation check happened before awaiting JSON; old results also remained clickable during the debounce. The existing browser test reproduced “Magellan” suggestions while the input read “mar”. | `app/static/js/poll_grading.js:68` invalidates/clears suggestions immediately on input, aborts superseded requests, checks identity again after JSON parsing, and prevents an old failure or closed input from reopening/dismissing a newer list. | Small |

Line numbers can move as the program develops; the function names identify the
relevant code precisely.

## Verification and acceptance criteria

The browser regression suite `tests/browser/test_ui_response_audit.py` checks:

- Direct country changes remove the old layer, sidebar mode and header label.
- Late Canada geometry cannot reopen a map after leaving; the existing country
  ownership observer already protects this case and is retained.
- Ready counties appear while optional places or race metadata are still held.
- Late state-entry callbacks cannot hide the national map after returning.
- Reordered national-office, city and district time-zone responses preserve the
  newest selection.
- Hover cards fit the viewport and portrait lookup reflects immediate changes
  to result rows, image URLs and party colours.
- Tall-viewport bar layout settles instead of redrawing continuously.
- Reused projected paths still match a fresh projection after resizing; shading
  still matches current status values.

Backend verification covers batch/individual average equivalence, date windows,
ranked-choice rounds, empty races, withdrawn candidates, and constant query count.
The polling/RCV/grading/trend suites passed **83 tests**. An additional **234
background-worker, provider, scraper-adapter and live-updater tests passed**,
including heartbeat tests for all five ingestion pipelines, three provider
configuration loaders, shared concurrent configuration/client loading, and reduced
county-column loading. A real local HTTP-server test verifies that a client
constructed in a worker makes requests successfully on the server loop. Existing provider fixtures were extended to accept
SQLAlchemy loader options; their vote-count and locality assertions are intact.

Existing browser checks also exercise shading and geographic/treemap transitions,
delayed country responses, repeated navigation, House district geometry, polling
navigation, broadcast/fullscreen preservation, swing maps, and seat bars. Final
run: **64 passed, one failed**. The failure exposed the poll-grading suggestion
race described above. After fixing it, that original test and a new deterministic
out-of-order JSON-response test both passed (**2 passed**). The other browser
tests were not unnecessarily repeated after this isolated search-script change.
All 42 named country entries completed the separate tour without wrong-country
layers or JavaScript errors (31 in the 2026 context, 11 in the 2027 context).

The live server was restarted with the completed fixes and normal collectors.
A subsequent approximately 95-second normal-run probe completed **72/72 HTTP
requests successfully**, with no timeouts. Median FAQ response was 0.1735 seconds;
the observed maximum was 1.918 seconds. The final page checks returned 200 for
the map, polling directory, poll grading and FAQ. Job health's maximum lag in
this shorter post-restart period was 5.234 seconds, including warm-up; this is
not a like-for-like long-duration comparison with the earlier 64.5-second peak.
The final health-check lag was 0.062 seconds. See `live_verified_summary.json`.

## Audit method and practical limits

The test server uses a SQLite backup, a separate port (8879), and disabled ASGI
lifespan. It does not start a second set of scrapers or write to the production
election database. Browser scenarios may seed geometry only in that copy.

Desktop (1440 × 1000) and landscape tablet (1024 × 768) captures were inspected
for world, U.S., New Zealand, Vietnam and Israel. Those sampled views had no
horizontal page/header overflow or JavaScript errors. Poll directory, grading
and FAQ pages also loaded successfully. A separate tour checks named country
entry points in their appropriate world year.

Cold geometry parsing/projection, current server load, image delivery and network
round trips can still take noticeable time. The redraw measurements do not prove
instant cold loading. The production service also runs live collectors, so its
response time may exceed the isolated benchmark. Physical tablet/S Pen latency
was not measured: broadcast behavior is checked in simulated browser sessions.
Very long hover cards and unusual device/zoom combinations deserve further
manual use; no audit can establish the absence of every visual defect.

Temporary Python stack-tracing runs encountered native Python 3.12 access
violations (Windows application-error records). The tracing wrapper has been
disabled and is not part of the running server. The exact native crash cause
was not established; it must not be presented as a proven application bug or a
proven effect of any one change. Normal operation was verified separately after
removing tracing. The external sampling executable was blocked by Windows
Application Control; no security setting was disabled. Optional cleanup of its
temporary folder was rejected by command policy, so the unused package remains
isolated under the audit artifacts, outside application dependencies. Profiler
reference: [py-spy documentation](https://github.com/benfred/py-spy).

The live logs also exposed pre-existing source-refresh failures, including
Morocco's builder calling a missing `morocco_client.fetch_wikitext` function and
Bulgaria rejecting a source page without its expected processed-protocols
header. Those source/data-readiness issues are outside this input/layout change;
the refresh loops retain last-good data and their existing retries. They should
be investigated separately rather than interpreted as new results or repaired
with fabricated data.

## Repeating the checks

Start the isolated server with `.venv/Scripts/python.exe -B
output/audits/ui_response_2026-11-08/run_server.py`, and wait for port 8879. Set
`ELECTION_TEST_SERVER_URL=http://127.0.0.1:8879` before browser tests. The older
map-motion fixture now honors that variable too, so it does not start an
additional server against the real database.

Run the named regression suite and the existing browser suites listed above.
Use `render_benchmark.py LABEL`, `reproduce.py LABEL`, and
`polling_benchmark.py LABEL` in the artifact directory to repeat measurements.
Do not compare a cold run with a warm run or substitute total browser load-event
time for server response time.
