# U.S. live-results latency update — November 3, 2026

Implemented and deployed during election-night counting. Existing UI appearance and reviewed source/candidate mappings are preserved.

## Changes

- Added a foreground polling lane for recent general-election federal/statewide contests, targeting a five-second cadence. Older primaries and state-legislative background collection run independently, with disjoint database scopes.
- The foreground cadence includes processing time instead of adding a full sleep after each completed sweep. An unexpectedly slow source can still make a cycle exceed five seconds.
- Added NBC's own public national House, Senate and governor feeds. Three shared responses replace hundreds of district-page downloads for matching contests. The national URLs were discovered in the pages' published `updateUrl` fields; their published page refresh interval was 15,000 milliseconds.
- National response caching is four seconds, slightly below the five-second polling target so network duration does not inadvertently stretch checks to ten seconds. Requests are single-flight per shared endpoint. ETag/Last-Modified conditional requests are used when the source supplies validators; 304 responses do not invent new observations.
- Other reviewed NBC/NPR/Fox response caches are 15 seconds instead of 60. Civic summary/local caches are 30 seconds instead of 60/120. Existing Civic concurrency, request pacing and source backoff remain in place.
- Existing providers continue local enrichment and certification checks through four bounded background workers. Viewed races can move to the front of the enrichment queue. A certified complete primary result takes precedence over an NBC preliminary tally.
- Slow enrichment receives a 15-second attempt timeout and later retries. Last good stored observations remain available. Native local rows keep their own provenance/timestamps and are not added to national totals.
- Background HTTP workers receive independent copies of race/candidate metadata. Live-poller sessions do not expire all eagerly loaded objects after every commit. This prevents session races, detached-object errors and repeated lazy database reads during asynchronous fetching.
- The browser's missed-update fallback is ten seconds instead of twenty; normal changes still arrive over the existing WebSocket, using the existing animations.

## Accuracy and coverage controls

Bulk results require matching election year/date/stage, office, state/district, the complete reviewed candidate roster and reconciled vote totals. Candidate matching uses reviewed source/database names. NBC's generic `other` category can match its more specific national minor-party label without changing the candidate's stored party.

An identity-checked zero-vote bulk result does not fan out into hundreds of detail downloads. Contests whose national names/rosters cannot be reconciled retain their existing pinned detail/primary fallback. Archived replay accepted or verified zero results for 492 of 505 NBC House/Senate/governor bindings; thirteen conservatively fell back to their detail sources. This is adapter compatibility, not a claim that every contest already had counted votes.

Editorial call flags, map colours and control-of-chamber summaries from NBC are not imported as certified results or substituted for the application's call policy. Corrections can lower votes. No vote estimates, new candidate identities, apportioned county totals or simulated batches were added.

The two reviewed source-mapping JSON files match the pre-task backup byte for byte, including the Wirth correction. No program database was restored over newly counted results.

## Verification

- 296 backend regression checks passed after the polling/session changes. Fifteen focused priority-source tests passed, including conditional responses, single-flight fetching, rate-limit backoff, certified-primary preference, native local provenance, zero-vote handling, detached metadata, disjoint lanes and a blocked background cycle that does not stop foreground polling.
- Observed foreground cycles commonly took roughly 1–2.4 seconds, with a sampled 7.39-second outlier. Five seconds is a scheduling target, not a measured guarantee for every source or cycle.
- An independent background sweep was observed at 149 seconds while foreground results kept updating.
- Fresh final API comparisons matched NBC's national feed for IN-6 and IN-9. Earlier repeated checks also matched Kentucky Senate. One earlier sample caught a new NBC batch before the application's next polling pass, illustrating that residual polling delay remains.
- Final worker health and retained snapshot counts are recorded under `output/audits/live_latency_2026-11-03/`. Relevant artifacts include `final_source_comparison.json`, `final_cadence_observations.json`, `final_health.json`, `final_tests.txt` and `priority_final_tests.txt`.

Exact simultaneous publication cannot be guaranteed: NBC's upstream reporting, its endpoint generation/CDN timing, networking and the application's next polling pass remain separate. County/detail sources can still lag or time out even while national headline totals are current. Their timeouts and queue state remain visible in `/api/ops/us-general`; foreground/background cycle timing is exposed there under `polling_lanes`.

Code backups: `output/backups/live_latency_20261103T235507Z/`. The latest pre-deployment data backup is identified by `output/audits/live_latency_2026-11-03/deployed_backup.json`. After new results arrive, use targeted code/config repairs rather than replacing the whole database with an earlier copy.
