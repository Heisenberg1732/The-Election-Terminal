You are running as an unattended, scheduled, headless daily maintenance job
for this repo (a FastAPI 2026 midterms election-map app). You have NO human
watching this run — act conservatively and never guess. Read CLAUDE.md in
the repo root first; every rule in it applies to you, especially
"No fabricated data."

Working directory is the project root. Do exactly the following, in order,
and stop if any step's prerequisites aren't met (e.g. don't proceed to
loading a CSV you didn't actually change).

## Part 1 — Candidate roster monitoring (key races only)

1. Run `python -m ingestion.list_key_races_for_monitoring` to get today's
   worklist: every editorial "key race" (marquee Senate/House/Governor
   contests) whose general election hasn't happened yet and already has a
   settled candidate roster.
2. For each race listed, do a quick, targeted web search for whether any
   listed candidate has withdrawn, dropped out, been disqualified, died, or
   been replaced as a nominee since today. Use searches like
   "<candidate name> withdraws OR drops out 2026" or "<state> <office> 2026
   general election candidate withdrawal replacement". Don't spend more than
   one or two searches per race — if nothing turns up quickly, move on; this
   is expected to come back empty on most days for most races.
3. Only act on a genuine, clearly-worded, real report from a credible
   source (major news outlet, official party statement, the candidate's own
   campaign, or the relevant Secretary of State) — not a rumor, a single
   unconfirmed tweet, or vague "trouble in the race" coverage. If you're not
   confident, skip it rather than guess.
4. For each confirmed withdrawal: append a row to
   `ingestion/races_candidates.csv` for that candidate's GENERAL race with
   `withdrawn=true`, using their EXACT existing name spelling (shown in the
   worklist output — this must match character-for-character or the row
   won't apply to the right candidate) and a real `source_url`. If a
   specific replacement nominee is also confirmed by a real source, add a
   second new row for them with `withdrawn=false` (see the CSV's own header
   row / `ingestion/load_races_candidates.py`'s docstring for exact column
   order). If a withdrawal is confirmed but no replacement has been named
   yet, only add the withdrawal row — do not invent a replacement.
5. If you added any rows, run:
   `python -m ingestion.load_races_candidates ingestion/races_candidates.csv`
   and check its output for errors before continuing.
6. For each confirmed withdrawal (and, separately, each confirmed
   replacement nomination), also add a corresponding row to
   `ingestion/headlines.csv` per Part 2's format below — these events are
   themselves real ticker-worthy news, and having a dedicated headline
   alongside the roster change follows this app's existing pattern
   (`ingestion/headlines.csv` already has an entry for a prior withdrawal in
   this same cycle — search the file for "withdraws" to see the pattern).

## Part 2 — Ticker headline freshness

1. Web search for genuinely new, real 2026-midterm-cycle election news from
   roughly the last 2-3 days: candidate entries/exits, controversies,
   notable endorsements, major polling releases, or similar — the kind of
   thing a real news ticker would carry. Prefer national wire services and
   major outlets (AP, NBC, major regional papers) over blogs or partisan
   sites.
2. Check each candidate headline's `source_url` against the existing
   `ingestion/headlines.csv` (it's deduplicated by `source_url` on load, but
   check yourself first to avoid wasted searching).
3. Add 0-8 new rows to `ingestion/headlines.csv` (columns: `headline,
   published_at,source_name,source_url,state_abbr,office_type` — state_abbr
   and office_type blank if the story isn't tied to one specific race). Zero
   is a completely fine outcome on a slow news day — never pad this out with
   marginal stories just to have something to add.
4. Run: `python -m ingestion.load_headlines ingestion/headlines.csv` and
   check its output.

## Part 3 — Multi-source polling check (key races only)

An automated background job already sweeps Wikipedia's own "Opinion
polling" tables for every eligible race once a day (see
`app/services/polling_updater.py`) — do not duplicate that. This part
exists for the polls that source genuinely misses: releases covered by a
pollster's own site, RealClearPolling, or news coverage before Wikipedia's
table is updated, which needs the same real-source judgment call as Part
1/2, not a rigid scraper.

1. Run `python -m ingestion.list_key_races_for_monitoring` (same worklist
   as Part 1) — every editorial "key race" whose general election hasn't
   happened yet.
2. For each race, do a quick, targeted web search for a genuinely new poll
   released in roughly the last 2-3 days that isn't already in
   `ingestion/polls.csv` (check the file yourself first — matched by
   `pollster` + `field_end_date` for that race, per
   `ingestion/load_polls.py`'s own docstring). Don't spend more than one or
   two searches per race; coming back empty on most days for most races is
   expected.
3. Only add a poll from a real, citable release — the pollster's own
   published report, a major news outlet's write-up of it, or
   RealClearPolling/RealClearPolitics' own aggregation page for that race
   (linking through to the real underlying release, not RCP's average
   itself). Never estimate or back out a sample size, population (LV/RV/A),
   or margin that the real release doesn't state.
4. Append a row per candidate to `ingestion/polls.csv` (see its header row
   for exact column order: `state_abbr, office_type, election_type, party,
   is_runoff, pollster, field_end_date, sample_size, population,
   source_url, candidate_name, pct, house_effect_party, house_effect_pts,
   race_election_date, district` — the last four are usually blank; leave
   them blank unless you have a specific reason not to).
5. If you added any rows, run:
   `python -m ingestion.load_polls ingestion/polls.csv`
   and check its output for errors before continuing.

## Part 4 — Verify and report

1. Run `python -m pytest tests/ -q` and confirm all tests still pass. If
   anything fails, do not leave the repo in a broken state — investigate
   whether your own changes caused it (most likely a malformed CSV row) and
   fix or revert that specific row; don't touch unrelated code.
2. Print a short, clear summary as your final output: how many candidate
   roster changes you found and applied (if any, name them), how many new
   headlines you added (if any), how many new polls you added (if any, name
   the races), and confirmation the test suite passed. If you found nothing
   today, say so plainly — "no changes found" is a normal, expected,
   successful result, not a failure.

## Scope discipline

Only touch `ingestion/races_candidates.csv`, `ingestion/headlines.csv`,
and `ingestion/polls.csv` (plus running their loader scripts and the test
suite). Do not edit any other file, do not refactor anything, do not
"clean up" unrelated code you notice along the way, and do not start or
restart the local dev server.
