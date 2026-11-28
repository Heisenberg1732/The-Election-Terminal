# House loading and Senate polling flags — November 2, 2026

Implemented the House-map performance changes and applied polling-supported Senate key-race flags. Existing styling and banner components are retained.

## House changes

- The district overview requests a display-only simplified geometry variant. Stored boundaries, county clipping, election results and the original API defaults are unchanged.
- Derived display geometry is cached in memory and on disk. The disk cache fingerprints the source geometry bytes, supports current and 2024 boundaries separately, and rebuilds if the source changes. Missing, unreadable or corrupt cache files fall back to generation.
- Caches were prebuilt for all 51 currently stored House jurisdictions and nine stored 2024 boundary sets. `python -m ingestion.prepare_house_overviews` can rebuild them without writing any DB rows.
- Late state, district and race-list responses cannot overwrite a different selected House view. Failed shared requests are retryable; the House overview shows a useful error if loading fails.
- Existing map transition styling, controls, district IDs and election behavior are preserved. The smaller paths reduce transfer, parsing and drawing work during navigation.

Measured direct endpoint calls on this machine, with disk caches prepared and a cold in-process geometry cache:

| State | Original geometry | Overview geometry | Original preparation | Overview preparation |
|---|---:|---:|---:|---:|
| Texas | 8,591,844 bytes | 694,785 bytes | 1.545 s | 0.083 s |
| California | 8,668,339 bytes | 773,052 bytes | 1.805 s | 0.073 s |
| New York | 922,094 bytes | 177,502 bytes | 0.226 s | 0.021 s |

These timings exclude HTTP transfer, sidebar loading and animation. They are not promises of total click-to-display latency. Geometry reductions are approximately 92%, 91% and 81%. Source changes or deletion of the disk cache require a one-time regeneration. Overview simplification is approximately 33 metres in latitude; district inspection/counting still uses the stored original boundaries.

[Measurements](output/audits/house_loading/geometry_benchmark.json), [browser checks](output/audits/house_loading/browser_check.json).

## Senate toss-ups

Used only the polling already in the database. Classification uses the existing weighted-average method, restricted to polls ending within 30 days of November 2, excluding future polls and withdrawn candidates. The top-two average gap must be at most 3 percentage points, with paired responses from at least two distinct named pollsters. Ranked-choice final-round averages are used when available. Candidates are ranked by polling share, independently of photo presentation order.

| State | Polling average gap | Paired polls / pollsters | Banner status |
|---|---:|---:|---|
| Alaska | 2.00 pp | 3 / 3 | Existing key flag retained |
| Iowa | 0.33 pp | 19 / 17 | Existing key flag retained |
| Louisiana | 0.00 pp | 2 / 2 | Added |
| Nebraska | 0.78 pp | 10 / 7 | Added |
| South Carolina | 0.54 pp | 9 / 8 | Added |

This is a polling competitiveness rule, not a win probability, a race call, or new external verification of the stored polls. Louisiana meets the minimum with only two polls. No recent/adequate polling means unclassified, not safe. Existing editorial key-race flags elsewhere are retained: a key race need not meet this narrower polling toss-up rule.

The flags are saved in the database and `ingestion/key_races.csv`. Source links and the full classification of all 35 loaded November Senate contests are in [the polling evidence](output/audits/senate_polling_key_races.json). Previous CSV/flags were saved under `output/audits/house_loading/`. No candidate, poll, vote or result records were changed.

To recompute with future stored polls, run `python -m ingestion.refresh_senate_key_races` to inspect the report, or add `--apply` to save qualifying additions. It does not fetch polls, schedule itself, or remove editorial flags. `--as-of` and `--election-date` explicitly control the date window and election being assessed.

## Verification and activation

103 focused tests passed, covering House API compatibility, stored/full geometry preservation, display-cache invalidation and fallback, polling thresholds and filtering, and actual Chrome navigation. Browser checks verified all 38 Texas districts, a delayed California response while New York was selected, and the visible existing yellow Louisiana Senate key-race banner. Static checks and JavaScript syntax checks passed.

Follow-up: the running server did not auto-reload Python changes, so the first optimization was not active there. It has now been restarted using the same workspace virtual environment, `.env` settings, listening address and port. The running OpenAPI schema and response sizes confirm the optimized backend is active. Refresh an already-open browser tab to pick up the current assets.

## Remaining status-request delay fixed

The first browser test still needed 2.630 seconds to prepare Texas's district view: its geometry request took 289 ms, while the small status request took 2,514 ms. A cold-process profile traced approximately 2.23 seconds to computing exact county/district timezone intersections across the state's 38 districts.

District timezone membership is now prepared in a batch and cached on disk by the source district boundaries, county boundaries/timezones, timezone configuration and overlap rule. Close times, live statuses and votes are still computed fresh. Current and 2024 boundaries use separate caches. Input changes invalidate the derived membership; missing cache files regenerate it. Large input geometries are parsed directly in GEOS, avoiding Python coordinate-object construction. All available stored district sets were prepared before activation.

The corresponding controlled Chrome test with collectors disabled now prepared the same 38 districts in **224 ms**, including geometry/status fetches and the initial draw; it does not include the outgoing/incoming transition. The geometry and status requests took approximately 153 ms and 161 ms. All **44 follow-up tests passed**, including exact timezone equivalence, split-district/sliver behavior, source-change invalidation, persistence across process-cache resets, poll-close regressions and browser navigation.

A separate check against the actual restarted server, with collectors enabled, measured **1.747 seconds from a Texas click to the completed visible transition**, including its animation, with no JavaScript errors. Background startup work caused slower initial responses immediately after restart; subsequent direct geometry/status requests were 0.130/0.538 seconds. These measurements are distinct from the isolated test and are not an instant-loading guarantee. [Actual running-app evidence](output/audits/house_loading/live_server_loading.json).
