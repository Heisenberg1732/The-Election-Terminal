# Early-voter party map coverage — October 30, 2026

Latest Texas preference: the display has returned to the NBC statewide party
breakdown and current early-ballot headline. TargetSmart party totals are labeled
as estimates of affiliation, not candidate votes. Texas no longer attaches the
partial March primary-history profiles to county maps, cards, or multiselect;
counties show reported turnout in the existing green scale. Statewide party
estimates are never distributed among counties. Other states retain their
recorded-only policy. The earlier Texas history work below remains documented
for provenance, but is no longer used by the map display.

Recorded-information-only update: fuller observed March primary histories now
replace the limited snapshots for Harris, Dallas, Travis, Tarrant and Hidalgo.
These include primary Election Day records. They add **449,377 identified D/R
histories** compared with the previous stored dataset; the unidentified share
falls from **62.3% to 57.0%** (3,676,212 of 6,446,112 voters in the combined source
records). No unknown voter was estimated or assigned a party. Other counties
retain the limited source until fuller comparable records are verified.

Arkansas now compares recorded D/R affiliations for shading, leaving its large
"no party recorded / other" category separate and gray in the breakdown. That
category is not an independent party winning counties. Affiliation is optional;
the raw counts are unchanged. Elsewhere, unavailable recorded information stays
unavailable. Modeled/unverified NBC party counts and request percentages are
withheld from the map API/display; actual turnout remains available.

Texas display correction: county cards and tooltips now say Democratic,
Republican and Unknown, with Unknown last and gray. The statewide party bar uses
the same observed county-history dataset as the map instead of NBC's modeled
party estimates. Its separate statewide turnout headline is unchanged. A short
caption identifies these as November early voters classified using March primary
participation; it replaces the confusing "No linked / conflicting history" and
per-row "primary" terminology. Source counts, geometry and shading calculations
are unchanged. Live browser checks verified both D-leading and R-leading counties,
the matching statewide counts, unknown-only/zero-total handling, treemap and
multiselect. Louisiana, California and Arkansas tracker HTML was checked against
the prior implementation and is unchanged. No server restart was needed.

Implemented county-level coverage without changing the existing layout, map
controls, colors, geographic boundaries, or turnout totals.

| State | Party map coverage | What the shading represents |
| --- | --- | --- |
| Texas | 254 / 254 counties | Observed March 2026 primary participation among general-election early voters; full primary history in five reviewed counties, early/mail history elsewhere. |
| Louisiana | 64 / 64 parishes | Registered party of early in-person and received absentee voters combined. |
| California | 57 / 58 counties | Registered party of **returned mail ballots** in PDI's public county chart. Trinity is missing from that chart. |
| Arkansas | 75 / 75 counties | Restored the existing feed's Democratic, Republican, and Other/no-affiliation counts, previously suppressed by a faulty percentage cutoff. |

These are **not candidate vote totals**. General-election ballot choices are
secret. Texas has no party registration; matching primary history is a different,
explicitly labelled measure. Its free March history excludes primary Election Day
voters in the fallback source; five fuller county sources now include them.
County roster publication can lag turnout reporting. Unmatched and
conflicting histories stay unknown; they are never called independent voters or
allocated to either party. The Texas shade compares observed D/R histories, with
the difference divided by **all profiled voters**, including unknown histories.

Arkansas's "Other" majority remains Other. It is not assigned to Democrats or
Republicans. The prior code incorrectly inferred that a statewide Other share
above 60% invalidated every county's party data. Arkansas's official registration
form explicitly allows optional party affiliation.

## Public sources checked

- Texas: [public county aggregate JSON](https://raw.githubusercontent.com/sujaynadkarni/texas-senate-forecast-2026/main/data/primary_layer.json),
  [tracker](https://sujaynadkarni.github.io/texas-senate-forecast-2026/early.html),
  [methodology](https://sujaynadkarni.github.io/texas-senate-forecast-2026/methodology.html).
  This is an independent compilation of Texas SOS roster matches. Only its
  observed aggregate counts are imported; its forecasts, county political leans,
  simulated electorate, and candidate predictions are not imported.
- Texas fuller history: [Steven David's county analyses](https://votes.stevenrdavid.com/)
  provide reviewed, observed full-primary aggregates for
  [Harris](https://votes.stevenrdavid.com/harris/),
  [Dallas](https://votes.stevenrdavid.com/dallas/),
  [Travis](https://votes.stevenrdavid.com/travis/),
  [Tarrant](https://votes.stevenrdavid.com/tarrant/) and
  [Hidalgo](https://votes.stevenrdavid.com/hidalgo/).
  Each replaces that county's whole limited-history snapshot; overlapping
  rosters are never added. County dates and history coverage stay attached to
  each record. Collin/Denton neighborhood-lean estimates, incomplete-history
  pages, and Bexar's mixed-cycle fallback were not used for this upgrade.
- Louisiana: [SOS statewide statistical report](https://electionstatistics.sos.la.gov/Data/Early_Voting_Statistics/statewide/2026_1103_StatewideStats.pdf).
  All 64 parish party totals reconcile to the report's statewide totals; race,
  voting-method, page-date, election-date and duplicate-row checks also run.
- California: [PDI's free public statewide tracker](https://tracker.politicaldata.com/?type=statewide).
  [PDI explains its public aggregate tracker and county update schedules](https://pdihelp.zendesk.com/hc/en-us/articles/23980131891732-Viewing-and-Working-with-Early-Voting-Data).
  The public county chart provides exact total, Democratic and Republican returned
  counts. Its NP+Other count is the remainder of those **same county returns**.
  No rounded percentages or statewide shares are allocated to counties.
- Arkansas: [official registration form](https://www.sos.arkansas.gov/uploads/elections/ArkansasVoterRegistrationApplication.pdf),
  [existing public county feed](https://civicapi.org/api/v2/early-vote/AR/inperson).

## Implementation and automatic collection

- `ingestion/build_county_early_vote_parties.py` downloads the small Texas aggregate
  JSON and Louisiana aggregate PDF. Conditional HTTP requests, response size caps,
  timeouts, count reconciliation, cycle/date validation, and last-good retention
  protect the stored profiles. Source dates are not advanced on failures.
- `ingestion/build_pdi_early_vote.py` uses one short-lived headless browser visit to
  the public statewide page, reading exact county chart counts. It does not crawl
  58 separate pages, require an account, call a paid API, or use an AI agent.
  Missing Playwright/Chromium or a changed source layout is a reported failure;
  the last good file is retained.
- `ingestion/build_texas_full_primary_history.py` checks the five reviewed county
  aggregate pages once daily, with conditional HTTP and last-good retention.
  Only exact countywide current-election rows are parsed. No JavaScript is
  evaluated, and no voter IDs/names or precinct-lean models are downloaded.
- These sources are registered in the existing daily early-vote collector as
  `county_parties`, `texas_full_history` and `pdi_ca`. Existing 24-hour checks, bounded retries, history,
  last-good retention, and open-map revision notifications apply. No collection
  happens while opening or hovering a map. The app must be running for its daily
  background collector; it catches up after downtime.
- `early_vote_service.py` joins county names to the existing geographic rows,
  attaches separately dated `party_profile` properties, and leaves turnout,
  requested/returned/in-person figures, gender, age and votes-left inputs intact.
  Existing complete county party splits take precedence.
- Geographic maps, treemaps, hover cards and county cards use the profile. Unknown
  histories are gray. Multiselect totals keep profiles with different definitions
  or dates separate. Profile dates, scope and coverage remain visible even with
  the app's explanatory-hint hiding enabled.

Manual refresh, if needed:

```powershell
.venv\Scripts\python.exe -B -m app.services.early_vote_collector --once --source county_parties --source texas_full_history --source pdi_ca
```

The current environment already has Playwright and Chromium. On a different
installation, the California adapter additionally needs `pip install playwright`
and `python -m playwright install chromium` using that installation's virtual
environment. Missing this optional browser does not stop the other collectors.

## Nationwide coverage and remaining gaps

All 50 states and D.C. were checked against the stored feeds and existing map
units. **28 jurisdictions now have some county/town-level party mapping.**
This does not imply that every early-voting method is covered in those states.
For example, some existing state feeds cover mail returns but omit early
in-person ballots. Their original category and partial-coverage handling remains.

The remaining jurisdictions with zero party map units in this audit are:
AK, AL, DC, GA, HI, IL, IN, MA, MI, MN, MO, MS, MT, ND, NH, NY, OH, SC, TN, VA,
VT, WA and WI. County turnout may still be displayed in green.

**A missing feed is not proof that no local data exists.** Many of these states
do not record party registration. Others, including New York, have registration
data but lack a verified, automated county-party feed in this implementation.
New York's statewide early-voting releases lack party enrollment; individual
counties may provide more information, as illustrated by their
[reported local enrollment counts](https://www.timesunion.com/capitol/article/early-voting-surges-across-new-york-state-22495010.php).
Those local sources need their own validated adapters; they were not filled with
guesses, old primary totals, population shares, or modeled presidential results.
NBC's statewide party breakdown cannot be divided among counties without county
data. D.C.'s statewide totals cannot be divided among its eight ward map units.

Detailed machine-readable audit: `data/early_vote_party_coverage_20261030.json`.
Daily source/category coverage log: `data/early_vote_coverage.txt`.

## Validation

- 80 early-voting tests passed, including real aggregate source fixtures,
  county/state reconciliation, wrong-cycle and future-date rejection,
  last-good retention, conditional HTTP requests, date regression, unknown/tied
  histories, existing-party preservation and collector registration.
- Ruff checks passed for the changed Python files; Node syntax check passed for
  `map_app.js`.
- Browser checks exercised Texas, Louisiana, California and Arkansas against the
  new API output using the actual U.S. early-vote navigation, with no JavaScript
  page errors. Verified geographic shading, county cards, date/basis labels,
  Texas treemap and multiselect. All supplemental county names matched the
  existing boundaries; California's missing Trinity County was left unallocated.
- Before-implementation backups, source downloads, fixture-generation inputs,
  GeoJSON verification results and screenshots are under
  `tmp/early_vote_expansion_2026/`.
- The local server was restarted after confirming there was no active broadcast.
  Live, unmocked API and browser checks then confirmed TX 254, LA 64, CA 57 and
  AR 75 party map units, with no JavaScript page errors. Both new collector lanes
  report `ok`, with their next checks scheduled for October 31. Existing open
  browser tabs should reload to pick up the new JavaScript.
