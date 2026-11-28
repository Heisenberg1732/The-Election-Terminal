"""Pollster grading engine: every number below was calculated by hand (the arithmetic is in the comments). Synthetic comparisons only -- no real firm is graded here."""
import math
from dataclasses import replace
from datetime import date

import pytest

from app.services import pollster_grading_service as g
from app.services.pollster_grading_service import Comparison, GradingError, WeightedInput

CUTOFF = date(2026, 10, 1)
KNOWN = date(2020, 11, 20)


def cmp(firm, contest, cycle, error, survey=None, horizon="0-7", context="USA:president", known=KNOWN, basis="raw_margin"):
    return Comparison(firm, survey or f"{firm}-{contest}", contest, cycle, context, horizon, error, known, basis)


# ---- horizons ------------------------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("days, bucket", [(0, "0-7"), (7, "0-7"), (8, "8-21"), (21, "8-21"), (22, "22-45"), (45, "22-45"), (46, "46-90"), (90, "46-90"), (91, "91-180"), (180, "91-180"), (181, "181+"), (700, "181+")])
def test_horizon_buckets_follow_the_plans_boundaries(days, bucket):
    assert g.horizon_bucket(days) == bucket


def test_horizon_uses_the_field_end_date_and_never_invents_one():
    assert g.horizon_days(date(2024, 10, 30), date(2024, 11, 5)) == 6
    assert g.horizon_days(None, date(2024, 11, 5)) is None and g.horizon_bucket(None) is None
    assert g.horizon_bucket(-1) is None                                              # fielded after the election: not scorable against it


# ---- errors ---------------------------------------------------------------------------------------------------------------------------------------------------------
def test_raw_margin_error_by_hand():
    # poll 52-45 = +7.0 pp; result 50-48 = +2.0 pp; signed = 7 - 2 = 5.0, absolute 5.0, squared 25.0
    e = g.margin_error(0.52, 0.45, 0.50, 0.48)
    assert (e.poll_margin_pp, e.result_margin_pp) == pytest.approx((7.0, 2.0)) and e.signed_pp == pytest.approx(5.0) and e.absolute_pp == pytest.approx(5.0) and e.squared_pp2 == pytest.approx(25.0)
    assert e.basis == "raw_margin"
    assert g.margin_error(0.45, 0.52, 0.48, 0.50).signed_pp == pytest.approx(-5.0)         # signed: the direction of the miss is kept


def test_two_candidate_normalization_is_a_separate_basis():
    # poll .52/.97 - .45/.97 = 7.2165 pp; result .50/.98 - .48/.98 = 2.0408 pp; signed 5.1757
    e = g.margin_error(0.52, 0.45, 0.50, 0.48, normalize_two_candidate=True)
    assert e.signed_pp == pytest.approx(7.2165 - 2.0408, abs=1e-3) and e.basis == "two_candidate_margin"
    assert e.basis != g.margin_error(0.52, 0.45, 0.50, 0.48).basis


def test_missing_values_and_out_of_range_percentages_are_refused_not_treated_as_zero():
    for bad in ((None, 0.4, 0.5, 0.5), (0.52, 0.45, 1.5, 0.48), (52, 45, 0.5, 0.48)):          # points where fractions belong are rejected too
        with pytest.raises(GradingError):
            g.margin_error(*bad)
    with pytest.raises(GradingError):
        g.margin_error(0, 0, 0.5, 0.5, normalize_two_candidate=True)


def test_share_errors_over_a_fixed_choice_universe():
    # errors in points: A -5, B +5, C 0, OTHER 0 -> MAE 10/4 = 2.5, RMSE sqrt(50/4) = 3.5355
    e = g.share_error({"A": 0.40, "B": 0.35, "C": 0.15, "OTHER": 0.10}, {"A": 0.45, "B": 0.30, "C": 0.15, "OTHER": 0.10})
    assert e.mae_pp == pytest.approx(2.5) and e.rmse_pp == pytest.approx(math.sqrt(12.5)) and e.choices == 4


def test_unmatched_choices_reconcile_only_through_a_reported_other_bucket():
    e = g.share_error({"A": 0.5, "B": 0.3, "D": 0.2}, {"A": 0.5, "B": 0.3, "OTHER": 0.2})      # the poll's D folds into its Other, compared with the result's reported Other
    assert e.mae_pp == pytest.approx(0.0) and e.choices == 3
    with pytest.raises(GradingError):
        g.share_error({"A": 0.5, "B": 0.3, "D": 0.2}, {"A": 0.5, "B": 0.5})                    # the result reports no Other: not comparable, not guessed
    with pytest.raises(GradingError):
        g.share_error({"A": 0.5, "B": 0.5}, {"A": 0.5, "B": 0.3, "E": 0.2})


# ---- baselines, leakage, dependence ----------------------------------------------------------------------------------------------------------------------------------
def test_peer_baseline_excludes_the_evaluated_firm_and_is_floored():
    rows = [cmp("F1", "c1", "2020", 2.0), cmp("P1", "c1", "2020", 4.0), cmp("P2", "c2", "2020", 4.0), cmp("P3", "c3", "2020", 0.1)]
    base = g.peer_baselines(rows, exclude_firm="F1")
    assert base[("USA:president", "raw_margin", "0-7")] == pytest.approx((16 + 16 + 0.01) / 3)       # F1's own 2.0 is not in it
    tiny = g.peer_baselines([cmp("P1", "c1", "2020", 0.01)], exclude_firm="F1")
    assert tiny[("USA:president", "raw_margin", "0-7")] == g.VARIANCE_FLOOR_PP2                      # floored, so a tiny baseline cannot explode the ratio


def test_outcomes_unknown_at_the_cutoff_never_train_anything():
    rows = [cmp("F1", "c1", "2020", 2.0), cmp("F1", "c2", "2026", 9.0, known=date(2026, 11, 4))]
    assert [c.contest_id for c in g.eligible(rows, CUTOFF)] == ["c1"]
    peers = [cmp("P", f"c{n}", "2020", 4.0) for n in range(3)] + [cmp("P", "future", "2026", 40.0, known=date(2026, 11, 4))]
    rating = g.rate_firm("F1", "USA:president", rows + peers, CUTOFF)
    assert rating.contests == 1                                                                      # the not-yet-known 2026 outcome (error 9, peers' error 40) is invisible


def test_repeated_trackers_and_variants_of_one_survey_count_once():
    peers = [cmp("P", "c1", "2020", 4.0)]
    one_survey = [cmp("F1", "c1", "2020", 2.0, survey="s1"), cmp("F1", "c1", "2020", 2.0, survey="s1"), cmp("F1", "c1", "2020", 2.0, survey="s1")]
    losses = g.contest_losses(one_survey, g.peer_baselines(peers))
    assert len(losses) == 1 and losses[0].loss == pytest.approx(4 / 16)
    many_waves = [cmp("F1", "c1", "2020", 2.0, survey=f"wave{n}") for n in range(30)]
    assert len(g.contest_losses(many_waves, g.peer_baselines(peers))) == 1                         # thirty waves of one contest are still ONE contest of evidence


# ---- the rating -------------------------------------------------------------------------------------------------------------------------------------------------------
def build_history(f_error, p_error, contests_per_cycle=(9, 8, 8)):
    rows, n = [], 0
    for cycle, count in zip(("2016", "2018", "2020"), contests_per_cycle):
        for _ in range(count):
            n += 1
            rows += [cmp("F1", f"c{n}", cycle, f_error), cmp("P1", f"c{n}", cycle, p_error), cmp("P2", f"c{n}", cycle, p_error)]
    return rows


def test_an_established_firm_is_graded_by_hand():
    # 25 contests over 3 cycles; F1 error 2.0 vs peers 4.0 -> baseline 16, u = 4/16 = .25 each; N_eff = 25
    # Relative error remains diagnostic. MAE=RMS=2 -> accuracy 4.2;
    # 25 independent surveys: volume factor 1+.15/3-.1*(2/3)=.98333.
    # Accuracy 3+.98333*(4.2-3)=4.18; final .9*4.18+.1*3=4.062.
    r = g.rate_firm("F1", "USA:president", build_history(2.0, 4.0), CUTOFF)
    assert r.n_eff == pytest.approx(25.0) and r.contests == 25 and r.cycles == 3
    assert r.relative_error == pytest.approx(math.sqrt((25 * 0.25 + 20) / 45)) and r.grade == 4 and r.status == "ESTABLISHED" and r.grade_score == 4.06 and r.multiplier == pytest.approx(0.8237,abs=.0001)
    assert r.effective_surveys == 25
    assert r.mean_abs_error_pp == pytest.approx(2.0) and r.signed_bias_pp == pytest.approx(2.0) and r.rmse_pp == pytest.approx(2.0)


def test_a_short_record_is_shrunk_and_marked_provisional_never_top_or_bottom():
    # 2 contests, one cycle: adjusted = (2*.25 + 20)/22 = .93182; relative .9653 -> grade 3, PROVISIONAL; a lucky couple of polls cannot earn a 5
    rows = build_history(2.0, 4.0, contests_per_cycle=(2, 0, 0))
    r = g.rate_firm("F1", "USA:president", rows, CUTOFF)
    assert r.grade == 3 and r.status == "PROVISIONAL" and r.relative_error == pytest.approx(math.sqrt(20.5 / 22))
    perfect = g.rate_firm("F1", "USA:president", build_history(0.0, 4.0, contests_per_cycle=(2, 0, 0)), CUTOFF)
    assert perfect.grade != 5                                                                          # even a perfect two-contest record is shrunk toward ordinary


def test_a_firm_with_no_comparable_outcome_is_not_yet_graded_with_the_neutral_multiplier():
    r = g.rate_firm("NEWCO", "USA:president", build_history(2.0, 4.0), CUTOFF)
    assert r.grade is None and r.status == "NOT_YET_GRADED" and r.relative_error is None and r.n_eff == 0 and r.multiplier == g.UNGRADED_MULTIPLIER == 0.65


def test_large_absolute_misses_reduce_grades_and_contexts_never_mix():
    weak = g.rate_firm("F1", "USA:president", build_history(8.0, 4.0), CUTOFF)
    assert weak.grade == 2 and weak.relative_error == pytest.approx(math.sqrt(120 / 45)) and weak.grade_score == 1.87 and weak.multiplier == pytest.approx(0.4131)
    extreme = g.rate_firm("F1", "USA:president", build_history(12.0, 4.0), CUTOFF)
    assert extreme.grade == 1 and extreme.grade_score == 1.2
    other = g.rate_firm("F1", "FRA:president", build_history(8.0, 4.0), CUTOFF)                          # no evidence in another country/ballot context: ungraded there
    assert other.grade is None


def test_no_peer_baseline_for_a_horizon_means_that_evidence_is_not_graded():
    rows = [cmp("F1", "c1", "2020", 2.0, horizon="181+")]                                                # no peer has a 181+ record in this context
    assert g.rate_firm("F1", "USA:president", rows, CUTOFF).grade is None


@pytest.mark.parametrize("relative, grade", [(0.7499, 5), (0.75, 4), (0.9499, 4), (0.95, 3), (1.1499, 3), (1.15, 2), (1.3999, 2), (1.40, 1), (3.0, 1)])
def test_grade_boundaries(relative, grade):
    assert g.grade_for(relative) == grade


def test_one_prolific_cycle_cannot_dominate_the_effective_size():
    # 24 contests in a single cycle: each weighs 12/24 = .5 -> sum of weights 12 -> N_eff = 24 * (12/24) = 12 contest-equivalents
    rows = build_history(2.0, 4.0, contests_per_cycle=(24, 0, 0))
    r = g.rate_firm("F1", "USA:president", rows, CUTOFF)
    assert r.n_eff == pytest.approx(12.0) and r.status == "PROVISIONAL"                                  # < 20 effective contests and one cycle
    assert g.kish_effective_size([1.0] * 5) == pytest.approx(5.0)


def test_the_historical_half_life_option_down_weights_old_cycles_without_deleting_them():
    rows = build_history(2.0, 4.0)
    equal = g.rate_firm("F1", "USA:president", rows, CUTOFF)
    decayed = g.rate_firm("F1", "USA:president", rows, CUTOFF, half_life_years=6.0)
    assert decayed.contests == equal.contests == 25 and decayed.n_eff < equal.n_eff


def test_bootstrap_stability_is_deterministic_and_resamples_whole_contests():
    rows = build_history(2.0, 4.0)
    a = g.grade_stability("F1", "USA:president", rows, CUTOFF, resamples=100, seed=7)
    b = g.grade_stability("F1", "USA:president", rows, CUTOFF, resamples=100, seed=7)
    assert a == b and sum(a.values()) == pytest.approx(1.0) and set(a) <= {3, 4, 5}
    assert g.grade_stability("NEWCO", "USA:president", rows, CUTOFF) == {}


# ---- aggregate weighting ----------------------------------------------------------------------------------------------------------------------------------------------
def test_the_plans_worked_example_51_2_percent():
    polls = [WeightedInput({"A": 52.0}, 1.0, 5), WeightedInput({"A": 48.0}, 1.0, 1)]
    assert g.weighted_average(polls)["A"] == pytest.approx((52 + 0.25 * 48) / 1.25) == pytest.approx(51.2)
    assert g.weighted_average(polls, use_accuracy=False)["A"] == pytest.approx(50.0)


def test_equal_or_missing_grades_leave_the_existing_average_unchanged():
    polls = [WeightedInput({"A": 52.0, "B": 40.0}, 0.8, None), WeightedInput({"A": 48.0, "B": 44.0}, 0.5, None)]
    with_accuracy = g.weighted_average(polls)
    assert with_accuracy == pytest.approx(g.weighted_average(polls, use_accuracy=False))              # the common neutral factor cancels
    same_grade = [WeightedInput(p.responses, p.recency_weight, 3) for p in polls]
    assert g.weighted_average(same_grade) == pytest.approx(g.weighted_average(polls, use_accuracy=False))


def test_stronger_grades_gain_influence_at_equal_age_and_existing_age_weights_still_apply():
    equal_age = g.weighted_average([WeightedInput({"A": 60.0}, 1.0, 5), WeightedInput({"A": 40.0}, 1.0, 2)])["A"]
    assert equal_age == pytest.approx((60 * 1.0 + 40 * 0.45) / 1.45) and equal_age > 50
    aged = g.weighted_average([WeightedInput({"A": 60.0}, 0.5, 5), WeightedInput({"A": 40.0}, 1.0, 5)])["A"]       # same grade: only the age weights differ
    assert aged == pytest.approx((60 * 0.5 + 40 * 1.0) / 1.5)


def test_a_candidate_missing_from_a_poll_is_not_zero_and_does_not_change_other_denominators():
    polls = [WeightedInput({"A": 50.0, "B": 30.0}, 1.0, 3), WeightedInput({"A": 40.0}, 1.0, 3)]
    avg = g.weighted_average(polls)
    assert avg["A"] == pytest.approx(45.0) and avg["B"] == pytest.approx(30.0)                          # B averages over the one poll that reported it
    assert g.weighted_average([]) == {} and g.weighted_average([WeightedInput({"A": 1.0}, 0.0, 3)]) == {}   # empty / zero-weight aggregates fail safely


def test_the_multiplier_never_scales_a_share_itself():
    only = g.weighted_average([WeightedInput({"A": 47.0}, 1.0, 1)])
    assert only["A"] == pytest.approx(47.0)                                                            # a lone grade-1 poll still reads its own number, not .25 x 47


def test_unknown_grades_use_the_neutral_prior_never_another_contexts_grade():
    assert g.accuracy_multiplier(None) == 0.65 and g.accuracy_multiplier(3) == 0.65 and g.accuracy_multiplier(5) == 1.0 and g.accuracy_multiplier(1) == 0.25


def test_rate_all_equals_rating_each_firm_separately():
    rows = build_history(2.0, 4.0) + [cmp("P3", f"x{n}", "2020", 5.0, context="USA:senate") for n in range(5)] + [cmp("F1", f"x{n}", "2020", 3.0, context="USA:senate") for n in range(5)]
    everything = {(r.firm_id, r.context): r for r in g.rate_all(rows, CUTOFF)}
    for (firm, context), rating in everything.items():
        alone = g.rate_firm(firm, context, rows, CUTOFF)
        assert (rating.grade, rating.status, rating.contests) == (alone.grade, alone.status, alone.contests)
        assert rating.relative_error == pytest.approx(alone.relative_error) if alone.relative_error is not None else rating.relative_error is None
    assert ("F1", "USA:president") in everything and ("F1", "USA:senate") in everything and everything[("F1", "USA:president")].grade == 4


# ---- one overall rating per firm + political lean ---------------------------------------------------------------------------------------------------------------------
def dcmp(firm, contest, error, sign=1, context="USA:Sen-G", cycle="2020"):
    return Comparison(firm, f"{firm}-{contest}", contest, cycle, context, "0-7", error, KNOWN, "raw_margin", sign)


def test_rate_overall_gives_one_rating_per_firm_across_kinds_of_election():
    rows = []
    for n in range(6):
        for firm, err in (("A", 1.0), ("B", 3.0)):
            rows.append(dcmp(firm, f"sen{n}", err, context="USA:Sen-G"))
            rows.append(dcmp(firm, f"gov{n}", err, context="USA:Gov-G"))
    ratings = g.rate_overall(rows, CUTOFF)
    assert sorted((r.firm_id, r.context) for r in ratings) == [("A", "USA:ALL"), ("B", "USA:ALL")]
    by_firm = {r.firm_id: r for r in ratings}
    assert by_firm["A"].contests == 12 and by_firm["A"].surveys == 12                          # Senate and governor contests both count toward the single record
    assert by_firm["A"].relative_error < by_firm["B"].relative_error                          # the more accurate firm grades better


def test_political_lean_is_measured_against_same_race_peers_and_signed_minus_one_is_democratic():
    # In every race firm D polls 4 points more Democratic than the two peers, who agree with each other (error +1 in the Dem direction).
    rows = []
    for n in range(40):
        rows += [dcmp("D", f"r{n}", 5.0), dcmp("P1", f"r{n}", 1.0), dcmp("P2", f"r{n}", 1.0)]
    lean = {r.firm_id: r.political_lean for r in g.rate_overall(rows, CUTOFF)}
    # D effect = 5 - 1 = +4 pts Democratic; peers = 1 - mean(5, 1) = -2 pts each; shrink 40/45
    assert lean["D"] == pytest.approx(-4.0 / 5.0 * 40 / 45) and lean["D"] < 0
    assert lean["P1"] == pytest.approx(2.0 / 5.0 * 40 / 45) and lean["P1"] > 0               # relatively Republican of the pair


def test_a_republican_listed_first_is_flipped_and_clamped_and_unmeasurable_rows_have_no_lean():
    flipped = [dcmp("R", f"r{n}", -9.0, sign=-1) for n in range(40)] + [dcmp("X", f"r{n}", 0.0, sign=-1) for n in range(40)]
    lean = {r.firm_id: r.political_lean for r in g.rate_overall(flipped, CUTOFF)}
    assert lean["R"] == -1.0 and lean["X"] > 0                                                 # Republican listed first: a -9 miss is +9 in the Democratic direction (flipped), clamped to -1
    assert g.political_lean(100.0, 100) == -1.0 and g.political_lean(-100.0, 100) == 1.0        # clamped to the scale
    no_peers = [dcmp("Solo", "r1", 4.0), dcmp("Other", "r2", 4.0), dcmp("Ind", "r3", 4.0, sign=0), dcmp("Ind2", "r3", 2.0, sign=0)]
    assert all(r.political_lean is None for r in g.rate_overall(no_peers, CUTOFF))             # no same-race peer / not a D-vs-R margin: lean unknown, never 0


def test_grade_score_is_continuous_to_the_hundredth_and_rounds_to_the_integer_grade():
    assert g.grade_score(0.50) == 5.0 and g.grade_score(0.65) == 5.0 and g.grade_score(2.0) == 1.0 and g.grade_score(1.65) == 1.0
    assert g.grade_score(0.75) == 4.5 and g.grade_score(0.95) == 3.5 and g.grade_score(1.15) == 2.5 and g.grade_score(1.40) == 1.5
    assert g.grade_score(1.00) == 3.25                                                         # 3.5 - (1.00-0.95)/0.20 * 1.0 = 3.25
    assert g.grade_score(1.30) == pytest.approx(1.5 + (2.5 - 1.5) * (1.40 - 1.30) / 0.25, abs=0.01)   # 1.90
    for rel in (0.60, 0.70, 0.80, 0.90, 1.00, 1.10, 1.20, 1.30, 1.50, 1.60):
        assert round(g.grade_score(rel)) == g.grade_for(rel) and 1.0 <= g.grade_score(rel) <= 5.0
    assert g.grade_score(0.95) > g.grade_score(1.00) > g.grade_score(1.15)                      # strictly falling with error


def test_score_multiplier_is_a_straight_line_from_025_to_100():
    assert g.score_multiplier(1.0) == 0.25 and g.score_multiplier(5.0) == 1.0 and g.score_multiplier(3.0) == 0.625 and g.score_multiplier(0.2) == 0.25 and g.score_multiplier(9) == 1.0
    assert g.score_multiplier(4.12) == pytest.approx(0.8350, abs=0.0001)


def test_accuracy_score_uses_the_requested_90_10_split_by_hand():
    # MAE=1, RMS=2: weighted miss 1.3, accuracy 4.48. Lean=.5:
    # bias component 3.0. .9*4.48 + .1*3 = 4.332 -> 4.33.
    assert g.accuracy_bias_score(1, 2, 0.5, 20) == 4.33
    assert g.accuracy_bias_score(1, 2, -0.5, 20) == 4.33
    neutral = g.accuracy_bias_score(1, 2, 0, 20)
    most_biased = g.accuracy_bias_score(1, 2, 1, 20)
    assert neutral - most_biased == pytest.approx(0.4, abs=0.01)


def test_accurate_biased_pollster_beats_neutral_pollster_with_larger_misses():
    assert g.accuracy_bias_score(1, 1, 1, 25) == 4.24
    assert g.accuracy_bias_score(3, 3, 0, 25) == 3.92
    assert g.accuracy_bias_score(1, 1, 1, 25) > g.accuracy_bias_score(3, 3, 0, 25)


def test_mean_miss_and_error_variability_both_reduce_accuracy():
    assert g.accuracy_bias_score(2, 4, 0, 25) > g.accuracy_bias_score(3, 4, 0, 25)
    # Constant +/-4 and a record with zeros and 16-point outliers both have
    # MAE=4; RMS=8 for the outlier record versus 4 for the consistent record.
    assert g.accuracy_bias_score(4, 4, 0, 25) > g.accuracy_bias_score(4, 8, 0, 25)
    assert g.accuracy_bias_score(10, 10, 0, 25) == 1.4


def test_unknown_lean_is_not_rewarded_as_a_measured_neutral_record():
    assert g.accuracy_bias_score(2, 2, None, 25) == 4.08
    assert g.accuracy_bias_score(2, 2, 0, 25) == 4.28
    assert g.accuracy_bias_score(0, 0, None, 2) == 3.18


def test_absolute_accuracy_cannot_be_inflated_by_inaccurate_peers():
    rows = []
    for n in range(25):
        cycle = str(2016 + 2*(n//9))
        rows += [dcmp('accurate', f'good{n}', 1, sign=0, cycle=cycle, context='USA:Sen-G'),
                 dcmp('good-peers', f'good{n}', .1, sign=0, cycle=cycle, context='USA:Sen-G'),
                 dcmp('inaccurate', f'bad{n}', 6, sign=0, cycle=cycle, context='USA:Gov-G'),
                 dcmp('bad-peers', f'bad{n}', 30, sign=0, cycle=cycle, context='USA:Gov-G')]
    ratings = {r.firm_id:r for r in g.rate_overall(rows, CUTOFF)}
    assert ratings['accurate'].relative_error > ratings['inaccurate'].relative_error
    assert ratings['accurate'].grade_score > ratings['inaccurate'].grade_score
    assert ratings['accurate'].multiplier > ratings['inaccurate'].multiplier


def test_overall_grade_and_multiplier_include_the_same_bias_term():
    rows = [dcmp(firm, f'c{n}', error, cycle=str(2016+2*(n//9)))
            for n in range(25) for firm,error in [('A',1),('B',4)]]
    for r in g.rate_overall(rows,CUTOFF):
        assert r.political_lean is not None
        assert r.grade_score == g.accuracy_bias_score(r.mean_abs_error_pp,r.rmse_pp,r.political_lean,r.n_eff,survey_evidence=r.effective_surveys)
        assert r.grade == g.score_grade(r.grade_score)
        assert r.multiplier == g.score_multiplier(r.grade_score)


@pytest.mark.parametrize('mae,rms,lean,n_eff', [(float('nan'),1,0,25),(1,float('inf'),0,25),(1,1,2,25),(1,1,0,-1)])
def test_invalid_accuracy_statistics_are_rejected(mae,rms,lean,n_eff):
    with pytest.raises(GradingError):
        g.accuracy_bias_score(mae,rms,lean,n_eff)


def test_survey_volume_preserves_the_90_10_split_by_hand():
    # MAE=1, RMS=2 -> accuracy 4.48. 25 effective surveys -> factor .98333.
    # 3+.98333*(4.48-3)=4.45533. With lean .5, bias=3;
    # final .9*4.45533+.1*3=4.3098 -> 4.31.
    assert g.accuracy_bias_score(1,2,.5,25,survey_evidence=25)==4.31
    assert g.accuracy_bias_score(1,2,-.5,25,survey_evidence=25)==4.31
    neutral=g.accuracy_bias_score(1,2,0,25,survey_evidence=25)
    biased=g.accuracy_bias_score(1,2,1,25,survey_evidence=25)
    assert neutral-biased==pytest.approx(.4,abs=.01)


def test_more_scored_surveys_strengthen_good_records_and_reduce_poor_scores():
    for error, direction in [(2,1),(8,-1)]:
        rows=build_history(error,4)
        original=g.rate_firm('F1','USA:president',rows,CUTOFF)
        expanded=rows+[replace(c,survey_id=f'{c.survey_id}-wave{n}') for c in rows if c.firm_id=='F1' for n in range(1,4)]
        more=g.rate_firm('F1','USA:president',expanded,CUTOFF)
        assert original.surveys==25 and more.surveys==100
        assert original.n_eff==more.n_eff==25
        assert original.mean_abs_error_pp==more.mean_abs_error_pp==error
        assert original.effective_surveys==25 and more.effective_surveys==100
        assert direction*(more.grade_score-original.grade_score)>0
        assert direction*(more.multiplier-original.multiplier)>0
        assert abs(more.grade_score-original.grade_score)<.2


def test_volume_does_not_stop_at_twenty_contests_and_small_records_are_cautious():
    good=[g.accuracy_bias_score(2,2,None,25,survey_evidence=n) for n in [5,50,500]]
    poor=[g.accuracy_bias_score(8,8,None,25,survey_evidence=n) for n in [5,50,500]]
    assert good==[4.00,4.11,4.22] and poor==[1.91,1.84,1.77]
    assert g.accuracy_bias_score(2,2,None,2,survey_evidence=2)<g.accuracy_bias_score(2,2,None,2)
    near_limit=g.accuracy_bias_score(2,2,None,25,survey_evidence=1_000_000)
    assert near_limit==4.24                         # cannot produce an unlimited volume bonus


def test_duplicate_questions_and_multi_race_samples_cannot_inflate_survey_evidence():
    rows=build_history(2,4)
    one=g.rate_firm('F1','USA:president',rows,CUTOFF)
    duplicated=rows+[c for c in rows if c.firm_id=='F1']*3
    assert g.rate_firm('F1','USA:president',duplicated,CUTOFF)==one
    shared=[replace(c,survey_id='one-fielded-sample') if c.firm_id=='F1' else c for c in rows]
    rating=g.rate_firm('F1','USA:president',shared,CUTOFF)
    assert rating.surveys==1 and rating.effective_surveys==1


def test_one_tracker_flood_cannot_borrow_the_other_contests_survey_caps():
    rows=build_history(2,4)
    first=next(c for c in rows if c.firm_id=='F1')
    flooded=rows+[replace(first,survey_id=f'tracker-{i}') for i in range(1000)]
    rating=g.rate_firm('F1','USA:president',flooded,CUTOFF)
    assert rating.surveys==1025 and rating.n_eff==25
    assert rating.effective_surveys==pytest.approx(29)   # 5 for the flooded race + 24 other surveys


def test_survey_evidence_retains_cycle_caps_and_known_outcome_cutoffs():
    rows=build_history(2,4,contests_per_cycle=(24,0,0))
    rating=g.rate_firm('F1','USA:president',rows,CUTOFF)
    assert rating.effective_surveys==rating.n_eff==12
    future=[cmp('F1','future','2026',0,survey=f'future-{i}',known=date(2026,11,4)) for i in range(50)]
    assert g.rate_firm('F1','USA:president',rows+future,CUTOFF)==rating


@pytest.mark.parametrize('evidence',[-1,float('nan'),float('inf')])
def test_invalid_survey_evidence_is_rejected(evidence):
    with pytest.raises(GradingError):
        g.accuracy_bias_score(2,2,None,25,survey_evidence=evidence)
