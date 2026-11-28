# Map navigation performance — November 10, 2026

Implemented faster map entry and exit without changing the visual design or editing election totals. The final fresh-browser run completed all 11 tested U.S. transitions in **146–796 ms** with the normal live collectors running. This measures a visible, usable map after the navigation overlay disappears; it does **not** mean every fresh vote tally or sidebar request finishes within one second.

## Measurements

Chrome, 1440×1000 viewport, this Windows laptop, localhost. The final browser context started without an existing browser cache; the page's new preload hints downloaded boundaries during initial loading. No explicit preload wait was added to that final benchmark. The earlier controlled baseline used a separate server with collectors disabled, while the final run used the main application with collectors enabled. These are observed navigation measurements, not statistically controlled hardware benchmarks or guarantees for other devices/networks.

| Action | Earlier baseline (ms) | Final fresh-browser run (ms) |
|---|---:|---:|
| Enter Texas Senate map | 2,477 | 796 |
| Return from Texas Senate | 2,122 | 402 |
| Enter Michigan Senate map | 2,413 | 516 |
| Return from Michigan Senate | 1,144 | 396 |
| Re-enter Texas Senate | 1,027 | 462 |
| Return from Texas again | 1,152 | 403 |
| Switch national office to House | Not recorded separately | 146 |
| Enter Texas House districts | 3,746 | 453 |
| Return from House districts | 3,577 | 295 |
| Enter Texas state legislature | 2,110 | 252 |
| Return from legislature | 6,227 | 312 |

Raw results: `output/audits/map_latency_2026-11-09/final_bounded_browser.json` and `before_isolated.json`. Reproduction script: `output/audits/map_latency_2026-11-09/probe.py`. The script invokes the established navigation entry points and records rendered geometry, overlay removal, long tasks, requests and JavaScript errors. The final run reported no JavaScript errors. Earlier experiments, including interrupted runs and slower cold downloads, remain in the same directory; they are not silently discarded as successes.

## Confirmed causes and fixes

1. **Presentation waited for unrelated work.** Navigation overlays could conceal a drawn map while sidebar, call-count or other requests finished. Navigation now reveals usable geometry promptly. Real subdivision loaders still hold the outgoing map while a temporary outline is being drawn, preventing the old polygon flash/overlap problem. Native zoom and handoff timings were shortened to 180–220 ms and 80 ms.
2. **Boundary downloads competed with live queries.** Added read-only, content-addressed county, House and legislative boundary assets, compressed in advance. HTML starts fetching the three boundary bundles early. Only one complete family stays decoded in JavaScript, plus a bounded cache of individual maps. Already downloaded bundles can supply the clicked state's geometry without another server request. Missing assets retain the original API fallback. The three compressed bundles total approximately 10.24 MB, downloaded once per content version through ordinary HTTP caching.
3. **Return navigation waited on the server.** Returning to the national/world/chamber map now restores existing parent geometry immediately and refreshes data separately. An office changed inside a state gets its own cached data or neutral geometry, rather than briefly inheriting the previous office's party colours.
4. **Repeated fitting and path generation.** Multiple recent projection layouts and SVG paths are retained in bounded caches. A late chamber-bar measurement no longer re-projects the national map while an inward zoom is already running.
5. **Obsolete work occupied browser connections.** Duplicate pending call-count and overlay requests now share work. City/timezone requests are cancelled when leaving their view; interrupted requests do not poison the completed cache. Live results and shared boundary requests are preserved.
6. **Late responses could repaint the wrong view.** Entry generations, House request guards and legislative chamber request identities prevent stale work from reopening a state, replacing an open district, or drawing an old chamber over the new view. A quick Back also cancels a pending inward zoom.
7. **Background work contended with serving the UI.** Source-choice validation, HTTP-client initialization and generation-file resolution moved off the async server loop where appropriate. Legislative coverage is derived once per registry object. Byte-identical national-feed responses reuse the parsed payload while continuing to check at the original cadence; changed bytes are parsed immediately. Source validation and result freshness checks remain in place.

## Data, compatibility and maintenance

- `ingestion/prepare_navigation_geometry.py` reads the installed database in SQLite read-only mode and existing legislative files. It publishes geography and chamber structure, never candidate votes or race calls. Alaska retains its existing State House geography; other current subdivision choices keep their original API paths.
- Display overviews use the existing House simplification tolerance (0.0003 degrees, topology preserved) and five-place coordinate rounding. Exact source boundaries remain unchanged for spatial joins, clipping and result aggregation. Special/historical House elections retain their existing geometry endpoints.
- Live counts, calls, certification and candidate information continue through the original APIs. Neutral preview shapes are not represented as reported results. Their lists and clicks remain usable while actual results load.
- Rebuild prepared assets after reseeding/changing boundaries or legislative chamber metadata:

  `.venv/Scripts/python.exe -B -m ingestion.prepare_navigation_geometry`

  Refresh the browser afterward. The HTML reads the current manifest, whose bundle URLs change with their content. Missing prepared files degrade to the existing endpoints. Geometry preloading is not a replacement for election-result collection.
- No new application runtime dependency was added. Pre-edit copies are under `output/backups/map_latency_2026-11-10/`. Do not restore that directory wholesale over unrelated subsequent work.

## Verification and limits

The Python regression selection passed 157 tests, followed by 12 focused tests after the preload-hint addition (including the new template fallback test). Coverage includes source-byte preservation, compressed assets, HTTP encoding negotiation, fallback paths, registry invalidation, thread execution, unchanged/changed live feeds, source validation and generation consistency. Ruff passed for the added script and test files.

The browser audit initially passed 36 of 38 checks. The audit exposed a genuine temporary-outline regression, which was fixed, and an existing test that depended on Louisiana retaining a live polling-derived key-race designation. That test now supplies its designation only in the browser. A subsequent isolated targeted run passed all five checks for House rendering and rapid state changes, delayed subdivisions, preview clicks during pending results, Back during a native zoom and missing prepared-asset fallback.

After the final preload changes, the fresh-browser latency benchmark completed all 11 transitions with no JavaScript errors and approximately 143.2 MB of used JavaScript heap. A repeat of the five functional checks against the collector-enabled main server passed three checks but was not a clean suite pass: the House test completed its House-map checks and then failed during its later Senate page startup (`mode` was undefined), and the Denmark fixture timed out loading its initial page. Startup under live load remains an unresolved limit; these failures are not described as passing tests. The final geometry/decoder/preload unit selection passed 12 checks, and syntax/static checks passed. All temporary audit servers have been stopped.

The one-second target is met for the measured U.S. routes after the program's initial page loading/preloading. Initial startup, first detailed district/result downloads, absent assets, international routes and poor network conditions can still exceed it. Earlier unprepared cold House/legislative downloads exceeded one second; early HTTP preloads specifically address that path. All elections have not been exhaustively benchmarked. Existing unrelated source failures (including New Zealand feed 404s and rejected source roster changes) remain separate from navigation performance.

This laptop also had only about 0.5–0.7 GB of free physical RAM during verification. The implementation therefore keeps decoded boundary-family storage bounded instead of retaining all three expanded bundles. The benchmark records JavaScript heap usage; that value is not the browser's total process memory. Temporary audit servers are stopped after verification; the normal main application remains running.
# November 27, 2026: rapid state changes and House district entry

Rapid-state browser checks reproduced two defects: state entry revealed every office button before its own race catalog arrived, and a delayed Alaska turnout response could redraw a map after navigation. State entry now shows only known offices for that state, catalog prefetch starts on national-map hover, and late summary/district/turnout callbacks must still belong to the current navigation generation. House district cards and map clicks retain their own state/office context. The existing House list reset was already correct and was retained.

House district entry now uses the shared camera/crossfade lifecycle, with the district ID included in its navigation identity. Existing map placement, projection, padding, colors, drawing overlays, fullscreen behavior and reduced-motion behavior are preserved. Result properties refresh separately from retained geometry; the existing full GeoJSON response remains the default API contract and fallback. Invalid cross-state or cross-district race requests return 404 instead of shading a district using another race's fallback totals.

First-time district entry also exposed on-demand geographic clipping. The measured first visits took 8–17 seconds despite much faster repeat visits. Exact intersections are now prepared in `data/boundaries/district_clips/` and loaded across server restarts. A source/code fingerprint rejects stale disk files, concurrent cold requests share one computation, and missing/corrupt/unwritable caches fall back to the existing calculation. This cache contains geography only, never election results. Source coordinate round trips and geographic identities are covered by regression tests.

Measured desktop transitions after preparation (milliseconds):

| State | House state map | First district visit | Repeat district visit |
|---|---:|---:|---:|
| Texas | 451 | 513 | 327 |
| Virginia | 301 | 295 | 268 |
| California | 386 | 279 | 267 |
| Michigan | 350 | 264 | 266 |
| Florida | 383 | 247 | 265 |
| Ohio | 287 | 560 | 268 |

These 18 observations used a fresh local isolated server with collectors disabled, a 1440×1000 Chrome viewport, stored real results and the normal House boundary preload completed before timing. District-first visits are separate from repeats. The measurements include usable result shading/panels and completion of the navigation handoff. They do not establish a one-second guarantee for initial website startup, every route/device, remote upstream delays or slow public internet connections. An earlier first disk-cache run still exceeded one second in Michigan and Ohio; the later instrumented run above followed persistent metadata/cache preparation. Both runs are retained, not averaged away.

Before exposing a fresh deployment, or after updating boundary inputs, run `python -m ingestion.prepare_district_clips` on the target data volume. File timestamps can change when sources are copied to a new host; its cache must pass that host's fingerprint checks. Alaska's at-large House map uses the existing statewide geometry path. The preparer also handles stored historical House district geometry. It does not change candidates, votes, calls or database rows. Keep this preparation outside interactive requests.

Local preparation completed all 608 files (435 current and 173 historical), with no failures or empty clips, totaling about 84.6 MB. Restart the service after rebuilding changed boundaries because existing in-process caches retain their former geometry. The main service was reloaded and the new properties-only response and cross-state rejection were verified live. Thirty-five focused unit checks and six browser checks against the running collector-enabled service passed, including the one-second repeat-House check (416 ms). JavaScript syntax checks and lint checks for the new Python files passed. The first properties-only request during service restart took 4.33 seconds; subsequent checks took 130–158 ms. Startup remains distinct from the measured ready-page map transitions.

Audit artifacts and measured request timings: `output/audits/rapid_state_switching_2026-11-27/`. `before_disk_cache.json`, `first_after_disk_cache.json` and `measurements.json` preserve the successive observations. Pre-edit source copies are in `output/backups/rapid_state_switching_2026-11-27/`.

The FAQ also has a native Terms of Service dropdown after its existing questions. It is generic website wording, not an assertion that the operator's launch-specific legal obligations are complete. No cookie banner or acceptance mechanism was added. Election-result wording follows the [EAC explanation of unofficial and certified results](https://www.eac.gov/election-officials/election-results-canvass-and-certification); third-party rights are kept separate from the website's terms, consistent with the [USPTO's explanation of outside-authored materials](https://www.uspto.gov/terms-use-uspto-websites).

