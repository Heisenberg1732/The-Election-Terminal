**Latest update: the broader 2024-2025 history is now published as version 10. Quantus is 3.12/5 with measured modern-peer bias evidence. See [the current history and automation report](POLL_GRADING_HISTORY_UPDATE.md). The earlier assessment below is retained as a dated audit record.**

# Quantus Insights: published program rating

Published October 30, 2026 as rating version 9. Quantus Insights is now searchable in Poll Grading at http://localhost:8000/polls/grading/silver:859. The broader historical extension remains paused. Only Quantus history was added; all 382 existing pollster scores and weights were verified unchanged.

**Score: 3.02/5, provisional. Accuracy weight: 0.6288x.**

- Nine archived poll records, seven distinct completed contests, two election cycles (2024 and 2025).
- Average absolute margin miss: 4.35 percentage points.
- Root mean squared margin error: 5.90 points.
- Median absolute margin miss: 2.27 points.
- Observed signed error: Republican overstatement of 3.08 margin points on average.
- Sample standard deviation of signed errors: 5.34 points.
- Peer-adjusted house bias is unmeasured: modern comparison-pollster history has not yet been imported. The existing formula uses its ordinary 3.0 prior for the 10% bias component; the observed Republican error is not substituted for that distinct metric.

| Cycle | Poll records | Average absolute margin miss | Observed partisan error |
| --- | ---: | ---: | --- |
| 2024 | 6 | 1.80 points | D+0.11 points |
| 2025 | 3 | 9.46 points | R+9.46 points |

## Individual comparisons

| Source poll date | Contest | Poll D-R margin | Result D-R margin | Absolute miss |
| --- | --- | ---: | ---: | ---: |
| 2024-10-16 | US Pres-G | +0.80 | -1.47 | 2.27 |
| 2024-10-19 | PA Pres-G | -2.10 | -1.70 | 0.40 |
| 2024-10-23 | VA Pres-G | +1.10 | +5.77 | 4.67 |
| 2024-10-27 | MI Pres-G | +0.70 | -1.41 | 2.11 |
| 2024-10-29 | US Pres-G | -0.80 | -1.47 | 0.67 |
| 2024-10-29 | WI Pres-G | -0.20 | -0.86 | 0.66 |
| 2025-10-20 | VA Gov-G | +5.00 | +15.36 | 10.36 |
| 2025-10-27 | NJ Gov-G | +3.00 | +14.36 | 11.36 |
| 2025-11-03 | VA Gov-G | +8.70 | +15.36 | 6.66 |

Source dates retain the archive's published meaning and are not asserted to be verified field-end dates. Positive signed D-R error overstates Democrats; negative signed error overstates Republicans. Errors compare published raw top-two margins, without normalizing the two candidates to 100%.

## Method, scope and sources

The active method is `pollster-grading/accuracy90-bias10-volume-v3`: 90% accuracy (70% MAE and 30% RMSE), 10% measured peer-adjusted political lean where available, with the existing contest-confidence shrinkage and capped survey-volume adjustment. The score is provisional because only seven contest-equivalents are available, below the existing 20-contest threshold. A 0.6288x accuracy multiplier is not a 62.88% probability of being correct.

The [Silver Bulletin raw archive](https://www.natesilver.net/p/pollster-ratings-silver-bulletin) is free to use with attribution. Its raw poll shares were imported; its grades and errors were not adopted. Presidential benchmarks use the [FEC official 2024 results](https://www.fec.gov/documents/5645/2024presgeresults.xlsx). Governor benchmarks use [Virginia official counts](https://va2.elstats.civera.com/api/download_contest/164996_table.csv?split_party=false) and [New Jersey official counts](https://www.nj.gov/state/elections/assets/pdf/election-results/2025/2025-official-general-results-governor.pdf).

This published assessment uses nine archive records through 2025. It supersedes the earlier 3.05 chat estimate based on seven selected comparisons, which included a 2026 Kentucky primary and Virginia lieutenant governor race. Those extra manually researched observations were not inserted into this archive-based rating. Upcoming November 2026 general-election polls are not graded against unknown outcomes. This is not an exhaustive census of every poll Quantus has published.

The all-pollster rehearsal (409 firms, 860 added records, including modern peers) remains isolated in tmp/poll_history_through_2025/rehearsal.sqlite. Its Quantus score of 3.12 is not the live rating. Peer-adjusted bias and the rating may change after the owner resumes the broader import.

## Verification

- 122 focused importer, scoring, historical-pipeline and grading-page tests passed.
- Live directory, detail and aggregate lookup APIs return version 9 with Quantus score 3.02 and multiplier 0.6288.
- Live detail page returns HTTP 200 and includes Quantus Insights and 3.02.
- Existing 382 score/weight/statistical snapshots were checked unchanged.
- The live database was backed up before import at tmp/quantus_publish_20261030/before.sqlite; rating version 8 remains available for rollback. No UI styling or scoring formula was changed.
