# Live results display update — November 3, 2026

Implemented and verified on the running local service. Existing map styling, party colours, call policy and API response shapes are preserved.

## Seat bars and shading

- Retained the existing keyed House/Senate segments, animated widths and integer counters. Baselines and reduced-motion settings render final values directly.
- A new accepted general-election call now stores its unique winner. Previously live polling could set `CALLED` without the winner flag required by the chamber bar and solid map fills. Later batches preserve that accepted decision.
- State/district summaries now select a coherent source and handle `source_progress` chronologically, matching the accepted-results selector instead of preferring an older percentage estimate.
- Overlapping chamber requests cannot roll the displayed or cached counts back with an older response. Leads do not award seats; D.C.'s nonvoting delegate remains excluded from the 435-seat bar.
- Senate/governor states and House district overviews retain the existing light leading-party fills, solid called-party fills and in-place colour transitions. Geometry is not reloaded for these live updates.

## Vote history

- Added `GET /api/state/{fips}/race/{race_id}/vote-history`, scoped to the requested state and election year, with canonical measure aliases supported.
- The graph sits between results and polling. Its x-axis is the program's recorded observation time, displayed in the device's time zone; its y-axis is cumulative votes.
- Democratic/Republican lines use existing party colours. Other candidates, same-party primary candidates and measure choices are retained, using the map's available colours.
- Step lines show actual recorded batches, including downward corrections. Missing choices are gaps, not fabricated zeros. Separate providers' totals are never added together. Exact matching candidate identities can share one visual line across mutually exclusive source IDs.
- A dashed vertical line marks `Race.called_at`. A call does not end the count history. Only complete final vote snapshots satisfy the graph's certification/completion condition; an estimated or precinct-only 100% is insufficient by itself.
- Covers U.S. races represented by stored snapshots, including federal/statewide races, measures, primaries and legislative contests. Where only local rows exist, their observed sum is explicitly labelled incomplete. Modeled margin scenarios are excluded. Separate RCV rounds are not added together.
- Recorded history survives server restarts. The program cannot reconstruct batches that were never collected. International JSON-only result feeds do not gain invented historical observations from this change.
- The open graph refreshes with race results and every 30 seconds, catches up after visibility/network recovery, ignores stale responses after navigation and retains its last good graph on request failure.
- Quiet historical intervals are condensed for large histories while retaining endpoints, source changes, corrections and lead changes.

## Continued collection

Called races keep their normal checks during the existing 45-day canvass window until certified completion and local coverage. Beyond that window, uncertified races receive hourly checks, with at most eight such background fetches per cycle and current election-night contests prioritised. Certification is not inferred from the passage of time.

## Verification

- 210 backend/rule tests passed; a final focused predeployment run passed 55 tests.
- Nine browser scenarios passed across the chamber/shading and history suites, including actual segment growth, reduced motion, broadcast serialization of settled totals, coalesced refreshes, stale-response protection and safe candidate-name rendering.
- Inspected a rendered graph at sidebar width. Browser fixture values were intercepted locally and never written to the production database.
- Fresh live endpoints returned real IN-9 and Kentucky Senate history. Both remained in tracking mode. House/Senate accounting returned 435/35 contested voting seats without reconciliation issues.
- Measured local read checks: continued-poll selection 0.230 seconds, Senate accounting 0.008 seconds, House accounting 0.014 seconds, two history reads 0.011/0.003 seconds. These are individual local observations, not latency guarantees or load benchmarks.
- The restarted service reported a successful live-results cycle and healthy workers. Snapshot count increased normally from 161,679 before restart to 162,390 at final verification; no result-history reset occurred.

Evidence: `output/audits/live_display_2026-11-03/` and the `live_history_*` artifacts under `output/audits/statewide_priority_2026-11-03/`. Code backups are under `output/backups/live_history_20261103T230429Z/`; the fresh pre-restart database backup is recorded in `restart_backup.json`. Do not restore a whole earlier database over newly counted results.

Reload existing browser tabs once to load the updated scripts and styles.
