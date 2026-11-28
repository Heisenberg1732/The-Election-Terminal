# Early Voting Map: one daily collector, no Claude

The Early Voting Map's data is collected by ordinary local Python (`app/services/early_vote_collector.py`): HTTP + CSV/TSV/JSON parsing + arithmetic. **No Claude CLI, SDK/API, agent, browser
agent or OCR is involved**, so a daily run uses no Claude credits (it still uses electricity, network and the computer being on).

## Normal case: the app does it
While `start_server.bat` / uvicorn is running, `jobs.spawn_loop("early_vote", ...)` checks every source once per 24 hours (per-source clocks in `data/early_vote_state.json`), retries only what
failed after 30 and 120 minutes, and catches up after a restart. Nothing else is needed.

## If the server is not always running: one Windows Task Scheduler job
Run the same collector without the UI. It is idempotent (it only runs sources that are due), non-overlapping (`data/early_vote_collector.lock`, shared with the app loop, so the two never write at
once) and can run missed (enable "Run task as soon as possible after a scheduled start is missed"):

```
schtasks /Create /TN "Election Terminal Early Vote" /SC DAILY /ST 07:00 /RL LIMITED /F ^
  /TR "\"C:\Users\Micha\Documents\AI Projects\The Election Terminal\.venv\Scripts\python.exe\" -m app.services.early_vote_collector --once"
```
Set the task's working directory to the project folder ("Start in"). Use it INSTEAD of, or in addition to, the app loop: both are safe because of the lock. A shut-down/offline laptop cannot
update; the next run catches up. An always-on host would need its own cost approval.

`--source official_nc` forces one source even if it is not due. The coverage log is `data/early_vote_coverage.txt`; health is under `early_vote` in `/api/ops/jobs`.
