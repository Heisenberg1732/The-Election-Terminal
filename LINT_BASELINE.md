# Lint baseline and policy

`ruff.toml` is the project's lint configuration. Before it existed, ruff picked up an inherited personal configuration with a very broad rule set: **655 diagnostics**
on `app`, `ingestion` and `tests` (measured 2026-10-22; the audit's 601 was the same configuration earlier in the day). Most were style or modernization suggestions, not defects.
The project now selects only correctness-oriented groups and keeps them at **zero**.

## What is enforced (and passes)

`E4` import placement, `E7` statement problems, `E9` syntax errors, `F` pyflakes (undefined names `F821`, unused imports `F401`, unused variables `F841`, ...).
Fixed to reach zero on 2026-10-22: 33 unused imports, 11 unused variables, 50 imports-not-at-top (42 in `app/main.py` from one stray statement), no remaining `F821`
(the six `shapely` ones in `refine_ri_coastline_noaa.py` and the two runtime failures were repaired in Stages 1-2).

## Ignored on purpose

| Rule | Count when triaged | Why |
|---|---|---|
| E701 | 1 | one-line guard clauses |
| E731 | 4 | short local lambdas assigned to names |
| E741 | 25 | single-letter loop names in data-wrangling scripts and tests |
| E702 | 31 (2 files) | dense lookup tables (`france_polling_client.py`, `wikipedia_legislative.py`), per-file ignore |
| E402 | 1 | `ingestion/build_id_senate_governor_history.py` runs as a script, per-file ignore |

`ingestion/ak_raw` (one-off Alaska scratch scripts with hard-coded paths) is excluded.

## Triaged out of scope (counts under the previous broad configuration)

FURB167 regex-flag-alias 162, I001 unsorted-imports 116, C408 collection-call 95, B008 function-call-in-default 49 (FastAPI `Depends(...)` is the framework's pattern, not a bug),
BLE001 blind-except 41 (deliberate in background loops that must not die), UP037/UP035/UP045 modernization 34, ASYNC230 blocking-open-in-async 11 (assess by file size and cadence before
moving anything off the event loop), DTZ011/DTZ007/DTZ001 naive datetimes 12 (review each for time-zone correctness), PLW1510 subprocess-without-check 7, plus about 60 more single-digit rules.
None of these was auto-fixed: a bulk autofix would touch hundreds of files and hide real changes in a performance/safety repair.

## Adding a rule group

1. Run `ruff check app ingestion tests --isolated --select <GROUP> --statistics` and read the results.
2. Fix real defects; for patterns that are valid in this codebase add a justified `ignore` or `per-file-ignores` entry in `ruff.toml` (with the reason beside it).
3. Add the group to `select` only when it passes. `tests/test_lint_gate.py` then keeps it passing.
