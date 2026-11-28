# Codebase audit and implementation plan

Date: 2026-10-21
Status: **Audit only. Implementation requires the owner's approval.**
Project audited: `C:\Users\Micha\Documents\AI Projects\The Election Terminal`

## Executive assessment

The application has substantial working functionality and a useful regression suite, but several important defects are outside that suite's coverage. All **1,454 tests passed**. Separate reproductions nevertheless confirmed startup/ticker failures, cross-country map overlap, stale result rendering, broadcast fullscreen loss, and unauthenticated script execution through the broadcast relay. The local database also contains **4,444 foreign-key violations**.

The largest measured map bottleneck was the Texas House district endpoint: **7.27 seconds for its first request, 0.94 seconds warm**, returning 8.60 MB of decoded JSON. Broadcast mirroring generated several approximately 2.4 MB HTML snapshots during one Japan entry. These findings warrant targeted repairs before broad architectural refactoring.

**No application, ingestion, test, configuration, or dependency files were changed during this audit.** SHA-256 comparisons of 462 existing source/configuration/test files showed no changes. This report is the only new deliverable in the project. Tests and experiments used temporary scripts and a temporary database copy; live refresh jobs and the automatic AI boot job were not started.

## 1. Scope, architecture, and limits

Inventory: 126 application Python files, 194 ingestion Python files, 9 frontend JavaScript files, and 100 `test_*.py` files. All 320 application/ingestion Python files parsed successfully; all 9 JavaScript files passed `node --check`. The repository already had 462 Git status entries when the audit began. Findings apply to the working directory, not an assumed clean commit or an independently inspected production deployment.

| Component | Responsibilities and interactions |
|---|---|
| `app/main.py` | FastAPI setup, static serving, gzip, database initialization, and roughly three dozen independently scheduled refresh/warmup tasks. |
| `app/api/routes_map.py` | 5,270 lines of page rendering, federal/state results, polling, demographics, fundraising, boundaries, and map APIs. |
| `app/api/routes_state_legislative.py` | Legislative manifests, geometry/status separation, district races, and cached county clipping. |
| `app/models/election.py`, `app/db.py` | SQLAlchemy models, default SQLite or configured PostgreSQL, global election-year filtering, and additive startup schema changes. |
| `app/services/results_provider.py`, `live_updater.py` | Provider selection, source adapters, bounded concurrent fetching, authoritative snapshot persistence, call derivation, and live WebSocket publication. |
| `ingestion/`, country updater services | Scrapers/builders publish JSON/GeoJSON and database content. They are runtime dependencies, not exclusively development tools. |
| `app/static/js/map_app.js` | 36,014 lines / 1,853,064 bytes. Shared D3/SVG map state, country renderers, navigation, election results, drawing, and many caches. |
| `state_legislative.js`, `world_year.js` | Legislative navigation/caching/generation guards and year/country dispatch. |
| `remote_sync.js`, `routes_remote.py` | In-memory rooms, WebSocket navigation, DOM snapshots, pen replication, reconnection, and fullscreen intent. |
| Templates, CSS, ticker, country key | Established presentation, result rows, navigation, clocks/news, legends, and map widgets. |
| Docker/Fly/desktop launcher | Distinct packaging and startup paths; Fly specifies a 512 MB VM and permits scale-to-zero. |

The audit combines repository-wide inventory/static checks with detailed inspection and reproductions of the main execution paths. It is not a claim that every line, election rule, scraped result, or external source has been independently verified.

**Measurement limits:** Windows, Python 3.12.10, the existing virtual environment, local SQLite snapshot, FastAPI TestClient, and headless Microsoft Edge on localhost. Normal desktop startup may select a different database through `.env`; no production PostgreSQL database was benchmarked. No real tablet, Tailscale/DERP route, restricted-bandwidth connection, production container, or prolonged election-night workload was measured. Actual app lifespan startup was deliberately avoided because it can write results and launch an autonomous CLI process. Import timing is therefore not full startup/readiness timing.

## 2. Evidence and baseline measurements

### Tests and analysis

- Full suite: **1,454 passed, 6 warnings, 68.61 seconds**; outer runner elapsed 69.45 seconds. Temporary database, temporary clip directories, no app lifespan, pytest cache disabled, project-write guard active during tests.
- Warnings included geographic-CRS area calculations and the installed FastAPI/Starlette TestClient's deprecated `httpx` integration.
- Ruff: **601 diagnostics** under the installed effective configuration, including **8 F821 undefined-name diagnostics**. Six concern a missing `shapely` module import in one ingestion script; the other two were reproduced as runtime failures. Import ordering, modernization suggestions, and intentional FastAPI dependency defaults are not 601 confirmed bugs.
- `pip check`: no broken installed dependency requirements. This does not mean dependencies have no advisories.
- Strict parsing of the static JSON/GeoJSON files found no invalid JSON/nonstandard numeric constants.
- OSV version matching covered 114 installed distributions; direct dependency release metadata was checked against PyPI. Advisory applicability and runtime reachability are discussed below.

### API timings

Each row used one first request followed by three warm requests in the measured process. Warm values are medians of those three samples, **not p95/p99 estimates**. TestClient timings include request dispatch, SQL, serialization, and gzip, but exclude real network transport and browser rendering. All listed responses returned HTTP 200. Query counts shown are for the first request.

| Request | First ms | Warm median ms | Queries | Decoded bytes | Gzipped response bytes |
|---|---:|---:|---:|---:|---:|
| `/` | 197.00 | 53.88 | 0 | 151,323 | 33,542 |
| `/api/states.geojson?office_type=SENATE` | 2,036.43 | 189.34 | 5 | 1,007,607 | 363,032 |
| `/api/state/24/races` | 29.71 | 22.81 | 6 | 12,584 | 816 |
| `/api/state/24/districts.geojson` | 263.86 | 78.12 | 6 | 604,101 | 176,791 |
| `/api/state/06/districts.geojson` | 2,548.40 | 817.98 | 6 | 8,675,572 | 2,209,539 |
| `/api/state/48/districts.geojson` | 7,271.37 | 937.45 | 7 | 8,597,318 | 2,285,623 |
| `/api/state/24/legislature/lower/geometry.geojson` | 40.51 | 19.09 | 0 | 104,285 | 28,145 |
| `/api/state/24/legislature/lower/statuses.json` | 67.51 | 52.00 | 4 | 40,585 | 5,213 |
| `/api/state/06/legislature/lower/statuses.json` | 157.72 | 61.97 | 4 | 35,353 | 4,260 |
| `/api/state/24/legislature/upper/district/037/counties.geojson` with prepared clip | 25.25 | 17.42 | 0 | 55,404 | 18,955 |
| `/api/ticker?scope=world` | 23.80 | 15.65 | 1 | 5,639 | 1,816 |

A separate first run without the temporary Maryland clip artifact took **2,152.12 ms** for that district's counties; subsequent warm calls had a 9.68 ms median. The later prepared-artifact results above demonstrate why retaining the existing clip preparation/cache is valuable. These are different cache conditions, not contradictory timings.

The first California House request used about 2,078 ms process CPU; Texas used about 5,672 ms. Only 6-7 queries were issued: these measured requests are not evidence of a per-district SQL N+1 problem. Geometry preparation, payload construction, encoding, and compression deserve investigation before indiscriminately rewriting queries.

Fresh-process `import app.main` was approximately **4.52-5.16 seconds** with warm OS file caches. A direct, profiled Maryland legislative-status call took about 97 ms under profiling, with four ORM `.all()` calls contributing about 70 ms cumulatively. Profiling overhead means that 97 ms is not the unprofiled endpoint baseline.

### Memory, browser, and broadcast

- Backend after the representative small-state tour: working set **225.85 MiB**, peak working set **244.05 MiB**, private committed bytes **407.75 MiB**.
- Backend after California/Texas House requests: working set **338.38 MiB**, peak **374.73 MiB**, private committed bytes **528.47 MiB**. Windows private bytes are not Linux RSS and do not prove a 512 MB Fly instance will OOM. They do justify measuring actual container headroom before adding workers.
- Local browser world-map-ready observation: **3.08 seconds**, unthrottled, fresh browser context, existing warmed audit server. This includes a third-party D3 request; cross-origin resource timing hides its transfer-size details.
- Click to parliamentary results-panel availability: Japan **331 ms**, Vietnam **280 ms** in that run. These are not universal complete-map-render or tablet latency figures.
- During the scripted world/Japan/Vietnam tour: **17 browser long tasks**, maximum **378 ms**, cumulative **4,305 ms**. This covers the tour, not just initial load.
- After garbage collection, JS heap grew from 9,865,004 bytes initially to 21,422,204 after the first country tour and 21,803,996 after ten additional Vietnam entry/exit cycles. DOM nodes were 7,003 -> 7,374 -> 7,375; event listeners 978 -> 1,096 -> 1,096. This short run shows retained country/cache data, **not a demonstrated unbounded memory leak**.
- One controller-side Japan entry produced DOM-sync messages of 69,255; 2,370,696; 2,423,941; 2,488,006; and 2,416,765 bytes. These are serialized application bytes before WebSocket compression, not measured wire traffic.
- A synthetic drawing probe started with 500 points and appended one point before each of 100 redraws: **100 pen-sync messages / 2,209,627 serialized bytes**. This is a reproducible amplification benchmark, not a measured human drawing rate.

The local database snapshot contains 51 states, 4,686 county/locality rows, 2,993 offices, 5,585 races, 12,046 candidates, and 148,959 result snapshots. Its SQLite settings were `journal_mode=delete`, `foreign_keys=0`, `busy_timeout=30000`.

## 3. Ranked findings

Priority: P0 = critical exposed security boundary; P1 = major correctness, reliability, or measured usability issue; P2 = significant conditional risk or maintainability problem; P3 = localized/lower-impact issue. Impact is expected impact if the affected path is used. Confidence distinguishes direct reproduction/measurement from source-confirmed behavior and hypotheses.

Effort estimates: XS = usually hours; S = roughly half to one day; M = a few days; L = several days or more. They are planning estimates, not delivery promises. Data repair effort depends on provenance review.

| ID | Priority | Finding / expected impact | Evidence / confidence | Effort | Primary locations |
|---|---|---|---|---|---|
| A01 | P0 | Unauthenticated broadcast clients can execute HTML event handlers on a display | Local security reproduction; high | M | `app/api/routes_remote.py:42,87,98`; `app/static/js/remote_sync.js:719,732` |
| A02 | P1 | Startup reconciliation crashes on undefined `Office`, preventing the chained candidate catch-up | Reproduced NameError; high | XS | `app/services/race_calling_service.py:921`; `app/main.py:72,103` |
| A03 | P1 | Live-results ticker crashes when a race has snapshots | Reproduced NameError; high | XS | `app/services/ticker_service.py:145` |
| A04 | P1 | Docker image omits a package required during app import | Import-visibility reproduction; high | S | `Dockerfile:13`; `.dockerignore:20`; `app/services/polling_updater.py:37` |
| A05 | P1 | Existing local DB has 4,444 foreign-key violations; FK enforcement is disabled | Original DB read-only check; high | L | `app/db.py:28`; `app/models/election.py:926` |
| A06 | P1 | Delayed country responses can paint a country that was already left | Malta -> Vietnam reproduced; high | M | `app/static/js/map_app.js:15568,34990` |
| A07 | P1 | Older responses for the same selected race can replace newer results | Deferred-response reproduction; high | S | `app/static/js/map_app.js:32315` |
| A08 | P1 | Broadcast URL navigation loses display fullscreen despite saved intent | Two-context Edge reproduction; high | M | `app/static/js/remote_sync.js:1031,1050,168` |
| A09 | P1 | Federal live-results WebSocket has no reconnect/resynchronization lifecycle | Source-confirmed; high | S | `app/static/js/map_app.js:35716,35779` |
| A10 | P1 | International live result caches can remain stale indefinitely in a tab | Source-confirmed; high | M | `app/main.py:285`; `app/static/js/map_app.js:21394,23365,26639` |
| A11 | P1 | Large House maps repeat multi-megabyte geometry transfer/serialization | Measured CA/TX latency and payloads; high | M | `app/api/routes_map.py:2355`; `app/static/js/map_app.js:33774` |
| A12 | P1 | Whole-DOM broadcast snapshots amplify map rendering and network work | Measured raw snapshots; high | M-L | `app/static/js/remote_sync.js:635,650,673,704` |
| A13 | P1 | Pen redraw republishes the entire drawing on every update | Synthetic benchmark + source; high | M | `app/static/js/map_app.js:1367`; `app/static/js/remote_sync.js:771,781` |
| A14 | P1 | Installed dependencies match published security advisories | OSV version matches; high for versions, variable reachability | M | `requirements.txt:1`; installed environment, details below |
| A15 | P2 | Mirrored display controls remain inert after broadcasting is paused | Back-button reproduction; high | M | `app/static/js/remote_sync.js:704,719`; pause path around `:438` |
| A16 | P2 | Task cancellation does not wait for underlying `to_thread` work | Cancellation-primitive reproduction; high; overlap impact conditional | M | `app/main.py:255`; threaded country updater loops |
| A17 | P2 | Optional boot CLI can abort startup and launches an unrestricted external AI process | Source-confirmed failure/behavior; high | S | `app/services/boot_check.py:49,60,79`; `app/main.py:79` |
| A18 | P2 | Background race polling inherits fixed 2026 scope; 2027 races are excluded | Source-confirmed; high; future live impact | M | `app/db.py:41,58`; `app/services/live_updater.py:489,713` |
| A19 | P2 | SQLite rollback-journal mode plus many writers risks contention | Settings measured; contention not load-tested | M | `app/db.py:28`; `app/main.py:227` |
| A20 | P2 | Large caches have uneven bounds, freshness, invalidation, and single-flight behavior | Source-confirmed; leak not proven | M | `map_app.js:1685,1699,1744`; `state_legislative.js:53`; `routes_map.py:337` |
| A21 | P2 | Large eager frontend and country requests increase startup work | Resource inventory measured; high | M | `app/static/js/map_app.js:35904`; `app/templates/map.html:15,971` |
| A22 | P2 | Startup additive schema changes are not a migration/constraint strategy | Source-confirmed; high | M | `app/db.py:74,103,107` |
| A23 | P2 | Per-file atomic writes do not provide atomic multi-file election generations | Source-confirmed risk; mixed read not reproduced | M | `ingestion/atomic_write.py:34`; `ingestion/build_vietnam_results.py:153`; `build_morocco_election_results.py:416` |
| A24 | P2 | Election-year header accepts out-of-range integers and returns a server error | `99999999` reproduced; high | XS-S | `app/db.py:45,63` |
| A25 | P2 | Runtime map assets are ignored/untracked; clean-checkout release is not reproducible | Git inventory confirmed; high | M | `.gitignore:5`; `app/static/data/`; deployment files |
| A26 | P2 | Secret backup filename is outside the Git ignore policy | Ignore check confirmed; exposure not observed | XS | `.gitignore:10`; `.env.neon.bak` |
| A27 | P2 | Map bootstrap depends on an external, floating D3 major URL without integrity | Source-confirmed availability/supply-chain risk | S | `app/templates/map.html:15`; `app/templates/base.html:7` |
| A28 | P2 | Clip/sliver area comparisons use geographic-coordinate areas | Test warning + source; accuracy impact unverified | S | `app/geo/load_boundaries.py:1080` |
| A29 | P3 | Rhode Island refinement script references unimported `shapely` | Six F821 diagnostics; high | XS | `ingestion/refine_ri_coastline_noaa.py:163,192,203,242,325,326` |
| A30 | P2 | Vietnam has a frontend clock but no backend country-headline mapping | Source-confirmed omission; high | XS | `app/static/js/ticker.js:52`; `app/services/ticker_service.py:415,435` |
| A31 | P2 | Giant shared modules, duplicated country lifecycles, and weak browser-path coverage increase regression risk | Structural evidence; high | L, incremental | `map_app.js`, `routes_map.py`, `results_provider.py`, `tests/` |
| A32 | P2 | Job health, readiness, and process-local room ownership limit reliability/scaling | Source-confirmed; exact production topology unverified | M | `app/main.py:227,257`; `app/api/routes_live.py:63`; `routes_remote.py:38`; `fly.toml:21` |
| A33 | P3 | Long-lived provider HTTP clients lack explicit shutdown closure | Source-confirmed; long-run leak not measured | S | `app/services/results_provider.py:185,510`; `app/main.py:255` |

## 4. Findings, causes, and recommended remedies

### A01: Broadcast authorization and HTML trust

`RoomManager.join` accepts a role supplied in the URL. Anyone who can reach the service can list active display rooms and connect as a controller. No authenticated pairing, ownership proof, Origin check, message schema, application-level rate limit, or room/member quota protects the relay. Role filtering alone does not authenticate the role.

A display in an ephemeral audit room received a DOM-sync message from a client with Origin `https://untrusted.invalid`. An image error handler in the supplied HTML set a harmless JavaScript marker in the display page. This confirms script execution in the application's browser origin, **not operating-system code execution**. It was tested only on the isolated localhost audit server. The desktop launcher binds to all interfaces and the Fly configuration provides HTTP hosting, so reachability must be treated explicitly; this is not automatically safe merely because a room code is short-lived.

Require authenticated pairing and room membership, restrict accepted origins and same-origin navigation destinations, validate message types/fields and allowed DOM targets, and prevent arbitrary HTML event handlers/unsafe URLs from being accepted. Add quotas, bounded message sizes, per-client queues, and rate limits compatible with legitimate existing payload sizes. A strict CSP needs a deliberate migration because the current UI uses inline handlers; do not deploy a policy that silently breaks controls. Deploy protocol/security changes to both ends together with an explicitly approved compatibility strategy.

### A02-A04: Deterministic failures before or during election-night use

- **A02:** `run_full_status_reconciliation_sweep` uses `Office.type` but does not import `Office`. Calling it against the temporary real-data copy immediately raised `NameError: name 'Office' is not defined`. `_startup_catchup_sweep` awaits this before general-candidate derivation, so the failure also prevents that second catch-up. The web server may still start because the task is backgrounded. Add the missing import and a full sweep regression test, including the chained startup path and exception visibility.
- **A03:** `_result_items` builds `latest` but then accesses `latest_by_candidate.keys()`, which does not exist. A fixture race inside the live window with a valid snapshot reproduced the NameError. Ordinary headline tests do not reach it. Use the actual selected candidate IDs and test live, called, empty, and multi-candidate races through the ticker endpoint.
- **A04:** Docker copies `app/` and seed data, but not `ingestion/`; `.dockerignore` explicitly excludes the latter. Modules imported by `app.main` import ingestion builders at module scope. Simulating that package's absence caused `import app.main` to fail with `ModuleNotFoundError`. The image was not actually built during this audit. Package the real runtime import graph and prove container startup in an image-based smoke test; do not merely suppress failed imports and leave refreshers disabled.

### A05, A19, A22: Database integrity and schema lifecycle

The original local SQLite file was checked through a read-only connection. It has the same 4,444 violations as the test copy; tests did not create them. Counts below are **constraint violations, not necessarily distinct rows**:

| Referencing table / column | Missing referenced table / column | Violations |
|---|---|---:|
| `result_snapshots.county_fips` | `counties.fips` | 4,301 |
| `margin_scenario_county_detail.county_fips` | `counties.fips` | 80 |
| `poll_responses.candidate_id` | `candidates.id` | 34 |
| `poll_responses.poll_id` | `polls.id` | 26 |
| `fec_candidate_mappings.candidate_id` | `candidates.id` | 3 |

These counts describe the local database file, not an independently queried production PostgreSQL database. Missing locality rows may involve historical or replaced geography. **Do not delete results or invent parent records to make the check pass.** Back up first, classify each provenance/ID mismatch, preserve historical boundary versions where necessary, and propose reversible mappings or archival treatment for owner review. Only then enforce constraints on every SQLite connection and repair parent/child update ordering. A successful foreign-key check must not be achieved by throwing data away.

`journal_mode=delete` and multiple independent writers create a conditional contention risk; the audit did not measure concurrent production write contention. Evaluate WAL on a representative copy, including backup behavior, checkpoint costs, reader latency, and writer error rates. Do not assume WAL permits unlimited writers. PostgreSQL deployments require their own query/pool/transaction measurements.

`_ensure_columns` adds selected columns but does not provide versioned migrations, backfills, index/constraint reconciliation, or consistent server-default semantics. A newly required field with a Python default can still be added as a nullable database column without backfilling old rows. Introduce versioned migrations incrementally and test upgrades from actual old-schema copies; retain a rollback/restore procedure.

### A06-A07: Navigation races and result ordering

**Country overlap reproduction:** delay `malta_districts.geojson`, open Malta's election, return to the world, then open Vietnam's election. Release the delayed response. The active country remained `vietnam`, but both the Vietnam layer and the Malta layer were visible, with 13 Malta paths. The late office handler/render work has no common navigation-generation guard. This is a confirmed code cause for overlapping maps; it does not establish that every reported overlap has the same cause.

Use one shared navigation/render generation, capture it before asynchronous work, and check it before every DOM/layer/state write. Abort superseded fetches where useful, but retain generation checks because aborts alone cannot undo completed callbacks. Reuse the existing legislative generation approach rather than adding styling or redesigning controls. Extend protections to animation completion callbacks, nested detail views, and world/year changes.

**Same-race ordering reproduction:** invoke the existing `fetchRaceResults` twice for the same state/race. Resolve revision 2 first and revision 1 last. The function rendered `[2, 1]`, leaving revision 1 on screen. Its ID check protects against changing races, not against out-of-order responses for the same race. WebSocket-triggered refresh coalescing reduces some overlap but does not solve all overlapping callers. Add per-request sequencing or authoritative server revision ordering, preserving legitimate official corrections rather than assuming all vote totals must increase.

### A08, A15: Broadcast navigation and recovery of local control

In two separate Edge contexts, the display was placed in fullscreen and the controller followed the real world -> U.S. -> Maryland path. The display navigated to `/state/24` and ended with `fullscreen=false`, while its saved fullscreen preference remained `"1"`. The `navigate` handler sets `window.location.href`. Re-requesting fullscreen after a page load is constrained by browser user-activation rules; a saved flag does not guarantee restoration.

Keep map navigation inside the existing display document whenever possible. Extend or reuse the app's own routing/state transition functions, preserve the fullscreen element and pen canvas, and define a controlled fallback for genuinely different pages such as polling views. Test the actual laptop/tablet/browser combination; browser behavior is not uniform. Avoid speculative repeated fullscreen calls as the primary fix.

DOM-sync also replaces interactive descendants through `innerHTML`, discarding their listeners and leaving D3/global references pointed at detached objects. This can be acceptable only for a strictly passive display. In the audit, pausing broadcast and clicking the visible Back button left the Vietnam election view unchanged. Define the expected paused-display behavior and restore functional local controls/state without an unrequested visual reset. Delegated handlers alone are insufficient if the app model and SVG references still describe a different screen.

### A09-A10: Freshness and reconnect behavior

The federal `/ws/live` client is constructed once and has an `onmessage` handler, but no close/error reconnect lifecycle. A dropped connection or server restart therefore leaves that tab without future live pushes until another action/reload restores it. The separate broadcast socket's heartbeat/reconnect code does not repair this socket. Add reconnect with capped backoff/jitter, heartbeat or liveness handling, and an authoritative selected-view refresh on reconnect. Reconnection must not duplicate listeners, replay stale animations, or refetch every race.

For international live data, functions such as `fetchSwedenResults`, `fetchMoroccoResults`, and `fetchIsraelResults` return their first in-memory result indefinitely. Static serving also sets a blanket one-hour freshness cache, and template versions are captured when the page loads. Background builders can publish a new file while an open tab keeps old results. Geometry and certified historical results can remain long-lived; changing results, candidates, polls, and reporting metadata need explicit freshness policies, version checks, and active-view invalidation. No continuously refreshed international source was altered during the audit; this finding follows the actual cache code paths.

### A11-A13, A20-A21: Performance and resource use

House responses combine mostly static, large district geometry with small changing status fields. California and Texas still send 8.6 MB of decoded data for district-list refreshes, even though geometry has already been cached internally. Reuse the legislative geometry/status split, HTTP validators, prepared geometry, and in-flight deduplication. Preserve the combined endpoints for existing consumers. Benchmark coordinate simplification/rounding against current boundaries and geographic fidelity before approving any additional reduction.

`broadcastDomSync` clones/serializes all configured regions before comparing against last-sent strings. A no-change comparison can therefore avoid transmission while still paying for a full map clone/serialization. Changed map snapshots replace the full subtree on the display. The measured multi-megabyte messages and long browser tasks justify dirty-region tracking, stable SVG identity, coalesced updates, and a longer-term state/geometry-reference protocol. Do not send one update per SVG path or force full page reloads as an optimization.

`redrawPenCanvas` repaints all retained points, and its broadcast wrapper sends every stroke/point on each redraw. Drawing more points increases both repaint and serialization work; repeatedly appending points yields cumulative superlinear work. Use frame-coalesced drawing, incremental append operations, explicit stroke IDs/revisions, periodic checkpoints, reconnect full snapshots, and bounded queues. Point simplification needs visual acceptance tests and must preserve erasing, colors, alignment, and resize behavior.

Several client caches retain dynamic data or whole geography without consistent eviction. `slegDone` retains expired entries unless those keys are requested again; other geography/race/demographic caches can grow with exploration. The short browser run did not demonstrate a continuing leak. Introduce bounds and invalidation only after measuring intended working sets. Preserve useful geometry caches, prepared clips, and pending-promise deduplication already present.

The 1.85 MB map script is loaded for every map. The initial resource trace also fetched multiple countries' results and Australian district geometry before any country was entered, plus U.S. state geometry while on the world map. Some small result summaries legitimately determine world colors; wholesale removal would change behavior. Defer heavy detail geometry, retain lightweight world summaries, and split code incrementally without changing the established appearance.

### A14: Installed dependency advisories and reproducible versions

The following are OSV matches for installed package versions, checked on the audit date. Advisory severity is not a statement that each affected feature is reachable from a public application request. Duplicate GHSA/PYSEC aliases must not be counted as separate vulnerabilities.

| Installed package | Representative verified advisory / condition | Advisory fixed version to evaluate |
|---|---|---|
| `certifi 2026.7.22` | [GHSA-6q48-6c7w-9gw2](https://osv.dev/vulnerability/GHSA-6q48-6c7w-9gw2): compromised intermediate CA keys associated with bundled emSign roots; OSV critical | `2026.10.19` |
| `pillow 12.3.0` | [GHSA-8g5g-8vmr-9782](https://osv.dev/vulnerability/GHSA-8g5g-8vmr-9782): JPEG decoder heap overflow; additional image-processing advisories also matched | `13.0.0` for the matched image issues |
| `urllib3 2.7.0` | [GHSA-8988-9cw3-xx77](https://osv.dev/vulnerability/GHSA-8988-9cw3-xx77): HTTPS proxy TLS configuration; additional streaming/decompression advisories matched | `2.8.0` |
| `cryptography 49.0.0` | [GHSA-g6cj-pr64-35w5](https://osv.dev/vulnerability/GHSA-g6cj-pr64-35w5): PKCS#7 decryption oracle; no project use of that operation was established | `50.0.0` |
| `pypdf 6.14.2` | Multiple resource-exhaustion advisories, including [GHSA-php9-fj8v-98fj](https://osv.dev/vulnerability/GHSA-php9-fj8v-98fj); no direct application/ingestion import found | `6.19.0` covers the matched fixed-version ranges |
| `pip 26.1.2` | [GHSA-qwm4-qh6w-59xr](https://osv.dev/vulnerability/GHSA-qwm4-qh6w-59xr); development/install tooling rather than an app endpoint | `26.2` |

Recheck the full affected ranges, release availability, platform wheels, and dependency constraints when implementing; these are candidate security update targets, not an instruction to force-install incompatible majors. Requests is used throughout ingestion/providers, and Pillow is imported by image-processing builders, making transport/image dependencies relevant. This audit did not demonstrate exploitation of these library issues. `pypdf` and some other installed tooling may not belong in a clean runtime environment at all.

The requirements file uses lower bounds without a reproducible constraints/lock file. For example installed FastAPI 0.139.2, SQLAlchemy 2.0.51, Shapely 2.1.2, and Playwright 1.61.0 differed from PyPI metadata reporting 0.157.0, 2.1.6, 2.2.0, and 1.64.0 respectively. Being behind latest is not itself a vulnerability. Pin a tested compatible dependency set and separate runtime, ingestion, and development/test extras. Reference sources: [OSV query API](https://api.osv.dev/v1/querybatch) and [PyPI metadata API](https://pypi.org/pypi/fastapi/json).

### A16-A18, A32-A33: Background work and resource ownership

Cancelling an asyncio task awaiting `to_thread` does not stop the running worker. In the contained probe, cancel/gather returned in 0.13 ms while the worker was unfinished; it completed later. Thus the comment in `main.py` overstates what gathering cancelled tasks guarantees. Whether this causes actual overlapping writes depends on Uvicorn/process/executor shutdown outside the lifespan; no production overlap or resulting corruption was demonstrated. Track in-flight workers, use cooperative stop/timeout boundaries where possible, and explicitly define when writes are allowed to finish. Test repeated startup/shutdown with slow injected workers.

The optional boot checker writes a cooldown marker before `Popen`, inherits the environment, and launches `claude -p --dangerously-skip-permissions`. Spawn errors are not isolated from startup. The subprocess may continue independently and can act on the repository according to its prompt. Do not change this owner's automation policy without approval. Make execution an explicit configurable operational choice, fail gracefully if unavailable, record start/success/failure separately, and avoid treating a failed launch as a successful 20-hour check.

The global SQLAlchemy race filter defaults to 2026-and-earlier. Background sessions created in `live_updater.run_forever` do not choose 2027, even though six 2027 races exist in the local snapshot. A future 2027 cycle is therefore not automatically polled by that default path. Define explicit per-cycle worker scope with frozen-clock tests; do not remove frontend year isolation or indiscriminately poll every historical race.

Background tasks need visible last-start/last-success/error/duration/in-flight state. Provider live-status metrics already exist, but they do not establish that every background builder or startup sweep is healthy. The A02 failure illustrates why waiting until shutdown to inspect task exceptions is inadequate. Add health/readiness signals that separate HTTP availability, source freshness, usable last-good data, and worker failure. Never label missing/old data as live or final merely because a task ran.

Rooms, live socket lists, caches, and scheduler tasks are per-process. Adding Uvicorn workers or machines without a room broker and refresh-leader strategy can fragment pairing and duplicate scraping/writes. Fly's scale-to-zero also suspends refresh work while no instance is running; the configuration acknowledges this. Do not increase worker count as a quick performance fix. Establish the intended single-process deployment contract first, or approve a separate scaling design.

Several providers lazily retain their own `httpx.AsyncClient` instances. Reuse is good for pooling, but ownership/`aclose` at shutdown is missing for these factories. Add a close protocol/context manager and close only clients owned by the provider, not injected test/shared clients. No long-running socket leak was measured.

### A23-A31: Publication, validation, delivery, and maintenance

**Multi-file publication:** atomic JSON replacement correctly prevents torn reads of an individual file. It does not prevent a request from combining old geometry with new results while a builder publishes several files in sequence. Build/validate a complete generation before activating it through one manifest/version pointer; retain the prior generation for rollback. Do not conflate per-file atomicity with transactionality. Blocking file operations flagged inside asynchronous builders should be assessed by actual size/cadence and moved off the event loop when material; the 13 lint diagnostics alone do not quantify stalls.

**Input validation:** `X-Election-Year: 99999999` caused `ValueError: year 99999999 is out of range` instead of a controlled client response. Validate supported years before constructing date bounds and before opening work that needs cleanup. Audit state/race/county relationship checks consistently too: `county_detail` at `routes_map.py:4373` accepts a state path parameter without checking the selected race belongs to that state. That association gap was source-inspected, not exercised as a separate HTTP reproduction.

**Release artifacts:** 565 files / 123,031,034 bytes were present under `app/static/data`, with zero tracked files there. The broad `data/` ignore pattern matches that directory. Largest assets included Sweden precinct geometry (13.38 MB), precinct results (9.60 MB), and detailed world geometry (4.73 MB). Existing workspace Docker builds can see local files, but a clean Git checkout cannot recreate this working application without a data artifact/build process. Define which source metadata/builders and which versioned/licensed artifacts are delivered. Add a fresh-checkout/image test rather than blindly committing all generated files, databases, or logs.

**Secrets:** `.env` is ignored and no `.env*` files were tracked, but `.env.neon.bak` was not ignored. Its values were not printed or included in this report; an actual credential leak was not established. Ignore appropriate secret backup patterns, provide a value-free example configuration, and add staged/history secret scanning. Rotate credentials only if an actual exposure is found. Docker's `.env.*` exclusion already helps protect the image and should be retained.

**External assets:** D3 is loaded synchronously from `https://unpkg.com/d3@7/dist/d3.js` without an integrity hash. CDN failure can prevent map bootstrap; a moving major-version URL also weakens reproducibility. Vendor or pin the exact tested build with integrity/offline behavior, preserving the UI. Google Fonts is another external request, but a font outage has a different impact from losing the renderer.

**Geography:** `_drop_clip_sliver_rows` computes `.area` in geographic CRS, producing warnings in four tests. Areas in square degrees are not physical areas; the effect depends on the relative filter and latitude. No incorrect displayed boundary was established by this warning alone. Evaluate an appropriate projected/geodesic area calculation against the existing reference county lists, islands, and district coverage before changing it.

**Localized maintenance defects:** the Rhode Island refinement script references `shapely` six times without importing that module. Do not execute the destructive/refinement pipeline merely to reproduce a static NameError. Add an import/unit smoke check. Vietnam's new clock key is missing from `COUNTRY_SCOPE_NAMES`; the backend returns no country headlines for that key even if suitable headlines are loaded. Add the mapping and a fixture-backed endpoint test, without fabricating news.

**Maintainability:** country renderers repeat entry/exit cleanup, fetch caching, nested navigation, and result HTML across a very large global script. A06 is a concrete consequence of inconsistent cleanup. Backend routing mixes GIS, results, polling, fundraising, and presentation. Incremental modules with explicit lifecycle/data contracts can reduce risk, but a wholesale framework/UI rewrite is not justified by this audit. Preserve the Japan/Denmark result formatting and existing country-specific electoral distinctions. Test coverage must include real browser behavior and full startup paths, not only source-string assertions and data fixtures.

Additional query concern to validate before optimizing: result consumers such as `_result_items` and `county_detail` load all matching historical snapshots and reduce them in Python. The existing composite `(race_id, county_fips)` index is valuable; a new index alone will not eliminate transferring complete history. Measure row counts/EXPLAIN and consider an authoritative current-snapshot read model while retaining historical records and the existing finality/RCV rules. No new query-speed result or database index benefit is claimed here.

## 5. Staged implementation plan -- approval required

The following are proposed changes and targets, not work already implemented. Each stage should be a small PR or a sequence of narrowly scoped commits. Preserve screenshots, public response shapes, sourced data semantics, year isolation, and a rollback point. Avoid bundling dependency upgrades, database repair, and renderer refactoring in one release.

### Stage 0: Freeze the baseline and add missing regression harnesses

Scope: document the chosen commit/snapshot, environment/lock metadata, data manifest versions, local/production database roles, and representative screenshots. Turn the A02/A03/A06/A07/A08/A15 audit reproductions into isolated regression tests. Add a two-browser broadcast harness, deferred-response controls, and temporary database fixtures. Keep browser tests separate from fast unit tests.

Baseline: 1,454 passing tests; deterministic audit reproductions outside that suite; no demonstrated long-run leak. Raw measurements are in this report. Existing tests depend in part on local seeded assets/database content.

Acceptance: repeatable fixture/seed instructions; tests cannot write the owner's database or application assets; baseline screenshots cover U.S. Senate/House, legislative chambers, Japan, Denmark, Vietnam, world years, pen tools, polling, and fullscreen/broadcast. Fault-injection tests initially demonstrate their documented failures. Record 30+ timing samples for any later p95 claim; do not infer tail latency from this audit's three warm samples.

Rollback: test/documentation-only stage. No runtime behavior changes.

### Stage 1: Repair small deterministic errors

Scope: A02 and A03 first, each with its own focused test and commit. Separately address A24's invalid-year handling, A29's missing module import, and A30's country ticker key. Keep public success responses unchanged; use an approved 400/422 response for invalid input.

Baseline: two reproduced NameErrors, out-of-range year server failure, source-confirmed localized omissions.

Acceptance: startup reconciliation and chained derivation complete on an isolated fixture; election-night ticker returns valid live/called results; invalid years fail gracefully; RI module import smoke passes without running its mutating pipeline; Vietnam headlines are correctly country-filtered. Full existing suite remains green. No cosmetic changes.

### Stage 2: Make the application package and start reproducibly

Scope: A04, A25, and the startup portion of A17/A32. Include required runtime ingestion modules or move only the needed functions into a packaged runtime module. Separate development tooling from runtime dependencies. Provide deterministic access to required data artifacts and licensing/source metadata. Make optional CLI boot work fail independently of HTTP startup, with the owner's automation policy explicitly approved.

Baseline: simulated container visibility fails on missing ingestion; zero map-data files tracked; import approximately 4.5-5.2 seconds, full readiness not measured.

Acceptance: build from a clean checkout and approved artifacts, then boot the actual image with a temporary volume and background network jobs stubbed/controlled; all imports work, `/` returns 200, health exposes worker state, and missing optional CLI cannot prevent startup. Test restart and interrupted initial seeding. Establish measured readiness with/without a warm database; propose a target only after observing the real deployment. Never launch an unrestricted AI CLI during CI.

Rollback: retain the previous image/data generation and volume backup; do not overwrite the live DB with a baked seed on redeploy.

### Stage 3: Close the broadcast security boundary

Scope: A01, plus secret-handling A26 and bounded transport foundations for A12/A13. Implement approved pairing/session authentication, room ownership/role authorization, Origin policy, same-origin path validation, typed messages, allowed region IDs, safe rendering, and quotas. Preserve the one-button pairing UX unless the owner approves a visible change. Security semantics for anonymous clients will necessarily change; agree on server/client migration before enabling enforcement.

Baseline: an unauthenticated unrelated-Origin controller executed a harmless HTML handler in the isolated display; room discovery was unauthenticated.

Acceptance: automated tests reject unauthorized joining, room discovery, role spoofing, cross-origin control, unsafe HTML/event handlers, invalid DOM targets, external/script navigation, and oversized/flooded input. Legitimate tablet pairing, reconnect, pen drawing, and current large-map snapshots still work. Choose frame limits from measured legitimate traffic; a blanket sub-megabyte limit would break current snapshots. No credentials appear in logs/reports. No separate public exposure or remote production attack is needed to test this.

Rollback: configuration-gated rollout with a documented client migration; any temporary legacy mode must be explicitly approved and restricted to its intended trusted boundary, not silently left publicly accessible.

### Stage 4: Triage and repair database integrity without losing data

Scope: A05, then safe connection/migration changes from A19/A22. Back up and validate restoration first. Produce a row-level provenance classification privately, including historical locality changes. Prepare reversible mappings or archival schema changes. Do not auto-delete orphans or create fictional county/candidate rows.

Baseline: original local file has 4,444 FK violations, enforcement off; 148,959 snapshots. Production database condition is unmeasured.

Acceptance: owner approves the proposed data treatment before mutation; reference counts/totals and historical election outputs reconcile before/after; every changed row has an audit trail; FK checks pass under the approved historical schema or unresolved cases remain explicitly quarantined/reported. Every new SQLite connection enforces the approved constraints. Upgrade/rollback tests cover old-schema copies. Separately benchmark WAL/checkpoints/concurrent writers before adopting it.

Rollback: tested database restore and reversible migration/mapping scripts. Keep original results/provenance intact throughout.

### Stage 5: Make navigation and result application race-safe

Scope: A06/A07 and relevant A20 lifecycle gaps. Centralize navigation generations, cancellation ownership, animation completion guards, and per-race response ordering. Apply one reference path at a time rather than rewriting every renderer simultaneously.

Baseline: delayed Malta renders 13 paths over active Vietnam; same-race deferred callbacks render revisions `[2,1]`.

Acceptance: deterministic tests delay/reorder country geometry, national results, detail results, and animations across country/world/year/back changes. Exactly the intended layer remains visible; older same-race requests cannot replace newer revisions; legitimate official corrections/finality changes are retained. Run 100 navigation cycles with stable DOM/listener counts after expected caches warm. Japan/Denmark/Vietnam screenshots and control placement remain unchanged.

Rollback: narrow country-by-country commits using the original data/renderer contracts.

### Stage 6: Preserve fullscreen and restore usable broadcast/local state

Scope: A08/A15. Introduce in-document map navigation on the display through the existing application state transitions. Keep one authoritative map/SVG lifecycle and pen canvas. Define behavior on pause/resume and on navigation to non-map pages; rebuild event/state bindings only through a tested lifecycle.

Baseline: actual broadcast world -> U.S. -> Maryland ended fullscreen=false, desired=1; paused mirrored Back button was inert.

Acceptance: two-device/browser tests cover world, country, state, district, race, polling navigation, resize, refresh, pause/resume, reconnect, and explicit fullscreen off from either end. At least 100 map navigations preserve fullscreen when desired without relying on a new user gesture. Explicit off remains off. After pausing, local controls operate on the displayed view. Pen marks survive the intended resize/navigation rules. Validate on the owner's actual laptop/tablet browsers, not only desktop Edge.

Rollback: keep the old protocol handler behind a controlled compatibility boundary; do not use full reloads as the successful-path fix for map navigation.

### Stage 7: Restore freshness and reconnect guarantees

Scope: A09/A10/A18 and cache-policy parts of A20. Give `/ws/live` bounded reconnect/resync behavior. Separate immutable geometry from changing election data; add explicit result generation/ETag/TTL handling, active-view refresh, source timestamps, and last-good/error states. Declare background cycle/year eligibility explicitly.

Baseline: no federal live-socket reconnect path; session-long international result caches and blanket static max-age=3600; background race scope defaults to 2026.

Acceptance: disconnect/restart the test server during a selected race, then verify automatic reconnection and authoritative recovery without clicking/reloading. Simulate a new international file generation while a tab stays open; the active view updates within the declared cadence, with an initial proposed target of <=30 seconds for active live results. Certified/static geometry must not redownload every poll. Failed fetches preserve clearly marked last-good data and retry. Tests freeze both 2026 and 2027 clocks and prove cycle isolation and appropriate worker eligibility.

Rollback: retain last-good data/manifest generations and preserve existing response schemas. TTL/cadence values remain configurable by source; do not promise faster updates than a source publishes.

### Stage 8: Reduce DOM/pen replication and isolate slow clients

Scope: A12/A13 and transport portions of A01/A32. Start with dirty-region tracking and trailing-edge coalescing; avoid serializing untouched maps. Add per-peer bounded queues/deadlines so one slow WebSocket does not stall every room recipient or the live results poller (`routes_remote.py:54`, `routes_live.py:28`). Track `bufferedAmount`/queue age, prioritize control messages, and coalesce superseded visual updates. Then introduce versioned stroke append/erase/checkpoint operations and optional map-state/geometry references.

Baseline: roughly 2.4 MB raw DOM snapshots; 100 synthetic redraws sent 100 complete pen messages totaling 2.21 MB. Sequential awaited sends exist; slow-peer blocking is a source-confirmed risk, not a measured multi-client outage.

Acceptance: repeat the same drawing fixture with at least 80% less serialized application payload while preserving exact stroke behavior; no more than one pen publication per animation frame, with an explicit final flush. An unchanged map must not be cloned/serialized because only the topbar changed. Reconnect produces a complete consistent snapshot. A deliberately non-reading client cannot delay healthy clients or polling beyond the approved send deadline; queue memory stays bounded. Validate over real tablet Wi-Fi/Tailscale and test portrait/landscape alignment. Retain the legacy message reader only under the approved compatibility policy; never silently discard required drawing updates.

Rollback: protocol-version feature flags and checkpoints; no pen data loss or forced styling changes.

### Stage 9: Split House geometry/status and optimize measured hotspots

Scope: A11, preserving the successful legislative split/prepared-clip approach. Add immutable, versioned district geometry and small dynamic status responses; keep the existing combined endpoint for compatibility. Cache prepared/encoded geometry and evaluate precompression. Investigate cold Texas preparation with a direct route profile. Only optimize snapshot queries after EXPLAIN/row-count evidence.

Baseline: CA 2.55 s first / 818 ms warm; TX 7.27 s first / 937 ms warm; about 8.6 MB decoded and 2.2-2.3 MB compressed per combined request. Maryland prepared clip 25 ms first / 17 ms warm versus 2.15 s without an artifact.

Acceptance targets, to verify on the same host/data: warmed House status API median <=200 ms; repeated navigation must not retransfer unchanged geometry; at least 50% lower warm CA/TX API-path latency than this baseline. Collect enough samples for any p95 conclusion and report browser paint separately. Combined endpoint content still reconciles with geometry+status for every tested district. Empty, special, at-large, split-timezone, redistricted, and 2027-shell cases remain correct. Boundary fidelity, IDs, cities, colors, tooltips, and sidebar structure remain unchanged unless a separately reviewed data correction is approved.

Rollback: existing combined endpoint remains available; prepared artifacts carry boundary/algorithm versions and can be reverted.

### Stage 10: Make background work observable and bounded

Scope: A16/A17/A19/A32/A33. Add task supervision, cancellation ownership, source-level fetch budgets/single-flight, owned HTTP-client cleanup, database transaction boundaries, and health state. Stagger expensive independent refreshes where measurement supports it. Keep each SQLAlchemy session's work serialized or give independent workers their own sessions. Evaluate bounded startup concurrency and worker leadership before any multi-process deployment.

Baseline: many tasks start independently; thread cancellation alone returned before its worker finished; no full-workload event-loop lag/CPU/network baseline was taken.

Acceptance: fault injection covers source timeout, malformed response, 429/backoff, database lock, interrupted publish, missing CLI, and delayed worker cancellation. Last-good data survives. Health identifies failed/stale jobs promptly, including the startup sweep. Repeated lifespan tests leave no unowned tasks/clients or unexpected post-shutdown writes. Record process CPU, resident memory, per-host request rate, event-loop lag, pool/thread occupancy, and lock errors over a representative sustained replay before setting numerical budgets. On the actual 512 MB deployment, measure resident headroom; do not use Windows private bytes as a container OOM conclusion.

Rollback: worker cadence/concurrency settings and the previous deployment image; no database engine migration is implied.

### Stage 11: Apply security dependency updates and lock the environment

This stage's security subset should run early, alongside Stages 1-3 after approval, rather than waiting for large data/refactor work.

Scope: A14 and relevant A27/A33. Create a clean tested runtime/ingestion/dev dependency graph, evaluate the advisory fixes, and lock exact compatible versions. Treat major-version upgrades separately from small security fixes. Avoid bringing unrelated installed tools into production merely because they exist in this local virtual environment. Pin/vendor the tested D3 asset with source/license metadata and offline behavior.

Baseline: six installed package names matched advisories; runtime reachability varies. `pip check` passes, but requirements use open-ended minimums and no reproducible lock.

Acceptance: a clean environment and container produce the same approved versions; no unreviewed high/critical applicable advisories remain in the deployed runtime, with documented applicability exceptions for any unresolved cases. Re-run tests, PDF/image parsing fixtures, GIS operations, ingestion builders, and browser screenshots. Test absent CDN access. No paid API dependency or new telemetry is introduced.

Rollback: previous lock/image, with security exceptions explicitly tracked; never restore exposed credentials as part of rollback.

### Stage 12: Publish coherent data and reduce frontend/module coupling

Scope: A20/A21/A23/A25/A31. First introduce versioned data generations with atomic manifest activation and last-good rollback. Then extract one country lifecycle/data interface and one backend concern at a time. Preserve existing renderer functions or compatibility adapters while moving implementation. Lazy-load heavy country geometry/code; retain the small data necessary to color the world correctly. Add bounded caches and immutable/mutable cache classes with tests.

Baseline: 36k-line global map script, eager multi-country requests, 565 untracked/ignored runtime assets, per-file rather than generation-wide atomic publication. Short navigation probe showed stable warmed listener counts; no unbounded leak was established.

Acceptance: mixed-generation reads are prevented under interrupted/concurrent refresh tests; the old generation stays usable after failure. A clean release contains all required sourced/licensed assets. No heavyweight country-detail geometry loads before it is needed. Repeated country/state/year/back transitions keep stable DOM/listener counts and bounded cache memory after warmup. Japan/Denmark/Vietnam results formatting, parliamentary nuances, APIs, URL behavior, and local/broadcast functionality are unchanged. Demonstrate a measured startup/main-thread improvement against an identical baseline rather than claiming a percentage from bundle size alone.

Rollback: one module/country per commit; prior data generation and compatibility facade retained. No wholesale SPA/framework/UI rewrite.

### Stage 13: Address GIS accuracy warnings and establish continuing quality gates

Scope: A28/A29/A31 and remaining static-analysis debt. Compare projected/geodesic sliver metrics against current reference outputs; repair verified imports/undefined names first. Create a minimal project-owned lint configuration and a documented baseline so inherited personal settings do not define CI accidentally. Triage warnings before enabling broad rule groups; do not autofix all 601 diagnostics during a performance repair.

Baseline: geographic-area warnings; eight undefined-name diagnostics, with two app failures confirmed; source/string and fixture tests missed browser ordering/broadcast behavior.

Acceptance: no unresolved F821 diagnostics in supported paths; lint has documented exceptions for valid framework patterns; GIS changes preserve real islands/coverage and pass county/district reference tests. CI includes fast tests, targeted browser races/broadcast tests, dependency scanning, clean-image smoke tests, and non-flaky performance budgets on a fixed runner. Correctness failures block release independently of speed. Keep long sustained-load/real-device checks separate when unsuitable for every PR.

Rollback: keep prior geographic artifacts/version and each lint/refactor change independently revertible.

## 6. Invariants and release gates

1. Preserve the current UI aesthetic, result row markup/classes, sidebar control placement, colors, maps, tooltips, cities, and keyboard/pointer behavior. Obtain approval for any visible design change.
2. Preserve public successful API response shapes and URL behavior. Additive endpoints are preferred; authentication/protocol changes need an explicit coordinated compatibility decision.
3. Preserve source provenance, historical results, finality/call-basis distinctions, ranked-choice/multi-member/party-list rules, and year isolation. Do not invent votes, turnout, district boundaries, candidates, news, or missing parent records.
4. Do not discard historical snapshots to improve query speed without a separate approved retention policy. An authoritative current read model can coexist with immutable history.
5. Use isolated fixtures and database copies for tests/profiling. No production scraping flood, volume reseed, credential exposure, autonomous CLI run, destructive data cleanup, or schema upgrade is authorized by this report.
6. Every implementation stage needs its focused regression tests, the existing suite, relevant screenshots/browser checks, before/after measurements where performance is claimed, and a reviewed rollback route.

Recommended sequence after approval: Stage 0; independent Stage 1 repairs; Stage 2 packaging; Stage 3 broadcast security; Stage 11 security dependency subset. Begin Stage 4's read-only data triage in parallel if practical. Then prioritize navigation/fullscreen/freshness and measured map/broadcast repairs (Stages 5-10), followed by coherent publication and gradual maintainability work (Stages 12-13). This is prioritization, not permission to run stages automatically.

## 7. What remains unmeasured or unproven

- Full production startup/readiness, including remote PostgreSQL wake-up, optional CLI behavior, and all refreshers running together.
- Linux/Fly resident memory/OOM behavior, production writer contention, sustained CPU load, event-loop lag, and slow-client isolation under multiple real devices.
- Real tablet rendering, browser-specific fullscreen rules, Wi-Fi/Tailscale latency/packet loss, and actual compressed WebSocket wire byte counts.
- Exhaustive validation of all election facts, geometry correctness, source licensing, and all scraping failure modes.
- Exploitability of every matched package advisory, native GDAL/GEOS/OS library advisories, and a complete penetration test.
- Long-running memory leakage. The short forced-GC probe does not establish one; caches and payload retention require sustained measurement.
- Actual mixed-file-generation reads or overlapping thread writes. These are architectural risks with demonstrated underlying mechanisms, not observed production corruption.
- Every possible race/state/county association inconsistency, provider coverage gap, source-rate-limit effect, or historical-snapshot query hotspot. These need targeted tests/profiles before implementation claims.

## 8. Reproduction and evidence notes

The test runner imported the app without entering lifespan, redirected `DATABASE_URL` to a SQLite backup created through a read-only source connection, redirected clip artifacts to temporary storage, disabled pytest cache, and blocked project-file writes while executing the suite. Simply running normal app startup would not provide the same audit isolation.

Useful commands/checks for the implementation agent, using an isolated environment and data copy:

```text
python -m pytest tests -q -p no:cacheprovider --durations=20
python -m ruff check app ingestion tests --no-cache --output-format json
node --check app/static/js/map_app.js
python -m pip check
SQLite read-only: PRAGMA foreign_key_check; PRAGMA journal_mode; PRAGMA foreign_keys;
```

The two NameErrors were reproduced through their actual functions with copied/fixture data. The request-order test evaluated the actual `fetchRaceResults` function with two deferred fetch responses. The country overlap test delayed a real static geometry request in the browser. Broadcast security/fullscreen/pause tests used separate browser contexts and temporary rooms on localhost port 8002. No security probe targeted the user's production host or another person's device.

Raw temporary artifacts include `pytest.xml`, `ruff.json`, installed/dependency metadata, API timing JSON, direct cProfile output, browser resource/heap/message measurements, and reproduction scripts. They were stored outside the project in:

`C:\Users\Micha\AppData\Local\Temp\election_terminal_audit_8wie14fh`

This report includes the material results and does not require those temporary files to understand the findings; the directory may be cleaned by the OS. Audit preview processes are stopped at completion. Application source hashes are checked again before delivery.

**Approval checkpoint:** No fixes in this plan have been implemented. Review the priorities and approve specific stages before application code, dependencies, configuration, schema, or election data are changed.
