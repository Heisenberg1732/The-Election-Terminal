# Election data and municipality loading — November 10, 2026

Implemented faster election selection and an animated county/municipality handoff while retaining the existing visual design and sourced vote data. This is separate from the earlier map-shell performance work: candidate rows, vote counts and subdivision results must actually load, not merely the outline.

## Changes

- Summary and subdivision reads now start in parallel. Primary/runoff colours are established before subdivision values are painted. Polls, fundraising and vote-history requests no longer precede the critical map/results work.
- The last valid summary and map can appear immediately on repeat selection while results refresh. Summary reuse for a recent selection is limited to one second; live refreshes always request fresh results. Only unfinished requests are deduplicated. Visible race choices are prefetched on idle, hover and keyboard focus.
- County and municipality APIs accept optional `include_geometry=false`, retaining their original full GeoJSON responses by default. The client combines current vote properties with cached, content-addressed boundaries by exact geographic ID, falling back to the original endpoint on a missing asset or mismatch. No candidate counts or calls are baked into boundary assets.
- Prepared municipality geometry covers all installed subdivision-enabled states and clipped House-district files: Arkansas, Illinois, Michigan, New Jersey, New York and Pennsylvania. Empty/unreported municipalities remain unreported. Treemap population/vote weighting and coverage/source labels continue to come from the existing data API.
- Municipality values/geometry are prefetched for the selected contest, and separate county/municipality projection caches avoid repeated fitting. The existing navigation animation now also covers the subdivision toggle, including rapid reversals.
- County and municipality layers now use a shared geographic projection for each state/district and viewport. Switching retains the existing pan/zoom and uses a stationary crossfade. The subdivision control wraps within its sidebar, with a separate label row; coverage text can wrap without causing horizontal scrolling. Browser checks cover state and House-district switching at laptop and tablet viewport widths.
- State entry clears the previous state's race list immediately. Detached/stale rows cannot open a race in another state. Result APIs also reject a race whose state does not match the URL. Late race and subdivision replies are prevented from overwriting the current view.
- Municipal latest-batch selection now selects the current source batch in SQL instead of materializing all history. It retains timestamp/source coherence, candidate deduplication and downward corrections.
- Snapshot selection reuses a bounded set of parameterized SQL statements. It caches no rows or vote totals: every execution still sees new batches and corrections. Legislative detail views use the existing indexed selection rather than loading all historical snapshots.
- Large U.S. feed JSON is decoded by one reusable local subprocess instead of holding the web server's interpreter lock. IPC carries JSON-derived primitives only; source validation still runs in the original provider. Small responses keep their original decoder. The worker uses no network service, API account or added runtime dependency, and exits when the parent pipe closes. Source normalization and Indiana legislative parsing are moved off the async HTTP loop.
- Expired secondary-feed payloads are released without changing their existing freshness lifetime or request cadence. Civic state-summary caching omits unused `region_results`; independently validated local returns remain in the local-detail path. Coverage metadata is derived once per loaded registry rather than rescanned for every race.
- Each county response now reads statewide authority once and shares those rows across finality and votes-left calculations. Completed counts skip unnecessary historical-weight work. Historical weights are aggregated in SQL for the same latest matched year and contests, preserving null handling and fresh corrections. Portrait version checks are shared within each county/municipality response and remain fresh on the next request.
- Current election values receive high fetch priority. Old optional overlay/polling/finance requests are canceled when selecting a new race, and late polling/finance replies cannot paint over another race or year. Before any contest is selected, municipality prefetch warms boundaries only, avoiding an unnecessary values query.

## Verification

The latest source/API regression selection passed **197 tests**. Additional targeted tests passed for property-only/full-response equality, state ownership, municipal source-batch coherence, fresh SQL corrections across different race IDs, decoder isolation, exact large integers/Unicode, concurrent IPC, process restart and cleanup. Ruff passed for the added/changed helper and test modules.

**Eleven targeted browser checks passed across the verification runs**, covering parallel result/map fetching, retaining colour ordering, stale state/race rows, delayed municipality replies, rapid reversal, primary colour changes, House navigation, prepared-asset fallback, zoom/projection preservation in state and House views, control sizing, and late polling/finance replies. The final focused browser module passed all six tests after the last changes. Michigan municipality screenshots were inspected with existing styling and partial-coverage labels intact.

After the final endpoint optimizations, another selection of **129 results, municipal and portrait tests passed**, including historical-weight equivalence/freshness and the single statewide read per county response. This overlaps the earlier regression selection and is not an additional unique-test count. Ruff passed for the changed test/helper modules.

The older `test_state_legislative.py` suite also produced five failures against the live database, including assertions expecting no sourced results or no called seats. These are not counted as passing checks; production results were not erased to satisfy pre-election expectations.

Measurements and scripts are under `output/audits/election_latency_2026-11-10/`. The probe clicks actual race rows and subdivision buttons, checks the painted race identity and candidate rows, and includes fill interpolation and subdivision-overlay completion in its latest form. Initial page startup and unrelated sidebar completion are outside those per-click measurements. All figures describe this laptop and test session, not a guarantee for every network, election or device.

Several early/stress runs still exceeded one second; raw traces are retained, including `traced.json`, `query_reuse.json`, `final_visual.json` and `isolated_decode.json`. Those exposed server contention from query construction, parsing and retained payloads and motivated the later fixes. The intermediate `solo.json` run measured 293 ms for Texas, 471 ms for Michigan, 816 ms for first municipality entry and 70–330 ms for repeats; it did not yet include waiting for all fill animations, so it must not be presented as the final acceptance result.

### Final deployed sample

`verified_final.json` records a fresh Chrome page against the normal server with its live collectors enabled. Server/source/geometry caches were already warm; these are not cold server-start measurements. Times include painting the correct results and waiting for fill interpolation and the subdivision transition to finish.

| Action | Time |
| --- | ---: |
| First Texas race selection | 528 ms |
| Texas race reselection | 178 ms |
| First Michigan race selection | 1,221 ms |
| First Michigan municipality switch | 686 ms |
| Return to counties | 272 ms |
| Return to municipalities | 281 ms |
| Michigan race reselection | 39 ms |

No browser errors were recorded. The sample includes 254 reporting Texas counties, 83 Michigan counties, and Michigan's 1,540 municipal boundaries with 197 sourced municipal results. Missing municipal data was not filled in.

**The one-second maximum is not consistently achieved.** Michigan's first race selection exceeded it in the final sample. Earlier live samples (`deployed_subdivision.json`, `final_results.json`, `final_priority.json`) also showed longer first-read stalls, including a 2,552 ms municipality switch before the last prefetch adjustment. Repeat selections and transitions are much faster, but a single good sample must not be treated as a universal latency guarantee.

Resource timings distinguish HTTP queue time from server-response time. Canceled requests can have zero request/response timestamps and negative derived queue durations; those entries are cancellation artifacts, not negative network latency. Absolute completed-action times above are unaffected.

Remaining work for a strict maximum: profile foreground snapshot queries and optional geographic work during an over-budget live request, then isolate or bound the measured contention without reducing source polling cadence. Separate API/collector processes or changes to SQLite journal/connection behavior need their own concurrent-read/write and recovery validation before deployment. No such database-mode change was made here.

## Maintenance

Rebuild prepared boundaries after installed geography changes:

`.venv/Scripts/python.exe -B -m ingestion.prepare_navigation_geometry`

The builder uses the installed database in read-only mode and existing municipal files. It now handles GeometryCollections in clipped municipalities. Reload the browser after rebuilding or deploying JavaScript changes.

Pre-edit copies are under `output/backups/election_latency_2026-11-10/`; the later zoom/control adjustment also has copies under `output/backups/subdivision_view_2026-11-10/`. Do not restore those directories wholesale over unrelated work. The main server retains its normal collectors; temporary audit servers are shut down after tests. The additional `app.services.feed_decoder` process is part of the deployed performance fix and should remain running with the server.
