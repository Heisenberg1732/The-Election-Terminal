# Weekly municipality source checks

Installed task: `Election Terminal - Weekly Municipality Coverage`.

- Wednesday at **03:00 Eastern**, following daylight saving time. Windows must remain set to Eastern Time.
- Scope: **2026 primary and general elections in Illinois, Michigan, New Jersey and Pennsylvania**.
- Separate low-priority Python process; does not require the Election Terminal server to be running.
- Requests wake from sleep where Windows/hardware permit. Catches up missed runs when available or at login.
- The computer must be powered on, logged into the task owner's account, and online. It cannot run while shut down.
- No Claude/GPT CLI, model calls, API keys, subscriptions or AI credits.
- Opens the local election database **read-only**. Does not import votes, change maps, restart the server or edit another agent's registries.

## What runs

The checker reads current map boundaries, races, candidates and municipality batches. It researches the official sources in `scripts/municipal_weekly_sources.json`, reuses official county sources already discovered by the existing importers, and revisits government-domain leads from the county research index. Search leads retain unverified county attribution. It follows results links within those sites and linked public results vendors, including current Clarity version markers. It stores newly discovered/changed sources for validation.

Requests are sequential, limited to 300 per run, with 15-second timeouts and a 20 MB response limit. Deferred work carries forward, with least-recently-checked sources first; a large backlog may span multiple weekly runs. ETag/Last-Modified headers avoid redownloading unchanged sources where supported. Access blocks, failed downloads and unverified geographic joins remain unresolved; there is no security bypass or guessed allocation of votes. The logon trigger catches up a missed weekly attempt, rather than repeating a completed attempt on every login.

This is a **source-discovery/review job**, not a self-programming scraper. Newly found formats still need a validated adapter or human/agent review before results are imported by the existing loaders. Some counties may not publish usable municipal data; the job does not guarantee that every gap can be filled.

## Results / handoff to the implementation agent

All output is isolated under `output/municipal_weekly_check/`:

- `coverage.json`: current missing municipality/race counts and unverified district applicability.
- `review_queue.json`: discovered documents/feeds/pages, authority links and discovery dates. These are **leads**, not validated votes.
- `state.json`: successful checks, errors, conditional request cache and completion state.
- `runs/`: dated run summaries.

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

When all checks pass, the worker records `complete: true` and disables its scheduled task using the native Windows `schtasks` command. It does not delete any research or election data. Re-run the installer to resume after later data/schema changes; the worker rechecks completeness before stopping again.

## Commands

```powershell
# Coverage only: read-only DB check; writes isolated research report, no network.
.venv\Scripts\python.exe -B -m ingestion.municipal_weekly_check --coverage-only

# Run an extra source check manually.
.venv\Scripts\python.exe -B -m ingestion.municipal_weekly_check

# Install / re-enable the task.
.venv\Scripts\python.exe -B scripts\install_municipal_weekly_task.py

# Inspect the next scheduled run.
Get-ScheduledTaskInfo -TaskName 'Election Terminal - Weekly Municipality Coverage'
```
