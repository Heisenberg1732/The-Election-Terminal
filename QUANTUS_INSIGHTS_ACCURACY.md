**Latest update: the broader 2024-2025 history is now published as version 10. Quantus is 3.12/5 with measured modern-peer bias evidence. See [the current history and automation report](POLL_GRADING_HISTORY_UPDATE.md). The earlier assessment below is retained as a dated audit record.**

**Update, October 30: the program now publishes 3.02/5 from nine archived 2024-2025 polls. See [the published rating report](QUANTUS_INSIGHTS_PUBLISHED_SCORE.md). The earlier 3.05 research estimate below uses a different, selected sample and is not the live rating.**

# Quantus Insights: provisional polling-accuracy assessment

As of October 30, 2026. This is a limited, independently assembled assessment using the existing program score formula. It has not been published into the application database, and no application code, UI, aliases or active rating versions were changed.

**Provisional score: 3.05 / 5.00 (integer grade 3). Accuracy multiplier: 0.6344x.** This multiplier applies to the accuracy part of a poll weight; it is not a probability of being correct and is not the full aggregate weight after age, sample size and other adjustments.

| Statistic | Value |
| --- | --- |
| Mean absolute margin miss | 4.19 percentage points |
| Root mean squared margin miss | 5.50 points |
| Median absolute margin miss | 3.56 points |
| Mean absolute candidate-share miss (matched two candidates only) | 2.44 points |
| Observed partisan-direction margin error, D/R contests only | R+3.20 points |
| Sample standard deviation of signed D/R errors | 5.09 points |
| Verified comparisons / distinct contests | 7 / 7 |
| Deduplicated state-survey fieldings | 6 |
| Years represented | 2024, 2025, 2026 |
| Effective contest / survey evidence under existing caps | 7 / 6 |
| Same-race, same-horizon peer-adjusted house bias | Not estimated: comparable 2024-26 peer history not assembled |

The observed R+3.20 is the average Republican overstatement relative to election results across six D/R comparisons. It is not an allegation of partisan intent, a sponsor label, a future correction to subtract from every Quantus poll, or the program's separate peer-adjusted political-lean metric. The same-party Kentucky primary does not enter D/R bias.

## Compared polls and outcomes

These are selected, verifiable pre-election observations, not a complete Quantus historical census. There is one scored question per contest in this sample. Repeated releases and alternate leaner scenarios have not been counted as extra independent samples. Virginia governor and lieutenant governor come from the same snap release, so survey-volume evidence counts them once.

| Completed contest | Quantus margin | Official/final margin | Absolute margin miss |
| --- | --- | --- | --- |
| Michigan president 2024 | D+0.70 | R+1.41 | 2.11 |
| Wisconsin president 2024 | R+0.20 | R+0.86 | 0.66 |
| Pennsylvania president 2024 | R+2.10 | R+1.70 | 0.40 |
| New Jersey governor 2025 | D+3.00 | D+14.36 | 11.36 |
| Virginia governor 2025 | D+8.70 | D+15.36 | 6.66 |
| Virginia lieutenant governor 2025 | D+8.00 | D+11.56 | 3.56 |
| Kentucky CD4 Republican primary 2026 | Gallrein+5.20 | Gallrein+9.76 | 4.56 |

### Provenance and comparisons

- **Michigan president 2024**: [poll release](https://drive.google.com/file/d/1KV-ksokyI9Flj6QGUT7CUR2Gia7DYaSi/view), [result source](https://www.fec.gov/documents/5644/2024presgeresults.pdf). Oct 26-28; 844 LV; forced-choice Q10, page 14. No normalization.
- **Wisconsin president 2024**: [poll release](https://drive.google.com/file/d/1CrV9_n8Ei9ll27L9FhcZBOKnOQiuQabr/view), [result source](https://www.fec.gov/documents/5644/2024presgeresults.pdf). Oct 28-29; 637 LV; forced-choice Q8, page 12. No normalization.
- **Pennsylvania president 2024**: [poll release](https://quantusinsights.org/f/quantus-insights-pennsylvania-2024-election-survey-analysis), [result source](https://www.fec.gov/documents/5644/2024presgeresults.pdf). Oct 17-20; 840 LV; published forced-choice decimals, not rounded secondary tables.
- **New Jersey governor 2025**: [poll release](https://drive.google.com/file/d/1zmsKFcLKcFZN8frSvAbIucmNx-z-eoDj/view), [result source](https://www.nj.gov/state/elections/assets/pdf/election-results/2025/2025-official-general-results-governor.pdf). Oct 26-27; 1380 LV. Original initial-ballot chart page 6 is 48-45; article summary 49-46 has the same margin. Leaner-adjusted 49.2-45.9 is a separate variant, not a second poll. Result denominator sums four certified candidates in the official PDF.
- **Virginia governor 2025**: [poll release](https://x.com/QuantusInsights/status/1985508592301052158), [result source](https://historical.elections.virginia.gov/contest/164996). Original pollster announcement obtained through public X oEmbed, archived before the election. 1201 LV. Exact field dates not independently verified; not inferred from publication date. No horizon-specific peer-bias calculation.
- **Virginia lieutenant governor 2025**: [poll release](https://x.com/QuantusInsights/status/1985508592301052158), [result source](https://historical.elections.virginia.gov/contest/164997). Same VA snap release, 1069 respondents to this question. Counted as another contest comparison but not another independent survey sample; field dates unknown.
- **Kentucky CD4 Republican primary 2026**: [poll release](https://ny1.com/content/dam/News/static/pdfs/ky/quantus_gallrein_massie_ky_0513.pdf), [result source](https://votes.decisiondeskhq.com/races/2026-05-19/kentucky-us-house-4-republican-primary). May 11-12; headline ballot (before leaners). DDHQ labels counts certified. State certification page located but its PDF could not be downloaded. The original poll appendix has inconsistent subgroup N/totals; use the release headline, not a reconstructed count. Same-party primary excluded from D/R bias.

Official Virginia machine-readable result downloads: [governor](https://va2.elstats.civera.com/api/download_contest/164996_table.csv?split_party=false), [lieutenant governor](https://va2.elstats.civera.com/api/download_contest/164997_table.csv?split_party=false). The governor row reports Spanberger 1,976,857, Earle-Sears 1,449,586 and 6,897 write-ins; the lieutenant governor row reports Hashmi 1,900,104, Reid 1,505,395 and 8,678 write-ins. All shares use the contest vote total, not ballots cast in another contest.

The NJ official PDF reports 1,896,610 Sherrill, 1,417,705 Ciattarelli, 11,880 Kaplan and 8,164 Kuniansky. Its four certified-candidate totals sum to 3,334,359. That explicitly sourced denominator is used; unlisted write-in totals are not invented.

Original-report precision matters: the Michigan forced-choice question is Harris 49.2 / Trump 48.5, not an exact tie; Wisconsin is Trump 49.1 / Harris 48.9; Pennsylvania publishes Trump 50.3 / Harris 48.2. These forced-choice questions retain their published raw shares and are not renormalized to 100%. They differ from initial multi-candidate ballot questions, limiting comparability. The NJ initial-ballot chart is Sherrill 48 / Ciattarelli 45 (3-point margin); its article summary says 49 / 46 (same margin), while the leaner-adjusted scenario is 49.2 / 45.9 (3.3-point margin). Only one variant is scored.

## Score calculation

Method: `pollster-grading/accuracy90-bias10-volume-v3` from `app/services/pollster_grading_service.py`. The existing pure scoring functions were called directly on this manually assembled sample; the production historical import/publish pipeline was not run.

1. Accuracy miss = 0.70 x 4.18714418 MAE + 0.30 x 5.50278730 RMSE = 4.58183711 points.
2. Raw accuracy component = 5 - 0.4 x miss = 3.16726515 / 5.
3. Existing confidence fraction = 7 / 20 = 0.35. Distinct contests receive the existing cycle cap of 12; none of these years exceeds it. Treating the seven contests as distinct evidence units is the program's existing convention, not proof they are statistically independent.
4. Deduplicated survey evidence = 6; volume saturation = 6 / (6 + 50) = 0.10714286. Positive-accuracy deviation factor, including the small-record discount, = 0.92678571. Adjusted accuracy component = 3.05425663.
5. The 10% peer-adjusted bias component is unknown. The existing formula uses its ordinary 3.0 prior; it does not treat unknown bias as measured zero bias. The measured raw R+3.20 cannot be substituted for a peer-adjusted lean.
6. Final score = round(0.90 x 3.05425663 + 0.10 x 3.0, 2) = **3.05**. Existing continuous multiplier = round(0.25 + 0.1875 x (3.05 - 1), 4) = **0.6344**.

A score close to 3 here is partly a consequence of conservative shrinkage toward the ordinary prior, not strong evidence of average or exceptional reliability. Seven contests are below the existing 20-effective-contest threshold for an established rating. No invented peer baselines, affiliation penalty or additional polls have been used to inflate confidence.

## Coverage limits and additional polls found

- Quantus has a 2024 record, including material under the predecessor name Quantus Polls and News. No 2016-2022 Quantus poll was established in this review. An original [August 2024 Texas release](https://quantus-insights.beehiiv.com/p/trump-and-cruz-lead-comfortably-in) was found but is outside this selected late-cycle sample; its presidential/Senate questions were not silently combined with the later-election sample.
- Original 2024 national final-poll numbers are claimed in later firm reports, but a complete original field-date/release record was not verified here. Forecast models, retrospective accuracy claims and Electoral College forecasts are not treated as fielded polls.
- Additional 2025 NJ waves and earlier VA waves exist. They were not all audited/imported, so this is not a comprehensive all-polls rating.
- A [February 2026 Texas GOP Senate primary report](https://data.ddhq.io/polls/2026/02/27/Quantus-Insights-Texas) was found (Paxton 43, Cornyn 37.6, Hunt 15.7); the report contains an inconsistent publication year on its methodology page. Its certified March first-round outcome was not independently assembled in this assessment. It is excluded rather than matched to the May runoff or a November general election.
- Virginia attorney-general polling was found through secondary tables, but the public original snap announcement response is truncated before that question. It was not reconstructed or scored. The latest official AG result CSV was retrieved separately, but a result alone is not a scorable poll/outcome pair.
- Exact VA snap field dates were not independently established. The original announcement was [archived before polls opened](https://web.archive.org/web/20251104004512/https://twitter.com/QuantusInsights/status/1985508592301052158), establishing a pre-election release. Publication is not presented as field end, and no horizon-specific peer bias is inferred.
- Active 2026 November general-election polling, approval ratings and 2028 hypothetical polls are excluded from election-outcome scoring. Their outcomes are unknown or they have no comparable certified election outcome.
- The KY state certification page was found, but its certification PDF returned HTTP 403. The matched count here uses DDHQ's publicly labelled certified result; it should be cross-checked against the official file before production ingestion.
- The application's currently active rating version 8 uses 7,329 scorable comparisons from a corpus ending in 2023. Quantus is absent from its pollster registry, so inserting this assessment would also require reviewed identity/history records, comparable modern peer data and a newly published rating version. None of that was changed for this request.

## Reproducibility

The exact numeric inputs, vote denominators, per-comparison signed/absolute errors and summary are saved in `tmp/quantus_accuracy/assessment.json`. Original PDFs and reviewed result CSVs are retained in that folder. The calculation verified all shares are within 0-1, candidate votes do not exceed contest totals, margin-error arithmetic reconciles, and repeated VA questions count as one survey. The stored application scoring method and rating multiplier functions were reused unchanged.
