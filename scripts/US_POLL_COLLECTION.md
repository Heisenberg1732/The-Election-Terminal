# U.S. polling collection

The application's polling scheduler now includes `us_daily`. It checks free
public sources every 24 hours while Election Terminal is running. If a source
fails, the lane retries after six hours; successful sources keep their data.
No Claude/OpenAI calls, tokens, paid API keys, or agent sessions are involved.
When the program is closed, collection pauses and resumes when due after startup.

## Sources and attribution

- [PollResults API](https://pollresults.org/api/): paginated individual Senate,
  House, governor, other-office/ballot-measure, generic-ballot and presidential
  approval surveys. PollResults credits The New York Times as its data source
  and publishes its API data under CC BY 4.0 for free noncommercial use. Retain
  this attribution and the original pollster release links. Normalized data
  and selections in Election Terminal are transformations of that dataset.
- [Economist/YouGov releases](https://yougov.com/en-us/content/the-economist):
  original 2026 topline PDFs for country direction and the most important
  election issue. A differently worded "most important problem" question is
  excluded from the issue series. New topline links are discovered on each run.
- [Gallup politics](https://news.gallup.com/topic/politics.aspx): the reviewed
  [DSA questionnaire](https://news.gallup.com/file/poll/715526/2026_10_13_Party-DSA-MAGA%20Topline%20and%20Tabs.pdf)
  provides actual organization favorability for independent and Democratic
  adults. Sample size stays unknown because subgroup counts are unpublished;
  the national sample is not reused. "Unsure" combines heard-of/no opinion,
  never heard of and refusal. Published rounded percentages are preserved.
  The daily index scan discovers relevant article titles; only the reviewed
  QN57A crosstab layout is imported. Changed layouts require review. This is a
  limited source watch, not a guarantee of discovering every future DSA poll.
- [State Navigate](https://statenavigate.org/): original weighted district
  releases, currently including Pennsylvania HD-131 and HD-142. The collector
  uses the published weighted likely-voter toplines, not raw/unweighted map
  responses or statewide subsamples. An explicitly cited district contest may
  be created with the candidates actually named in the release; that is not a
  certified complete ballot roster. New compatible release links are discovered
  from the publisher homepage.
- Wikipedia cited tables extend the existing coverage to measures, additional
  statewide offices and state chambers when accessible. A 403, 429 or 503
  defers the rest of that host rather than bypassing its controls or repeatedly
  retrying it. Access was inconsistent during verification: some pages worked,
  while others returned 403. Missing articles (404) are coverage gaps rather
  than source outages. The daily supplement allows up to 250 pages with a
  ten-minute budget (an in-progress request may finish afterward), enough for
  the current 206-page roster on a normal run. If bounded, it preserves its
  cursor so later states are checked first on the next run. Work runs in a
  background worker; the application's HTTP server stays available.

Every imported poll retains a source link. No election forecast, national
partisan estimate or unweighted response map is substituted for a race poll.
Many state legislative races have no public poll, and unrecognized candidate
rosters/measure titles are skipped. The collection report records actual
coverage; it does not claim every contest is polled.

## Import safety and operation

The collector validates dates, sample sizes, response percentages, population,
election stage, district and candidate identity before inserting. Ranked-choice
rounds stay separate; mixed-round questions are rejected. Subgroup surveys are
not silently imported as full-electorate surveys. Existing shared survey
identity rules prevent repeated imports and send ambiguous identities to
`data/polling_review_queue.json` for review. Existing polls are retained.
The scheduler serializes the two U.S. polling lanes to prevent overlapping
check-and-insert operations. Do not run a second manual writer concurrently
with the scheduler. A malformed source rolls back its current transaction;
other successful sources remain available.

From the program folder, a manual read-only preview is:

```powershell
.venv\Scripts\python.exe -B -m ingestion.collect_us_polls --dry-run
```

To import with the application stopped, remove `--dry-run`. Optional
`--sections api yougov gallup navigate wikipedia` limits the source set.
`--from-cache` replays reviewed local snapshots and is for maintenance/recovery;
normal daily collection always requests current data.

Inspect `data/us_poll_collection_report.json` for successful sources, inserted
polls, duplicates, errors, unmatched rows and per-office coverage. Persistent
schedule and dataset revision are in `data/polling_state.json`, source
`us_daily`; `/api/ops/jobs` and `/api/polls/revision` expose scheduling health
and data revisions. New data refreshes open polling views through the existing
revision mechanism. Race/approval/generic-ballot averages continue using the
program's existing weighting rules.

Before the initial import, create a consistent SQLite backup with the SQLite
backup API, including committed WAL contents. Initial import reports and the
backup are retained under `data/us_polling_review/` and `data/backups/`.

## UI

The existing polling appearance is retained. Margin-of-error headers, cells,
and inline labels stay on one line. Narrow tables scroll within their existing
container rather than splitting values such as `±3.8` across lines. No polling
error formula was changed.

## Initial import and verification — October 28, 2026

Imported 1,405 additional poll records: 263 race polls, 652 generic-ballot polls,
and 490 topic polls. Topic additions cover approval, country direction,
election issues and DSA organization favorability. These counts are survey
records, not distinct elections. The complete first sweep found 120 readable
supplementary Wikipedia pages and 85 missing article titles; missing titles
are recorded as coverage gaps. The original import report is preserved at
`data/us_polling_review/initial_import_report.json`.

State legislative coverage after import is four polled contests: Pennsylvania
HD-131/HD-142 from the original weighted releases and two existing upper-house
contests from cited tables. This is limited coverage, not a poll for every
district. Per-office coverage counts include both primary and general races.
Unmatched candidate fields and ambiguous survey identities remain excluded.

Validation: 94 targeted tests passed; replaying the reviewed feeds inserted
zero records. Headless Chrome loaded the four topic pages and both new
Pennsylvania district pages without JavaScript errors. At a 390-pixel viewport,
all 626 displayed numeric margin-of-error cells occupied one line without
cell overflow. A visual check confirmed the existing table and bar styling.
The application was restarted to activate the daily scheduler.
