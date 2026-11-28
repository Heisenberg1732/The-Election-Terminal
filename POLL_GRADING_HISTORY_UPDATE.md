# Historical poll-grading expansion and January 2027 refresh

Completed October 30, 2026. Application design and the 90% accuracy / 10% peer-adjusted bias score formula are unchanged. Only real published polling and matched outcomes were added; no new opinion-poll results were generated.

## Published history through the 2025 cycle

- Active rating version: **10**, cutoff October 30, 2026.
- **409 organizations**, **8,189 scorable poll/outcome comparisons**.
- **860** reviewed source records from completed 2024-2025 elections supplement the previous 7,329 comparisons. Nine Quantus records were already present from the targeted update; this resumed run added the other 851.
- Compared with the targeted version 9, **90 existing displayed scores changed** after incorporating the broader evidence; 26 additional organizations now appear.
- **134** added contest benchmarks: 130 in 2024, four in 2025. The 2025 source covers the Virginia and New Jersey governor elections and the FL-6/TN-7 House specials. It is not an exhaustive archive of every 2025 local election.
- Source observations by year: **822 in 2024**, **38 in 2025**.
- All earlier history remains. Prior rating versions and an online SQLite backup from before the update remain available.

Source: [Silver Bulletin free raw polling archive](https://www.natesilver.net/p/pollster-ratings-silver-bulletin), used with attribution. This program computes its own grades rather than importing Silver Bulletin grades. Original workbook: `data/cache/silver_raw_polls_2026.xlsx`, SHA-256 `46186ba8650b5fcd40bce613aafcfb2608a969f91318d2c316845f1dd66a6741`. It was read without modification. Earlier source: FiveThirtyEight raw polls, CC BY 4.0.

The reviewed source identities and official benchmark overrides are in `ingestion/silver_history_review.json`. Exact organization names and reviewed institution-name variants reuse the existing organization. The Washington Post alone remains separate from ABC News/The Washington Post; Gravis Marketing/Kaplan Strategies remains separate from Gravis Marketing. No fuzzy matching merges firms. The documented OH Predictive Insights/Noble rename was checked against the firm's [own announcement](https://www.noblepredictiveinsights.com/post/noble-predictive-insights-formerly-o-h-predictive-insights-announces-new-website-launch).

Where available, rounded source benchmarks were replaced consistently across all firms using the [FEC official presidential workbook](https://www.fec.gov/documents/5645/2024presgeresults.xlsx), [Virginia governor official counts](https://va2.elstats.civera.com/api/download_contest/164996_table.csv?split_party=false) and [New Jersey official counts](https://www.nj.gov/state/elections/assets/pdf/election-results/2025/2025-official-general-results-governor.pdf). Other source outcome shares retain their published precision. Source poll dates are preserved as source dates, not relabelled as independently verified field-end dates.

### Exclusions disclosed

- Three rows labelled 2024 actually describe 2022 elections; election dates, rather than the incorrect year labels, keep them outside the supplement.
- Three Alaska House questions mix first-choice and ranked-choice final results under one race ID. They remain quarantined pending original-question review.
- Three additional rows have candidate shares totalling over 100%: source IDs 12282 and 12283 (Washington Senate outcome totals) and 11518 (Michigan Republican presidential primary poll responses). These were not silently normalized.
- The archive does not cover every local race, legislature or ballot measure, and it does not contain every poll published by every organization.

### Quantus after the broader update

**3.12/5 provisional**, **0.6475x accuracy multiplier**, nine polls across seven completed contests. MAE remains **4.35 points**, RMSE **5.90 points**, and observed average error **R+3.08 points**. Modern peers now support a measured peer-adjusted lean of **+0.2543** on the existing -1 Democratic to +1 Republican scale. This lean is a separate statistic from raw partisan error. Adding that peer evidence changes the earlier targeted 3.02 score to 3.12 without changing the underlying Quantus poll errors.

## Automated 2026 midterm grading

**First scheduled run: January 1, 2027 at 12:10 a.m. Eastern (05:10 UTC).**

- Windows task **Election Terminal - 2026 Poll Score Refresh** is installed under the interactive **Micha** account at Limited run level. Its registered next-run time was checked as `2027-01-01 00:10:00` local.
- It runs ordinary local Python through `.venv/Scripts/pythonw.exe`; no AI API, Claude CLI, model credits or paid polling subscription is used.
- Daily retry trigger, login catch-up trigger, StartWhenAvailable and IgnoreNew overlap handling are enabled. The computer must be on and the user logged in; an off/sleeping/logged-out machine catches up at its next available login/run. It does not wake or power on the computer.
- The application also starts the same persistent worker on its next normal restart. This is a fallback to the installed Windows task; the running server was not interrupted. Both entry points share a kernel-owned lock.
- The safe pre-January task test returned **exit code 0**, wrote status `scheduled`, and created **zero 2026 grading outcomes**.

### What the January job does

1. Reads stored raw polls tied to real 2026 races: federal races, statewide races, ballot measures and state-legislative races where comparable data exist. It checks each race's own election date, primary/general stage, candidates and vote basis.
2. Requires the latest candidate totals to be provider-final, fully reported, complete for the ballot candidates, from a coherent batch, and followed by a post-election canvass check. A winner call, a mathematical projection or 100% reporting alone is insufficient. A later non-final correction blocks using an older final snapshot.
3. Compares poll shares with the actual top-two finishers by exact candidate ID. Published official vote shares retain their original denominator; no partial county sum or two-candidate normalization substitutes for a missing result.
4. Deduplicates identical releases conservatively using organization, source URL, field-end date, sample/population and geography. Conflicting variants remain excluded. One shared fielding across multiple contests does not multiply survey-volume evidence.
5. For national generic-ballot polling, requires all 435 regular House districts and full candidate/write-in denominator coverage before calculating the national party vote. It never substitutes a partial national total or Senate vote. Approval/favorability polls have no matching election outcome and are not graded as election forecasts.
6. Imports matched evidence and publishes a new rating version atomically. It retains the previous version and makes a SQLite backup before its first 2026 publication. Raw election polls/results used elsewhere in the application are not changed.
7. Leaves unresolved races pending and retries daily. Settled data are watched through February 1 for corrections; unresolved targets continue to retry. Identical evidence produces no duplicate historical records or rating versions. Failures retry after an hour and preserve the last good version.

The standalone task recalculates from data saved by the program's normal polling/result collectors. It does not independently assert legal certification, fetch a paid results feed or fabricate missing returns. If a provider has not supplied final data or cannot establish a comparable vote basis, that target remains explicitly pending or excluded. Unsupported ranked-choice and multi-member questions are not forced into a two-candidate comparison.

Configuration: `ingestion/poll_score_refresh_schedule.json`. Persistent status: `data/poll_score_refresh_2026.json`. Audit evidence after publication: `data/poll_score_refresh_history/version_<id>.json`. Registered-task XML: `data/poll_score_refresh_task.xml`. Worker: `app/services/poll_score_refresh.py`; matching/import: `ingestion/archive_completed_2026_polls.py`.

## Validation

- **167 focused tests passed** across historical import, grading, grading pages, job supervision and polling scheduling. Tests use synthetic fixtures, never future election results or paid live endpoints.
- Verified exact Eastern due time, no early database access, missed-run catch-up, kernel locking, unchanged-evidence idempotency, recovery after a lost checkpoint, non-final/latest-correction rejection, missing-result checks, duplicate variants, partial national total rejection, correction updates, and rollback on publication failure.
- Ruff passed for changed Python files, including app/main.py.
- Live APIs return version 10 and 409 organizations; the Quantus directory response returns 3.12.
- A read-only matching preflight against today's saved data took **0.237 seconds**: 24 already-final comparisons were identifiable, while 274 result targets (mostly upcoming general elections) remained pending. This was an observation of today's data, not a November/January coverage forecast, and no 2026 history was published early.

Before-update database backup: `tmp/poll_history_resumed_20261030/before.sqlite`. Import/publication counts: `tmp/poll_history_resumed_20261030/published.json`.
