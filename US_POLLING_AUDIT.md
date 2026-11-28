# U.S. midterm polling freshness audit

Audit date: October 29, 2026. Live-source sample captured at 1:41 p.m. EDT (America/New_York). Scope: existing U.S. polling ingestion, scheduling, race matching, coverage, publication and operational reliability. This is an audit and implementation plan; no application code, schedule or production poll records were changed by this audit. The running application's ordinary collectors continued operating.

## Conclusion

Six-hour collection is practical with the current free sources and Python infrastructure. The largest immediate obstacle is that the broad collector is explicitly scheduled once every **24 hours**. The faster Wikipedia lane checks roughly every 30–33 minutes during the current active window, but does not cover all the offices handled by the broad collector.

A read-only replay of 500 recently posted source records found **13 additional importable records** not then stored: nine race polls, two generic-ballot polls and two approval polls. These were NOT imported. Faster scheduling would help, but matching and source coverage also need attention: repeatedly downloading the same sources cannot discover a poll those sources do not carry.

The achievable commitment is: check every configured source at least every six hours while the collector is online, promptly publish eligible changes, and report unavailable sources and unpolled races honestly. It cannot guarantee that a public poll exists for every district, or that more frequent collection alone produces an accurate election forecast.

## Measured baseline

- `us_daily` persisted a next due time 24 hours after its last scheduled attempt: October 28 at about 3:09 p.m. EDT to October 29 at about 3:09 p.m. EDT. Its name is also its persisted state key; renaming it unnecessarily would lose continuity.
- The `us` Wikipedia lane was operating successfully, watching 124 pages, with no recorded failure streak at the snapshot. Its faster cadence is already implemented.
- Five first-page PollResults requests all returned HTTP 200. Individual response times were **1.407–1.943 seconds**, with approximately **1.06 MB** of response bodies in total. This is a small source-access sample, not an end-to-end collector benchmark. All five responses advertised a five-minute cache lifetime; none advertised an ETag or Last-Modified header in this sample.
- Provider totals were Senate 856, House 1,281, governor 963, other 186 and approval 1,094: 4,380 source records. At 100 per page, a complete pass would require approximately **45 page requests**, derived from those totals; a complete live pass was not run.
- A network-free replay of the previously reviewed API snapshots took **6.183 seconds and 2,803 SELECT statements**, with zero insertable records. The SQL counter recorded no writes. The live-first-page dry run separately took **92.915 seconds** and found the 13 eligible additions. These were uncontrolled runs with different input sets on the running workstation; they do not establish a reliable throughput comparison or a promised speedup.
- The existing review queue contained 350 ambiguous survey matches. Of those, 283 had agreeing toplines and 67 did not. These are not automatically 350 missing independent polls: many may be duplicate descriptions of the same fieldwork.
- **71 targeted tests passed**, with one existing Starlette/httpx deprecation warning. Tests: `test_collect_us_polls.py`, `test_polling_scheduler.py`, `test_polling_updater.py`, `test_load_wikipedia_polls.py`, `test_survey_identity.py`.

The coverage snapshot below counts **stored upcoming GENERAL contests dated October 29–December 31, 2026**, including uncontested races. It is not an independently verified inventory of every election nationwide. Separate legacy and current state-legislature office types are retained rather than silently combined; House entries may include duplicate/special representations and are not asserted to be 435 unique regular seats. “Recent” means fieldwork ended October 22 or later, not that the poll was published or imported in the last seven days.

| Stored office type | Contests | With any poll | With recent fieldwork |
|---|---:|---:|---:|
| Senate | 35 | 29 | 15 |
| House | 436 | 94 | 22 |
| Governor | 37 | 32 | 23 |
| Attorney general | 28 | 18 | 3 |
| Secretary of state | 22 | 6 | 1 |
| Lieutenant governor | 12 | 7 | 1 |
| Ballot measure | 125 | 29 | 2 |
| State legislative lower | 1,000 | 2 | 0 |
| State legislative upper | 468 | 2 | 0 |
| Legacy STATE_HOUSE | 40 | 0 | 0 |

## Ranked findings

Effort estimates below are relative engineering scope, not promised completion times. Confidence distinguishes inspected/measured behavior from deployment risks.

| Priority | Finding and evidence | Expected impact | Confidence | Effort |
|---|---|---|---|---|
| P1 | **Broad-source cadence is 24 hours.** `app/services/polling_scheduler.py:151–166` returns one day for `us_daily`. Six hours applies only to partial failures at `:249–254`. | Up to nearly a day of local scheduling delay, plus runtime and upstream delay, for polls outside the faster lane. | Confirmed code + persisted state | Small |
| P1 | **Candidate/answer matching drops usable-looking questions.** `ingestion/collect_us_polls.py:140–160` requires every non-neutral answer name to occur in the active roster. `:51` omits the observed neutral label `Don't know/Someone else`. October Ohio Senate questions include Gregory Levy and Bill Redpath while the stored roster contains only Jon Husted and Sherrod Brown. | Whole questions can be rejected because of a neutral-answer label, alias, minor-party roster gap or genuinely incompatible matchup. Faster downloads alone do not fix this. | Confirmed rejection behavior; eligibility of individual roster repairs requires verification | Medium |
| P1 | **Down-ballot discovery is narrow.** The 30-minute lane defaults to Senate, governor, House and special House at `ingestion/load_wikipedia_polls.py:748–765`. Broader Wikipedia collection and State Navigate use `ingestion/collect_us_polls.py:474–540,599–640`; Navigate discovery only accepts particular `hd/sd` interactive URLs linked from its homepage. | State legislative and measure coverage remains sparse even if major federal races are fresh. A homepage or guessed Wikipedia title is not a comprehensive publisher archive. | Confirmed code + coverage | Medium–large |
| P2 | **Full history is downloaded repeatedly.** `ingestion/collect_us_polls.py:113–128,571–575` walks every page of every API category each run and stores no source checkpoint. | Changing only the timer to six hours would roughly quadruple full-history request volume. Derived estimate: about 180 API page requests/day at the sampled totals, before other sources. | Confirmed algorithm; request count is calculated | Medium |
| P2 | **Importer has repeated database reads.** `ingestion/collect_us_polls.py:250–266` rebuilds existing-survey indexes for each source and lazily reads `p.responses`. | The cached replay issued 2,803 SELECTs, despite inserting nothing. Extra local work competes with live results collection and web requests. | Measured query count + inspected access pattern | Small–medium |
| P2 | **Corrections are treated as duplicates.** `app/services/survey_identity.py:49–62` returns SAME for matching pollster/end-date/scenario even when toplines differ; `ingestion/collect_us_polls.py:269–272` skips it. Source poll IDs and publication/ingestion timestamps are not stored in `Question` (`:83–94`) or `Poll` (`app/models/election.py:1010–1033`). | A corrected release can remain stale forever; reliable ingestion-lag measurements and source-specific revision tracking are unavailable. A pure-function reproduction with changed 49/47 to 51/45 returned `same`. | Confirmed reproduction; no production poll was changed | Medium |
| P2 | **Partial source outages can look broadly healthy.** `app/services/polling_scheduler.py:244–255` accepts any successful subsource, clears the failure streak and applies a six-hour retry to the combined lane. `_work_us` at `:279–295` also receives only the final sweep summary after per-race commits. | A major API could remain unavailable while another source keeps the broad lane below the unhealthy threshold. A sweep that inserts some polls then raises can fail to announce those additions immediately. | Confirmed control flow; outages were not induced in production | Medium |
| P2 | **Slow fetches hold the shared U.S. import lock.** `app/services/polling_scheduler.py:175–178` locks around the complete collector, including network work. The supplementary crawl has a ten-minute budget at `ingestion/collect_us_polls.py:614–638`; the other sweep has per-request retries at `ingestion/load_wikipedia_polls.py:122–145`. | A slow Wikipedia pass can delay the broad feed even though the scheduler has four workers. Its 600-second budget is checked between requests, not a strict whole-run deadline. | Confirmed locking/budget semantics; queue delay not measured | Medium |
| P2 | **Collection pauses when the program stops.** `app/main.py:110–111` starts the scheduler inside the application lifespan. Locks and polling-state caches are process-local (`polling_scheduler.py:124`, `polling_state.py:39–64`). | A sleeping/offline laptop cannot deliver six-hour freshness. Adding an independent scheduled writer without coordination risks duplicate imports and competing state updates. | Confirmed lifecycle; cross-process race is a deployment risk, not an observed incident | Small if app stays online; medium for a separate service |
| P3 | **Reports mix historical and upcoming coverage and hide rejection reasons.** `ingestion/collect_us_polls.py:542–548` counts primary and general races together; `:200–202` groups different failures as `unmatched_race_or_candidate`. Successful state timestamps are captured at worker start (`polling_scheduler.py:170,236–254`). | Operators cannot tell “source checked,” “poll newly published,” “old fieldwork,” “no polling exists” and “failed to map” apart. | Confirmed | Small–medium |

The additional cached-question diagnostic classified 1,219 questions as candidate/district/measure/ambiguity mismatches, 78 as missing office/state/date/stage matches, 12 as unsupported stages and 47 as unsupported offices. **Its denominator differs from the importer's 1,343 rejection count**, so these are not a breakdown of that count. Unsupported examples include `primary runoff` and mayor/state-supreme-court questions. Do not relabel these as supported general-election races to force imports. Generic Democrat/Republican questions also require separate treatment rather than mapping them to named candidates.

## Existing capabilities to retain

The application already validates source citations, date ranges, populations, candidate identity and RCV scenarios, excludes hypothetical/subgroup questions, preserves existing data on source failures, and serializes U.S. imports within the running process. It already refreshes visible polling views through `/api/polls/revision` every **45 seconds** and WebSocket revision notifications (`app/static/js/polling_refresh.js:10–40`). The browser refresh is not the main collection bottleneck. Retain the current page appearance and weighting methods; do not increase apparent certainty by counting duplicate surveys or replacing district polls with national estimates.

## Free-source assessment

- **PollResults:** verified existing free source. Its [documentation](https://pollresults.org/api/) describes the NYT-derived data and attribution terms. Its [OpenAPI schema](https://api.pollresults.org/v1.0/openapi.json) explicitly says cursor order is newest-posted-first and stable when new polls arrive. It exposes state/district/limit/cursor parameters, not a documented `since` or `updated_since` filter. Use documented interfaces; retain provider and original-release attribution. Do not assume a service uptime guarantee.
- **Direct publishers:** public recent release indexes were verified for [Emerson](https://emersoncollegepolling.com/), [Quinnipiac](https://poll.qu.edu/poll-results/), [YouGov](https://yougov.com/en-us/content/the-economist), [PPIC](https://www.ppic.org/survey/) and [State Navigate](https://statenavigate.org/). These are discovery candidates, not a claim that complete automated parsers already exist for each. Review their publication/reuse terms and establish recorded fixtures before enabling adapters. PPIC is useful for California measures; Navigate is specifically relevant to state legislatures.
- **Wikipedia:** retain as secondary cited discovery and reconciliation. Page updates can lag original releases; a missing guessed article title is not proof no poll exists. Share cached raw pages/revision IDs between U.S. lanes, use article redirects/aliases, and respect host backoff.
- **Additional aggregators:** VoteHub's [public poll listing](https://votehub.com/polls/all-polls/) exists, but this audit did not verify a documented free redistribution API contract. Treat it as a future validation/discovery candidate, not an already approved dependency. Do not promise free AP/DDHQ or paid subscriber datasets.

## Independently testable implementation stages

### 1. Meet the six-hour schedule using the existing pipeline

Keep the `us_daily` state key for compatibility; introduce a configurable six-hour interval, optionally changing only its human-readable label. On startup migrate/clamp an older 24-hour `next_due_at`: if the last attempt is already six hours old, enqueue one immediate catch-up. Do not wait for the old persisted deadline. Maintain the existing 30-minute Wikipedia lane and single U.S. writer.

Use UTC elapsed-time scheduling with local times in operational displays so the November 1 daylight-saving transition does not create an unintended seven-hour gap. Define the target as a check beginning at least every six hours, with source availability and completion reported separately. Do not launch another manual collector alongside the active scheduler.

Acceptance: fake-clock tests prove six-hour cadence, migration, restart catch-up, no overlapping imports and a stable interval across daylight saving. A controlled release fixture arriving just after a run is considered on the next scheduled run. Existing 71 tests remain green. No UI changes.

### 2. Make routine collection incremental and reduce database work

Persist per-provider/category checkpoints with seen source IDs, payload hashes, last successful check and last complete reconciliation. Start at the feed head every run; follow its cursor until the reviewed overlap is covered. An old cursor is a pagination continuation, not a way to find newly posted polls. Checkpoints must advance only after accepted work is committed or durably queued.

Use source ID **plus logical question/race/stage context**: the same observed co/efficient poll ID appeared in both Iowa Senate and governor feeds, so poll ID alone cannot identify a race question. Keep population variants from double-weighting the same survey. Do not use fieldwork end date as the ingestion watermark; newly published older fieldwork must still be discovered. Preserve the upstream posting string until its timezone is verified.

Retain a daily complete reconciliation for historical corrections, missed pages and changing records. Use content hashes because the sampled feed did not advertise conditional-GET validators. Conditional GET can be enabled per publisher only when supported. Bulk-load existing polls and responses with `selectinload` or equivalent batching; reuse lookup indexes across source categories. Fetch and parse bounded source responses outside the import lock, then serialize the database publication step and recheck identity inside it.

Acceptance: unchanged routine runs insert zero rows; backfills older than the last fieldwork date are detected; multipage new batches are not missed; one poll can cover multiple races correctly. On the same cached baseline, reduce 2,803 SELECTs by at least 80% with identical insertion/duplicate/review decisions. Normal new batches should finish within 15 minutes under a recorded reference workload; measure this after implementation rather than claiming it now. Five first-page checks every six hours plus a daily full pass is roughly 65 requests/day at the sampled totals before overlaps and new-page overflow, rather than roughly 180 for four full passes; this is a planning estimate.

### 3. Resolve real matching gaps and process corrections safely

Separate neutral-answer vocabulary, candidate aliases, missing certified candidates, incorrect race dates/stages, unsupported offices and ambiguous measures in the rejection ledger. Add the observed neutral compound label through a tested explicit mapping. Verify minor-party candidates against official ballot/filing records and original releases; use race-scoped aliases for spelling/name variants. Do not weaken matching to a surname or assume the two major-party candidates are always the correct matchup. Verify special Senate dates and class/state context. Normalize primary runoffs separately from general runoffs.

Add a provenance/revision sidecar table or additive nullable fields for provider ID, question identity, first/last seen, publication metadata and content hash. Retain the existing public polling API. A changed release for the same identified survey is a correction requiring evidence and an audit trail, not another independent survey. Update atomically only after the correction policy is tested; keep ambiguous changes in review. Review the existing 350 items; agreeing toplines can support duplicate resolution, not automatic insertion of extra polls.

Acceptance: fixtures cover Ohio-style minor-party roster gaps, `Don't know/Someone else`, verified aliases, wrong-state names, generic candidates, primary runoffs, measures, RCV and LV/RV variants. A correction changes one survey with history preserved and increments the dataset revision. Unchanged repeats do not alter averages or inflate sample counts. No unverified roster is invented.

### 4. Expand discovery across races and monitor the six-hour objective

Build a source registry with office/state coverage, known releases, approved adapter, format, fetch limits and independent scheduling/checkpoint state. Check publisher indexes/feeds/sitemaps every six hours and parse only new/changed releases. Follow relevant archive/detail links rather than only the publisher homepage. Expand direct state and regional university/media/measure-pollster sources in small fixture-tested batches; prioritize competitive or currently unpolled races while still checking the complete configured registry each cycle. Reconcile the race inventory with official election calendars/ballots before claiming nationwide completeness.

Track each source's attempt, successful completion, failure streak, newest discovered release, imported/reviewed/rejected counts and time-to-publication. Preserve good data when another source fails. Publish inserted/corrected rows and revision notifications even if a later source fails. Report source-level staleness independently of the parent lane's partial success. Existing pages should show accepted changes within about 45 seconds after publication, or via their existing immediate WebSocket nudge.

If continuous six-hour coverage is required when the laptop is closed, run one managed always-on instance or service using the same pipeline. A Windows scheduled task can start/supervise that worker, but must not become an uncoordinated second writer. Add a cross-process lease/single-instance guard before supporting a separate worker. Ordinary collection uses HTTP and deterministic Python parsers: **no Claude/OpenAI calls or ongoing AI credits**. A powered-on machine and network are still required.

Acceptance: a full-day soak demonstrates four scheduled checks for every enabled source; a sleeping/offline source is visibly stale and catches up on return; a blocked host backs off without blocking healthy sources; a second writer is refused; release-to-app latency is measured separately from upstream publication lag. Coverage reports split upcoming/general from historical/primary and list every stored state/district, including “no public poll found,” without assigning fabricated polling to it. Preserve style, public APIs, portrait links, current data and grading/aggregation rules.

## Evidence and repeatable checks

- `data/us_polling_audit/live_source_probe.json`: HTTP status/timing/cache evidence. The associated five `*_first_page.json` files are source snapshots for read-only reproduction; retain attribution.
- `data/us_polling_audit/matching_diagnostic.json`: rejection-category diagnostic, explicitly using a different denominator from the production summary.
- `data/us_polling_audit/recent_name_mismatches.json`: October question/roster mismatch examples.
- `data/us_polling_audit/baseline.json`: summarized measurements and test results.

Repeat the tests with:

```powershell
.venv\Scripts\python.exe -B -m pytest tests/test_collect_us_polls.py tests/test_polling_scheduler.py tests/test_polling_updater.py tests/test_load_wikipedia_polls.py tests/test_survey_identity.py -q
```

For network-free inspection, `collect_us_polls.main(dry_run=True, from_cache=True, sections=('api',))` replays the existing reviewed snapshots without imports. A full live import, schedule change or production correction is an implementation action and was not performed in this audit.
