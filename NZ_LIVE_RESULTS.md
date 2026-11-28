# New Zealand live results — implemented November 7, 2026

**Operational and receiving real preliminary results.** The supervised
`nz_results` worker is running on the normal server. No paid API, browser
automation, manual downloads or AI model calls are required.

## Live verification

At 01:12–01:14 a.m. EST on November 7:

- The application returned 263,532 national party votes with 58 electorates
  reporting, then later 357,646 votes with 60 reporting.
- All **71** official electorate feeds were loaded with **zero errors**.
- All **17** registered party choices and **469** electorate candidates were
  resolved from the official **530-candidate** roster (including list-only
  candidates). General and Māori electorates retain their existing maps.
- A real browser connected to the running application observed an automatic
  change from **312,904 to 325,125 party votes**, received four NZ WebSocket
  updates, updated the open Auckland Central result panel and retained the map
  SVG and pen canvas. No browser errors occurred. These are observations from
  that check, not permanently current totals.
- The job reported `running`, no errors/restarts, and the server reported healthy
  workers. Evidence and screenshots: `output/audits/nz_live_2026-11-07/`.

## Sources

The Electoral Commission's [official XML media feed](https://media.election.net.nz/xml/)
supplies national party votes (`election.xml`), electorates, parties and
candidates, plus each electorate's own `eNN/eNN.xml`. The
[official candidate release](https://elections.nz/media-and-news/2026/candidate-and-party-lists-released)
confirms 17 parties / 530 candidates. The
[results website](https://electionresults.govt.nz/) distinguishes preliminary
election-night results from the later official count.

## Implementation

- `app/services/nz_results_client.py`: bounded, validated XML parsing; explicit
  source identities; the reviewed Mt/Mount aliases; correct NZ timezone handling.
- `app/services/nz_results_updater.py`: four concurrent requests at most,
  conditional HTTP requests, bounded sizes/timeouts, last-good preservation,
  revision checks and retry/backoff. National results publish before the detail
  sweep. There is a 15-second pause between active sweeps, plus fetching time;
  after ordinary counting completes, checks slow to five minutes.
- `app/services/nz_results.py` and `app/api/routes_nz.py`: `/api/nz/results`
  combines official returns with the existing polling, portraits, colors,
  historical comparisons and display metadata. Live votes live in the separate
  `nz_live_results.json`, so polling rebuilds cannot erase them.
- `app/main.py`: starts and supervises the worker. Accepted changes notify open
  pages over the existing live WebSocket. A 15-second browser fallback also
  checks while NZ is visible. Hidden pages and passive broadcast displays do
  not run independent NZ repaint loops.
- Existing map/sidebar/popup components display party and candidate counts,
  shares, source reporting progress, provisional seat allocations and existing
  list-seat dots. Updates preserve the map, zoom and pen elements. The shared
  map key now reads NZ's actual party-vote data.

## Interpretation and safeguards

**Voting places counted is not the percentage of all eventual votes counted.**
Electorate panels label that basis explicitly. The national bar now uses the
separate, labelled turnout-based vote estimate described below. Special/overseas votes are not guessed or
redistributed. National, electorate-party and electorate-candidate votes remain
separate totals and are never added together.

### National vote-total estimate and display follow-up

The national progress bar shows estimated votes counted, the actual valid party
votes received, expected valid party votes in total, and estimated votes left.
These numbers update together with accepted batches and official corrections.

The denominator is an **application estimate**, calculated as:

`current official registered electors × (2023 final valid party votes / 2023 registered electors)`

The reference values, 2,851,211 valid party votes and 3,688,292 electors, come
from the Electoral Commission's [final combined statistics](https://archive.electionresults.govt.nz/electionresults_2023/statistics/party-votes-and-turnout-by-electorate.html).
Current enrolment comes from [statistics.xml](https://media.election.net.nz/xml/statistics.xml).
For the reviewed current enrolment of 3,796,891, the expected total is about
2,935,163 **valid party votes**, including the historical ordinary/special-vote
mix. Actual turnout can differ. This does not allocate future votes to parties
or places, and it does not authorize calls or certification.

The XML field `percent_votes_cast` is turnout against registered electors; it
is not the estimated share counted. The progress display never substitutes it
or the voting-place percentage for the vote estimate. Missing/invalid reference
data produces an unavailable estimate. If counted votes overtake the turnout
assumption, the outdated estimate is withdrawn rather than inventing a residual
or showing an uncertified 100% count.

NZ result separators now use plain ASCII hyphens to avoid question-mark glyphs
or character-encoding artifacts. Proper Māori/candidate names remain unchanged.
The shared styles and the newer electorate/voting-place sidebar are preserved.
The estimate, scraper, voting-place and map-key checks passed 36 backend tests;
three browser checks verify the bar's actual visible width, consistent totals,
batch refresh, preserved local progress labels, and no question-mark placeholders.

A live browser check at 01:37 a.m. EST observed 883,806 counted valid party
votes, approximately 2,935,163 expected, 2,051,357 estimated remaining, and a
30.1% label with an actual bar width of about 30.1%. All 71 electorate feeds
were reporting without errors. No question-mark placeholders or browser errors
were found, and the server workers were healthy. Evidence:
`output/audits/nz_estimate_2026-11-07/live_verification.json`.

Seat totals come from the source's published allocation, including any overhang;
no D'Hondt or invented seat forecast is substituted. They are labelled
**indicative**, not a certified government result. The shared vote model is
retained as an ordinary-vote diagnostic; it cannot call an MMP government or
bound unknown outstanding special votes.

Zero previews, test/rehearsal markers, wrong identities, pre-close positive
counts, old-election timestamps, unknown candidates, missing choices and older
source revisions cannot replace accepted returns. Legitimate nonzero downward
corrections are accepted. Failed local files retain their last good counts and
are identified in coverage diagnostics.

`final="true"` on an election-night electorate file is **not certification**.
This collector conservatively continues to label results preliminary; it does
not automatically assert certified results from that flag or 100% of voting
places. Certification detection requires a verified official declaration signal
when the official count is published. Automatic projection/government calls are
not enabled by this integration.

## Tests and operation

The focused backend, calendar/key and browser run passed **31 checks**, including
synthetic batches, corrections, empty final previews, unknown choices, HTML/XML
failures, partial detail outages, conditional requests, source seat allocations,
preserved polls/photos, WebSocket refresh, fullscreen and late responses. The
browser checks also verify both the 64-general / 7-Māori toggle and the live key.

An additional broader test found an unrelated pre-existing Spanish portrait
assertion expecting a legacy JPG instead of its approved portrait PNG. Spain's
code and portraits were not changed.

For current health, inspect `/api/ops/jobs` → `nz_results`, and
`/api/nz/results` → `coverage`, `sourceUpdated`, `lastRetrieved`, `stale` and
`sourceErrors`. `data/nz_results_status.json` records collection diagnostics.
Keep the program server running for automatic collection. Refresh an already
open laptop/tablet page once to load the new frontend; subsequent vote updates
are automatic.
