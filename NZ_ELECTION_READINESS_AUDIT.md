# New Zealand election-night readiness audit

**November 7 implementation follow-up:** the live collector is now implemented,
running and receiving verified preliminary vote batches. See
[NZ_LIVE_RESULTS.md](NZ_LIVE_RESULTS.md) for current status and evidence. The
November 4 findings below are retained as the historical pre-implementation audit.

Audited November 4, 2026. Live source probe: `2026-11-04T17:52:21Z`.

**Verdict: NOT READY for unattended election-night collection and display.**

The closing time is correct and a public official feed is reachable. The current application is a pre-election polling/candidate presentation; it does not ingest that results feed or display live NZ vote counts. Passing the existing polling/calendar tests does not establish election-night readiness.

This audit did not change application code, election data, configuration, schedules or the running server. It added this report, a read-only audit script and source evidence under `output/audits/nz_readiness_2026-11-04/`.

## Confirmed timing

The Electoral Commission lists Saturday **November 7, 2026**, voting until **19:00 New Zealand daylight time**. Using `Pacific/Auckland` and `America/New_York`:

| Event | UTC | Eastern Standard Time |
|---|---|---|
| National poll close; preliminary release window begins | November 7, 06:00 | **Saturday November 7, 01:00 a.m. EST** |
| First results expected to be entered by | November 7, 06:30 | Approximately 01:30 a.m. EST |

The 1 a.m. conversion is exact; first votes need not arrive at precisely 1 a.m. The program's verified calendar already produces `2026-11-07T06:00:00Z`. Its calendar test passed.

Sources: [official election timetable](https://elections.nz/media-and-news/2026/key-dates-for-2026-general-election), [official 2026 media kit, reporting results](https://elections.nz/assets/2026-Media-Kit-/2026-General-Election-media-kit.pdf).

## Official sources tested from this machine

The media kit links the public [XML feed](https://media.election.net.nz/xml/). Normal HTTPS GET requests required no API key, account or payment.

| Source | Observed result | Useful data |
|---|---|---|
| `/xml/` | HTTP 200 | Published files and all 71 electorate directories |
| `/xml/election.xml` | HTTP 200, valid XML | National party votes, counting statistics and seat fields; currently zero counts |
| `/xml/electorates.xml` | HTTP 200 | 71 electorate IDs and official names |
| `/xml/parties.xml` | HTTP 200 | Party IDs; 17 marked registered |
| `/xml/candidates.xml` | HTTP 200 | 530 candidates: 469 with an electorate, 61 list-only |
| `/xml/e01/e01.xml` through `/xml/e71/e71.xml` | **All 71 HTTP 200 with matching electorate IDs** | Separate candidate votes and party votes for every electorate |
| `/xml/e01/votingplaces/` | HTTP 200 | Real voting-place result filenames |
| `/xml/e01/votingplaces/01-01001.xml` | HTTP 200, valid XML | Voting-place identity, received time, candidate votes, party votes and informal counts |
| `/xml/votingplaces.xml` | Unreliable in these probes | One HTTP 502, one incomplete chunked body; a separate range request also returned 502 |
| `https://electionresults.govt.nz/` | HTTP 403 from Python; readable via web lookup | Official public presentation, currently an upcoming-election notice |

All 469 candidate choices in the electorate summary files matched the candidate metadata's source ID and electorate. All party IDs in those summaries existed in the party metadata. These are identity/schema checks, **not a test of actual counted 2026 results**.

The XML files observed were updated `2026-10-22T15:19:30`; counts were zero. **All 71 electorate files nevertheless had `final="true"`.** Do not equate this attribute, a successful request, or zero totals with certification, a declared winner or live results. The feed timestamps have no explicit UTC offset; their timezone semantics need confirmation before converting publication times.

The source's large voting-place metadata file must not be a mandatory fetch on every results cycle. Cache verified metadata before election night and keep national/electorate collection independent of its availability. The small per-place result example worked.

The public [official results website](https://electionresults.govt.nz/) identifies the expected official-results date as November 27. Election-night ordinary counts omit special votes, including overseas votes; 100% of voting places reporting is not 100% of the eventual vote or certification. See [how the Commission counts votes](https://elections.nz/democracy-in-nz/about-elections/how-are-general-election-votes-counted).

## Confirmed application findings

Severity: P0 blocks live coverage; P1 can omit or misrepresent results; P2 affects maintenance. Confidence is high unless qualified. Effort is relative, not a promised completion time.

| Priority | Finding and evidence | Impact | Effort |
|---|---|---|---|
| **P0** | `app/services/nz_election_client.py:732` fetches five Wikipedia pages for polls, candidates, lists and 2023 comparisons. `ingestion/build_nz_election_results.py:327` builds those fields. Neither reads the official XML nor ingests 2026 vote counts. | Results will never appear merely because polls close. | Medium |
| **P0** | `app/main.py:120` starts the polling scheduler, whose NZ entry is `ingestion/polling_sources.py:91`. It watches Wikipedia revisions. `app/services/nz_election_updater.py:1` explicitly excludes election-night results; its old two-hour loop is not the active NZ results service. | No official-results worker becomes active at 06:00 UTC. | Medium |
| **P0** | `app/static/js/map_app.js:28413` returns flat orange for every NZ electorate. `:28565` leaves party count/share fields empty; `:28594` always renders “No votes counted yet.” `:28735` leaves candidate result fields blank. | Adding a scraper alone would still leave the map and sidebars without live counts. | Medium |
| **P0** | `app/static/js/map_app.js:28545` caches NZ data for the page session. `:38239` lists refreshable result countries without NZ. Polling revision messages refresh polling blocks, not this NZ results cache. | An open laptop/tablet view cannot pick up new NZ batches reliably. | Medium |
| **P1** | `ingestion/build_nz_election_results.py:409` replaces the entire `nz_election_results.json`; the polling registry explicitly owns that file. The builder has no live-result fields to preserve. | A second writer adding results to that file could have them erased by the next polling/roster rebuild. | Medium |
| **P1** | Existing JSON and geometry each have 71 electorates: 64 general and seven Māori. Exact source-name joins cover only 68. Official `Mt Albert`, `Mt Maunganui`, `Mt Roskill` correspond to app/geometry `Mount Albert`, `Mount Maunganui`, `Mount Roskill`. | Three electorates would fail an exact-name join without reviewed aliases. Existing geometry is available; obsolete comments saying otherwise must not guide implementation. | Small |
| **P1** | Existing JSON has seven party rows; official metadata marks 17 parties registered. It has 484 electorate candidate slots versus 469 current official electorate candidates. | All source party IDs and candidate IDs require reconciliation. Counts alone do not establish which candidates are missing, duplicated, replaced or differently named. Do not drop minor-party votes from denominators. | Medium |
| **P1** | There is no NZ results parser/finality test suite. The all-zero `final="true"` source files expose an especially dangerous future parser failure. | A naive importer could show premature winners or certification; it could also mistake rehearsal/old counts for this election. | Medium |
| **P1** | `ingestion/build_nz_election_results.py:263` fixes the pre-election base at 120 seats, 61 majority, 71 electorates and 49 list seats. `app/static/js/map_app.js:28682` can render `party.listSeats`, but the builder never supplies an official current allocation. | Current seat counts, list awards and possible overhang cannot work automatically. Party-vote leader does not by itself establish a governing majority. | Medium |
| **P2** | Public website requests are blocked, and the large XML place metadata is unreliable. Some old NZ comments describe missing geometry and an inactive two-hour polling architecture. | HTML-only scraping is a fragile choice; misleading comments can send implementation down the wrong path. | Small/medium |

### What already works

- Verified calendar time and date; existing NZ polling lane was healthy, with a successful check, zero consecutive failures and revision 10 in the saved jobs snapshot.
- The actual current polling cadence is a **15-minute Wikipedia revision check**, plus daily reconciliation, defined in `ingestion/polling_sources.py:23`. The dormant two-hour NZ updater is not evidence of a running results collector.
- Existing geometry covers all 71 electorates and supports the general/Māori toggle.
- Existing result rows, badges, count bars, list-seat grid, animations and refresh infrastructure can be reused. No visual redesign is needed.

## Implementation required before a READY verdict

These are proposed edits, **not changes made by this audit**. Each stage must pass its acceptance checks before proceeding.

### 1. Pin official identities and separate polling from results

Create a reviewed, data-driven 2026 source crosswalk: official electorate IDs to existing polygon IDs, candidate IDs to reviewed candidates, and party IDs to existing display metadata. Add the three explicit Mt/Mount aliases. Reconcile the 17 registered parties, electorate candidates and list-only candidates using official metadata, without surname-only or fuzzy automatic joins. Unmatched choices must be visible in diagnostics and must not be silently discarded.

Keep the polling artifact owned by the polling scheduler. Publish results into a separate atomically written artifact such as `nz_live_results.json`, or an equivalent dedicated results store. A results API can combine that with existing display/roster metadata. The next Wikipedia poll rebuild must leave accepted vote counts intact.

Acceptance: all 71 electorates resolve once; all source choices resolve or are explicitly quarantined; a poll rebuild cannot remove a stored result; old approved portraits/styles remain.

### 2. Implement and replay the official XML reader

Read national totals from `election.xml`, electorate totals from the verified 71 URLs, and native voting-place results where required. Keep candidate votes and party votes distinct. Never add national, electorate and place totals together; they are different aggregation levels. Preserve independent publication times when levels update at different moments. Do not allocate overseas/special votes to a locality without a real source assignment.

Use bounded requests, size/time limits, conditional requests when supported, retries/backoff and cached metadata. Fetch initial metadata once and discover/pin real per-place filenames. Prioritize small national/electorate feeds over thousands of place requests. Preserve the last good result on HTML challenges, malformed/truncated XML, missing files or HTTP errors.

Validate election identity against the reviewed 2026 roster and date context. Do not publish pre-close counts, stale October payloads, unverified test/rehearsal batches or unknown election IDs. Confirm the feed's naive timestamp timezone. Detect corrections and record legitimate downward count changes without manufacturing a monotonic tally.

Never derive certification from `final="true"` alone. Prefer official seat allocations once their field meanings have been verified; treat any model as explicitly provisional. Respect NZ's electorate/list distinction, electorate exemption, proportional-allocation rules and possible overhang if modelling is later used. Do not substitute the D'Hondt algorithm used by some other countries.

Acceptance: replay fixtures cover zero preview with `final="true"`, one reporting batch, a changed batch, a correction, a tied electorate, a Māori electorate, partial/failed local feeds, and official results containing special votes. The zero preview produces no call, no certified status and no fabricated counted batch.

### 3. Register an independent, supervised results worker

Start the worker through `JobRegistry` from `app/main.py`, separate from the polling scheduler. Use an explicit timezone-aware close instant: **2026-11-07T06:00:00Z**. Before close it can check source availability/metadata without publishing votes. At close it should begin short results checks, initially around 15–30 seconds for the national file, with bounded electorate/detail work and adaptive backoff. These are proposed targets, not measured throughput guarantees or a known publisher rate limit.

Record last attempt, last successful fetch, source publication time, accepted batch/revision, coverage, quarantines and failures. Blocking XML/network/file work must stay off the event loop. Keep checking beyond election-night completion for special votes, corrections and the official declaration; verify where the Commission publishes those later stages rather than assuming the media feed continues unchanged through November 27.

Acceptance: frozen-clock tests cover 00:59:59 and 01:00:00 EST, startup after close, retry after an outage and restart with existing counts. A failed NZ endpoint cannot delay U.S. collection or broadcasting. The running jobs endpoint shows a specifically supervised NZ results worker.

### 4. Connect the existing NZ map and result components

Make the existing NZ data fetch revision-aware and refreshable. Add NZ to the existing result refresh/reconnect paths. Refresh laptop/tablet views from the same authoritative revision; preserve selected electorate, general/Māori mode, zoom, open panel and shade selection.

Populate existing party/candidate rows, count bars, tooltips and list-seat grid with accepted actual results. Replace the unconditional orange/no-count branches only when there is valid live data; keep the pre-election appearance otherwise. Derive world-map status from the actual close/result state. Use the established styles, transitions and shared badges; escape source-derived text.

Label voting-place reporting as voting-place reporting, not a percentage of all votes counted. The Commission explicitly distinguishes these. Ordinary counts can reach 100% of places while special/overseas ballots remain outstanding. Calls, provisional seat allocation, official declaration and certification must remain distinct.

Acceptance: two mock updates change totals, electorate shading, hover breakdowns and seat counts on both laptop/tablet without reload or navigation jumps. Outage preserves the last good totals. No source data stays labelled upcoming after poll close merely because a feed failed. No UI redesign or changes to other countries.

### 5. Final readiness rehearsal and Saturday checks

- Run end-to-end fixture playback through collector → stored revision → results API → open NZ views. Keep playback isolated from production data and never publish test figures.
- Test HTTP 403/404/429/502, incomplete XML, old timestamps, changed IDs and a missing metadata file. Check request concurrency, source politeness, jobs health and browser reconnect behavior.
- Around **00:45–00:55 a.m. EST Saturday November 7**, rerun source/identity checks, confirm the NZ results worker is alive, the computer/server can remain awake, and open the NZ map on both devices. Do not import any actual votes before 01:00 EST.
- At **01:00 EST**, confirm the worker enters its active results phase. A lack of first votes until approximately 01:30 EST is consistent with the official publication expectation; it is not automatically a scraper failure.
- Require the first real source batch to match the API and map before declaring live delivery verified. Before election night only source access, preview handling and isolated replay can be verified.

## Tests and evidence from this audit

- **32 focused tests passed:** NZ leader/name formatting, calendar conversion, polling scheduler and country map-key tests.
- A broader run produced **45 passes and one unrelated failure**: `tests/test_country_polls.py::test_spain_build_averages_and_attaches_leaders` expects an older Spain portrait filename while the current manifest resolves a portrait under `portraits/Q2457783.png`. This was not changed or counted as a pass.
- Source audit fetched all 71 electorate files at a bounded four-request-per-second start cadence with at most three simultaneous requests. That is an audit setting, not a measured production refresh guarantee.
- `scripts/audit_nz_readiness.py` is read-only apart from its evidence directory. Its Ruff checks passed. Run it with:

```powershell
.venv\Scripts\python.exe -B scripts/audit_nz_readiness.py --output output/audits/nz_readiness_2026-11-04
```

- Machine-readable evidence: `readiness_probe.json`, `source_probes.json`, `identity_checks.json`, saved XML, current app JSON and jobs snapshot in the audit directory.
- No application restart, new scheduled task, election-data import, paid API or external message was performed by this audit.

**Release gate:** the date/time check passes. The source-access and existing-geometry checks pass with the metadata limitation described above. The actual results ingestion, worker, live display, refresh and finality gates currently fail. All must pass before calling this scraper election-night ready.
