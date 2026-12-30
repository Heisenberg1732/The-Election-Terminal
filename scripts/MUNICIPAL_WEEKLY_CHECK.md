# Municipality data check (every 2 days)

Installed task: `Election Terminal - Municipality Data Check (every 2 days)` (replaces the weekly task).

- Every **2 days at 03:00 Eastern** (16, 18, 20 December 2026 ...; the rhythm is `SLOT_ANCHOR`/`SLOT_DAYS` in `ingestion/municipal_weekly_check.py`), following daylight saving time. Windows must remain set to Eastern Time.
- Scope: **every 2026 election in the nine states that have both a county and a municipality map: AR, IL, MI, MN, NJ, NY, OH, PA, WI** -- primaries, generals, runoffs, specials and ballot measures, for every office the app holds (`OFFICES`; the coverage query takes every race of the year in those states).
- At the turn of the year change `"year"` in `scripts/municipal_weekly_sources.json` so the next year's links are followed (links naming any other year are ignored).
- Separate low-priority Python process; does not require the Election Terminal server to be running.
- Requests wake from sleep where Windows/hardware permit. Catches up missed runs when available or at login.
- The computer must be powered on, logged into the task owner's account, and online. It cannot run while shut down.
- **No AI at all** (no model calls, API keys or credits): plain HTTP, at most 300 requests a run, conditional requests, so a run is a few minutes of bandwidth.
- Opens the local election database **read-only**. Does not import votes, change maps, restart the server or edit another agent's registries.

## Read this first: `output/municipal_weekly_check/new_since_last_run.md`

Each run writes the short list of what is **new**: documents first seen this run, pages whose content changed, sources that failed, the share of municipalities with a stored result per state, and the sources that refuse automated requests (**Wisconsin's Elections Commission answers scripts with 403 and is never worked around: open those links by hand**). `new_since_last_run.json` holds the same.

The hand-picked sources in the config (state pages, county pages, the Clarity marker of each event) are asked on every run; the long tail of pages found by following links rotates, least recently checked first, so a backlog is worked through over several runs.

## What runs

The checker reads current map boundaries, races, candidates and municipality batches. It researches the official sources in `scripts/municipal_weekly_sources.json`, reuses official county sources already discovered by the existing importers, and revisits government-domain leads from the county research index. Search leads retain unverified county attribution. It follows results links within those sites and linked public results vendors, including current Clarity version markers. It stores newly discovered/changed sources for validation.

Requests are sequential, limited to 300 per run, with 15-second timeouts and a 20 MB response limit. Deferred work carries forward, with least-recently-checked sources first; a large backlog may span several runs. ETag/Last-Modified headers avoid redownloading unchanged sources where supported. Access blocks, failed downloads and unverified geographic joins remain unresolved; there is no security bypass or guessed allocation of votes. The logon trigger catches up a missed weekly attempt, rather than repeating a completed attempt on every login. The scheduled task no longer stops itself (the flag `--disable-task-on-complete` still exists for a manual setup); new municipality data keeps arriving.

This is a **source-discovery/review job**, not a self-programming scraper. Newly found formats still need a validated adapter or human/agent review before results are imported by the existing loaders. Some counties may not publish usable municipal data; the job does not guarantee that every gap can be filled.

## Results / handoff to the implementation agent

All output is isolated under `output/municipal_weekly_check/`:

- `coverage.json`: current missing municipality/race counts and unverified district applicability.
- `review_queue.json`: discovered documents/feeds/pages, authority links and discovery dates. These are **leads**, not validated votes.
- `state.json`: successful checks, errors, conditional request cache and completion state.
- `runs/`: dated run summaries.
- `new_since_last_run.md` / `.json`: what is new or changed since the previous run (start here).

Use the established municipal importers to validate and load new sources separately. Verify actual election date/stage, office/district/party, candidate identity, all voting methods, suppressed values, exact municipality identity and source sums. Do not restore a precinct-view option or allocate county totals by population/area. Existing data with one race is not proof of coverage of every race.

## Completion and stopping

The worker independently checks the database each run; it does not trust a manually set `complete` flag. Completion requires every candidate in a complete latest municipality/source batch for every applicable in-scope race. Missing rosters, partial reporting, null votes and stale source batches cannot qualify. Genuine numeric zero is allowed.

Statewide contests require all municipalities. District contests require an evidence-backed applicability review so that a race is never incorrectly required in every municipality in the state. After checking the official precinct/district crosswalk, the implementation agent can create `output/municipal_weekly_check/verified_scope.json`:

```json
{
  "races": {
    "<race ID from coverage.json>": {
      "race_signature": "<current race_signature from coverage.json>",
      "municipality_geoids": ["<applicable municipality GEOID>"],
      "evidence_urls": ["https://<official authority>/<verified district-crosswalk>"],
      "reviewed_at": "<ISO review date>"
    }
  }
}
```

The signature binds the review to the race and its current candidate IDs. Changing the roster invalidates it. Unsupported or incomplete applicability never becomes a successful coverage check. Suppressed/unpublished data remains a gap, not a zero or automatic exemption.

When all checks pass, the worker records `complete: true` (the scheduled task keeps running every 2 days; with `--disable-task-on-complete` it would disable itself with `schtasks`). It never deletes research or election data.

## Commands

```powershell
# Coverage only: read-only DB check; writes isolated research report, no network.
.venv\Scripts\python.exe -B -m ingestion.municipal_weekly_check --coverage-only

# Run an extra source check manually.
.venv\Scripts\python.exe -B -m ingestion.municipal_weekly_check

# Install / re-enable the task.
.venv\Scripts\python.exe -B scripts\install_municipal_weekly_task.py

# Inspect the next scheduled run.
Get-ScheduledTaskInfo -TaskName 'Election Terminal - Municipality Data Check (every 2 days)'
```
