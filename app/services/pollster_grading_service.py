"""Pollster grading engine (improvements.txt 2026-10-22 plan "POLLS DROPDOWN, 1-5 POLLSTER GRADES...", sections 5-9, Stage C).

Pure functions over in-memory records -- no database, no network, no clock -- so every rule can be checked by hand. Nothing here fetches history or decides which
organizations exist; the importers and the reviewed alias table do that. All numeric defaults (horizons, K, grade boundaries, multipliers, caps) are the plan's PROPOSALS for
validation, exposed as parameters/constants, not measured findings.

Pipeline: comparable poll/outcome pairs (`Comparison`) -> absolute mean error and RMS error -> 90% accuracy / 10% measured political-bias score -> grade 1-5 and aggregate
multiplier. Peer-relative error remains a diagnostic and supplies the existing contest/cycle evidence accounting, not the grade. Short records' accuracy scores are pulled
toward an ordinary prior until 20 effective contests; a smaller, diminishing-return survey-volume factor continues beyond that threshold. A firm with no comparable outcome
is "Not yet graded" (never a made-up 1 or 5).

Units: poll/outcome shares are 0-1 fractions at the boundary; errors are in percentage POINTS (a stored .03 gap is 3 points). Raw published responses are scored, never the
app's already corrected averages.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Iterable, Mapping, Sequence

# ---- proposals under validation (plan section 7/9) -----------------------------------------------------------------------------------------------------------------------
HORIZON_BUCKETS = ((0, 7), (8, 21), (22, 45), (46, 90), (91, 180), (181, None))
SHRINKAGE_K = 20.0                       # independent contest-equivalents of prior evidence
VARIANCE_FLOOR_PP2 = 0.25                # positive floor on a peer baseline (squared points) so a tiny baseline cannot explode a ratio
CYCLE_CAP = 12.0                         # one cycle contributes at most this many contest-equivalents (a prolific cycle must not dominate)
ESTABLISHED_MIN_N_EFF = 20.0
ESTABLISHED_MIN_CYCLES = 2
GRADE_BOUNDS = ((0.75, 5), (0.95, 4), (1.15, 3), (1.40, 2))          # relative error below the bound -> that grade; otherwise 1
MULTIPLIERS = {1: 0.25, 2: 0.45, 3: 0.65, 4: 0.85, 5: 1.00}
def score_multiplier(score: float) -> float:
    """The poll weight for a grade score on the continuous 1.00-5.00 scale: a straight line from 0.25 (weakest) to 1.00 (strongest), e.g. 3.00 -> 0.625, 4.12 -> 0.8350."""
    return round(0.25 + 0.1875 * (min(max(score, 1.0), 5.0) - 1.0), 4)


UNGRADED_MULTIPLIER = 0.65               # the neutral prior: matches an ordinary (grade 3) record, so a new firm is neither rewarded nor punished


class GradingError(ValueError):
    pass


# ---- horizons ---------------------------------------------------------------------------------------------------------------------------------------------------------
def horizon_days(field_end: date | None, election: date) -> int | None:
    """Days between the ACTUAL field end date and the election (not the article date). None when the field date is unknown -- no horizon is invented."""
    if field_end is None:
        return None
    return (election - field_end).days


def horizon_bucket(days: int | None) -> str | None:
    if days is None or days < 0:
        return None                      # a poll fielded after the election cannot be scored against it
    for low, high in HORIZON_BUCKETS:
        if days >= low and (high is None or days <= high):
            return f"{low}-{high}" if high is not None else f"{low}+"
    return None


# ---- errors -----------------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class MarginError:
    poll_margin_pp: float
    result_margin_pp: float
    signed_pp: float
    absolute_pp: float
    squared_pp2: float
    basis: str


def margin_error(poll_a: float, poll_b: float, result_a: float, result_b: float, *, normalize_two_candidate: bool = False) -> MarginError:
    """Raw published margin vs the actual margin for the SAME two candidates (fractions in, points out).
    normalize_two_candidate=True compares pA/(pA+pB) with rA/(rA+rB) on BOTH sides; that is a different comparison basis and its errors must not be pooled with raw ones."""
    for name, value in (("poll_a", poll_a), ("poll_b", poll_b), ("result_a", result_a), ("result_b", result_b)):
        if value is None or not 0 <= value <= 1:
            raise GradingError(f"{name} must be a 0-1 fraction, got {value!r} (a missing response is not zero)")
    basis = "raw_margin"
    if normalize_two_candidate:
        if poll_a + poll_b <= 0 or result_a + result_b <= 0:
            raise GradingError("cannot normalize a zero two-candidate total")
        poll_a, poll_b = poll_a / (poll_a + poll_b), poll_b / (poll_a + poll_b)
        result_a, result_b = result_a / (result_a + result_b), result_b / (result_a + result_b)
        basis = "two_candidate_margin"
    poll_margin = 100.0 * (poll_a - poll_b)
    result_margin = 100.0 * (result_a - result_b)
    signed = poll_margin - result_margin
    return MarginError(poll_margin, result_margin, signed, abs(signed), signed * signed, basis)


@dataclass(frozen=True)
class ShareError:
    mae_pp: float
    rmse_pp: float
    choices: int
    basis: str = "choice_shares"


def share_error(poll_shares: Mapping[str, float], result_shares: Mapping[str, float], *, other_label: str | None = "OTHER") -> ShareError:
    """Share MAE/RMSE over a FIXED matched choice universe (multiparty / party-list / measures). A choice present on only one side is reconciled only through a genuinely
    reported comparable Other bucket (`other_label`); otherwise the contest is not comparable and GradingError is raised. Missing is never silently zero."""
    poll, result = dict(poll_shares), dict(result_shares)
    for name, side in (("poll", poll), ("result", result)):
        for key, value in side.items():
            if value is None or not 0 <= value <= 1:
                raise GradingError(f"{name} share for {key!r} must be a 0-1 fraction, got {value!r}")
    extra_poll = [k for k in poll if k not in result and k != other_label]
    extra_result = [k for k in result if k not in poll and k != other_label]
    if extra_poll:
        if other_label is None or other_label not in result:
            raise GradingError(f"poll choices {sorted(extra_poll)} are absent from the result and the result reports no Other bucket to reconcile them")
        poll[other_label] = poll.get(other_label, 0.0) + sum(poll.pop(k) for k in extra_poll)
    if extra_result:
        if other_label is None or other_label not in poll:
            raise GradingError(f"result choices {sorted(extra_result)} are absent from the poll and the poll reports no Other bucket to reconcile them")
        result[other_label] = result.get(other_label, 0.0) + sum(result.pop(k) for k in extra_result)
    keys = sorted(set(poll) & set(result))
    if not keys:
        raise GradingError("no matched choices")
    errors = [100.0 * (poll[k] - result[k]) for k in keys]
    return ShareError(sum(abs(e) for e in errors) / len(errors), math.sqrt(sum(e * e for e in errors) / len(errors)), len(keys))


# ---- records ----------------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Comparison:
    """One scorable poll/outcome pair, already matched on country, election/stage/round, ballot, jurisdiction, boundary vintage, matchup and vote basis."""
    firm_id: str
    survey_id: str                       # one fielded sample (joint releases / syndicated copies share it, so they count once)
    contest_id: str                      # the exact election + ballot + jurisdiction target
    cycle: str                           # e.g. "2020" -- cycles group dependent contests
    context: str                         # country + ballot/metric basis (peer baselines and grades never cross contexts)
    horizon: str                         # bucket label from horizon_bucket
    error_pp: float                      # signed margin error, or the share error on its own basis
    outcome_known_on: date               # when the result was known/certified -- enforces the training cutoff
    basis: str = "raw_margin"
    dem_sign: int = 0                    # +1 when error_pp is (first-listed Democrat) minus (Republican), -1 when the Republican is listed first, 0 when it is not a D-vs-R margin


def eligible(comparisons: Iterable[Comparison], cutoff: date) -> list[Comparison]:
    """Only outcomes known by the rating cutoff may train a grade or a baseline (no target-election leakage)."""
    return [c for c in comparisons if c.outcome_known_on <= cutoff]


# ---- peer baselines ---------------------------------------------------------------------------------------------------------------------------------------------------
def peer_baselines(comparisons: Sequence[Comparison], exclude_firm: str | None = None) -> dict[tuple[str, str, str], float]:
    """Mean squared error (points^2) per (context, basis, horizon), excluding `exclude_firm` so a firm is never judged against itself. Floored."""
    sums: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for c in comparisons:
        if c.firm_id != exclude_firm:
            sums[(c.context, c.basis, c.horizon)].append(c.error_pp * c.error_pp)
    return {key: max(sum(v) / len(v), VARIANCE_FLOOR_PP2) for key, v in sums.items() if v}


# ---- the rating -------------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ContestLoss:
    contest_id: str
    cycle: str
    loss: float                          # mean normalised squared error (1.0 = same as peers)
    weight: float


@dataclass(frozen=True)
class Rating:
    firm_id: str
    context: str
    grade: int | None                    # 1-5, None when not yet graded
    status: str                          # ESTABLISHED | PROVISIONAL | NOT_YET_GRADED
    relative_error: float | None
    n_eff: float
    contests: int
    cycles: int
    surveys: int
    mean_abs_error_pp: float | None
    rmse_pp: float | None
    median_abs_error_pp: float | None
    signed_bias_pp: float | None
    multiplier: float
    cutoff: date
    method_version: str
    grade_score: float | None = None     # the grade to the hundredth (1.00-5.00); None when not yet graded
    political_lean: float | None = None  # -1 leans heavily Democratic ... 0 neutral ... +1 leans heavily Republican (see political_lean())
    effective_surveys: float = 0.0      # deduplicated, contest/cycle-capped survey evidence used in the score; not raw question count


METHOD_VERSION = "pollster-grading/accuracy90-bias10-volume-v3"
ACCURACY_SCORE_WEIGHT = 0.90
BIAS_SCORE_WEIGHT = 0.10
MEAN_MISS_WEIGHT = 0.70
RMS_MISS_WEIGHT = 0.30
WORST_MISS_PP = 10.0                    # explicit scoring scale, not an empirically fitted threshold
NEUTRAL_COMPONENT_SCORE = 3.0
SURVEY_VOLUME_SHARE = 0.15              # at most 15% of accuracy's distance from ordinary; not a blanket score bonus
SMALL_RECORD_DISCOUNT = 0.10           # discount the positive accuracy advantage when evidence is limited
SURVEY_VOLUME_HALF_SATURATION = 50.0    # effective surveys; diminishing returns, not a fitted estimate
MAX_SURVEYS_PER_CONTEST = 5.0
SCORING_NOTE = (
    "Scoring: 90% accuracy (70% mean absolute margin miss, 30% RMS margin miss, including error variability), 10% absolute measured political lean. "
    "Accuracy runs from 5 at zero miss to 1 at 10+ points. Confidence uses up to 20 effective contests plus a modest survey-volume factor with diminishing returns. "
    "Only scored surveys count; duplicate samples count once, each contest contributes at most five survey-equivalents before existing cycle caps. "
    "Limited records receive a small discount to positive accuracy evidence; more evidence modestly strengthens good records and reduces scores for consistently poor records. "
    "Unknown lean uses a middle-score prior, not an assumed neutral lean. Democratic and Republican lean receive the same penalty."
)


def accuracy_bias_score(mean_abs_error_pp: float, rmse_pp: float, lean: float | None, n_eff: float, *, survey_evidence: float | None = None) -> float:
    """Continuous 1-5 score: 90% absolute accuracy, 10% magnitude of political lean.

    RMS captures large misses and variability (RMS^2 = variance + squared mean
    signed error). A smaller mean miss always improves the accuracy component
    with RMS and evidence fixed; easier/harder peers cannot inflate it. Bias
    can change the final score by at most 0.4 points on the four-point range.
    Production supplies deduplicated, contest/cycle-capped survey evidence.
    Volume amplifies accuracy's distance from ordinary by at most 15%, with
    diminishing returns. Small records also discount a positive accuracy
    advantage by up to 10%. It is not a blanket bonus: more evidence pushes
    poor accuracy further down, and good accuracy up, inside the 90% term.
    Omitting survey_evidence retains the previous calculation for callers that
    do not supply this evidence. Missing political lean remains unknown.
    """
    for value in (mean_abs_error_pp, rmse_pp, n_eff):
        if not math.isfinite(value) or value < 0:
            raise GradingError("accuracy statistics and effective evidence must be finite and nonnegative")
    if lean is not None and (not math.isfinite(lean) or not -1 <= lean <= 1):
        raise GradingError("political lean must be finite and between -1 and 1, or unknown")
    miss = MEAN_MISS_WEIGHT * mean_abs_error_pp + RMS_MISS_WEIGHT * rmse_pp
    accuracy = 5.0 - 4.0 * min(miss / WORST_MISS_PP, 1.0)
    confidence = min(n_eff / ESTABLISHED_MIN_N_EFF, 1.0)
    accuracy = NEUTRAL_COMPONENT_SCORE + confidence * (accuracy - NEUTRAL_COMPONENT_SCORE)
    if survey_evidence is not None:
        if not math.isfinite(survey_evidence) or survey_evidence < 0:
            raise GradingError("survey evidence must be finite and nonnegative")
        volume = survey_evidence / (survey_evidence + SURVEY_VOLUME_HALF_SATURATION)
        deviation = accuracy - NEUTRAL_COMPONENT_SCORE
        factor = 1.0 + SURVEY_VOLUME_SHARE * volume
        if deviation > 0:
            factor -= SMALL_RECORD_DISCOUNT * (1.0 - volume)
        accuracy = min(5.0, max(1.0, NEUTRAL_COMPONENT_SCORE + factor * deviation))
    bias = NEUTRAL_COMPONENT_SCORE if lean is None else 5.0 - 4.0 * abs(lean)
    return round(ACCURACY_SCORE_WEIGHT * accuracy + BIAS_SCORE_WEIGHT * bias, 2)


def score_grade(score: float) -> int:
    """Use the displayed score for the integer grade (half up, consistently)."""
    return min(5, max(1, int(score + 0.5)))


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def contest_losses(firm_rows: Sequence[Comparison], baselines: Mapping[tuple[str, str, str], float]) -> list[ContestLoss]:
    """u = error^2 / baseline per comparison -> mean within a survey -> mean within each horizon cell -> mean over horizons -> one loss per contest.
    A repeated tracker release or a second variant of the same sample therefore cannot enlarge the firm's evidence. Missing horizons are simply absent, not perfect."""
    by_contest: dict[str, dict[str, dict[str, list[float]]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    cycle_of: dict[str, str] = {}
    for c in firm_rows:
        baseline = baselines.get((c.context, c.basis, c.horizon))
        if baseline is None:
            continue                     # no credible peer evidence for this cell: not graded here (no U.S. threshold imported)
        by_contest[c.contest_id][c.horizon][c.survey_id].append(c.error_pp * c.error_pp / baseline)
        cycle_of[c.contest_id] = c.cycle
    losses = []
    for contest_id, horizons in by_contest.items():
        horizon_means = [_mean([_mean(per_variant) for per_variant in surveys.values()]) for surveys in horizons.values()]
        losses.append(ContestLoss(contest_id, cycle_of[contest_id], _mean(horizon_means), 1.0))
    return losses


def apply_cycle_caps(losses: Sequence[ContestLoss], cycle_cap: float = CYCLE_CAP, half_life_years: float | None = None, as_of_year: int | None = None) -> list[ContestLoss]:
    """Equal weight per contest, scaled down within a cycle that exceeds `cycle_cap` contest-equivalents. Optional completed-election recency (half-life in years, relative to
    `as_of_year`): a documented alternative to equal-cycle weighting; it never removes a record."""
    per_cycle: dict[str, int] = defaultdict(int)
    for item in losses:
        per_cycle[item.cycle] += 1
    capped = []
    for item in losses:
        weight = min(1.0, cycle_cap / per_cycle[item.cycle])
        if half_life_years and as_of_year is not None and item.cycle.isdigit():
            weight *= 0.5 ** (max(0, as_of_year - int(item.cycle)) / half_life_years)
        capped.append(ContestLoss(item.contest_id, item.cycle, item.loss, weight))
    return capped


def kish_effective_size(weights: Sequence[float]) -> float:
    """Kish effective sample size of the contest weights, scaled by the share of evidence the weights keep (sum of weights / number of contests): equal weights below the
    cycle cap give the contest count; a cycle capped to half weight contributes half as much; older evidence under a recency half-life counts for less."""
    total = sum(weights)
    squares = sum(w * w for w in weights)
    return (total * total) / squares * (total / len(weights)) if squares > 0 else 0.0


def effective_survey_size(firm_rows: Sequence[Comparison], capped_losses: Sequence[ContestLoss]) -> float:
    """Survey evidence without rewarding duplicate questions or tracker volume.

    Each contest contributes at most five unique survey-equivalents, scaled by
    its existing cycle/recency weight. A sample asking about multiple races is
    counted at most once overall (its largest allocation, never their sum).
    Callers pass only comparisons that have a usable peer baseline/outcome.
    """
    weights = {item.contest_id: item.weight for item in capped_losses}
    surveys: dict[str, set[str]] = defaultdict(set)
    for c in firm_rows:
        if c.contest_id in weights:
            surveys[c.contest_id].add(c.survey_id)
    contributions: dict[str, float] = {}
    for contest, ids in surveys.items():
        contribution = weights[contest] * min(1.0, MAX_SURVEYS_PER_CONTEST / len(ids))
        for survey_id in ids:
            contributions[survey_id] = max(contributions.get(survey_id, 0.0), contribution)
    return sum(contributions.values())


def grade_score(relative_error: float) -> float:
    """Legacy peer-relative diagnostic scale; published grades use accuracy_bias_score.
    The same scale as grade_for but continuous: straight lines between the grade boundaries, which sit at x.5.
    0.75 -> 4.5, 0.95 -> 3.5, 1.15 -> 2.5, 1.40 -> 1.5, held to 1.00-5.00 (5.00 at 0.65 or better, 1.00 at 1.65 or worse)."""
    points = ((0.65, 5.0), (0.75, 4.5), (0.95, 3.5), (1.15, 2.5), (1.40, 1.5), (1.65, 1.0))
    if relative_error <= points[0][0]:
        return 5.0
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if relative_error <= x1:
            return round(y0 + (y1 - y0) * (relative_error - x0) / (x1 - x0), 2)
    return 1.0


def grade_for(relative_error: float) -> int:
    for bound, grade in GRADE_BOUNDS:
        if relative_error < bound:
            return grade
    return 1


def _rate_from_rows(firm_id: str, context: str, mine: Sequence[Comparison], baselines: Mapping[tuple[str, str, str], float], cutoff: date, k: float, half_life_years: float | None, *, lean: float | None = None) -> Rating:
    errors = [c.error_pp for c in mine]
    stats = {
        "mean_abs_error_pp": _mean([abs(e) for e in errors]) if errors else None,
        "rmse_pp": math.sqrt(_mean([e * e for e in errors])) if errors else None,
        "median_abs_error_pp": _median([abs(e) for e in errors]) if errors else None,
        "signed_bias_pp": _mean(errors) if errors else None,
        "surveys": len({c.survey_id for c in mine}),
    }
    losses = contest_losses(mine, baselines)
    if not losses:
        return Rating(firm_id, context, None, "NOT_YET_GRADED", None, 0.0, 0, 0, **stats, multiplier=UNGRADED_MULTIPLIER, cutoff=cutoff, method_version=METHOD_VERSION)
    capped = apply_cycle_caps(losses, half_life_years=half_life_years, as_of_year=cutoff.year)
    weights = [item.weight for item in capped]
    n_eff = kish_effective_size(weights)
    mean_loss = sum(i.loss * i.weight for i in capped) / sum(weights)
    adjusted = (n_eff * mean_loss + k * 1.0) / (n_eff + k)
    relative = math.sqrt(adjusted)
    cycles = len({i.cycle for i in capped})
    established = n_eff >= ESTABLISHED_MIN_N_EFF and cycles >= ESTABLISHED_MIN_CYCLES
    usable = [c for c in mine if (c.context, c.basis, c.horizon) in baselines]
    survey_evidence = effective_survey_size(usable, capped)
    score = accuracy_bias_score(stats["mean_abs_error_pp"], stats["rmse_pp"], lean, n_eff, survey_evidence=survey_evidence)
    grade = score_grade(score)
    return Rating(firm_id, context, grade, "ESTABLISHED" if established else "PROVISIONAL", relative, n_eff, len(capped), cycles, **stats,
                  multiplier=score_multiplier(score), cutoff=cutoff, method_version=METHOD_VERSION, grade_score=score, political_lean=lean, effective_surveys=survey_evidence)


def rate_firm(firm_id: str, context: str, all_rows: Sequence[Comparison], cutoff: date, *, k: float = SHRINKAGE_K, half_life_years: float | None = None) -> Rating:
    """The rating of one firm in one context from every comparison known by `cutoff`."""
    in_context = [c for c in eligible(all_rows, cutoff) if c.context == context]
    mine = [c for c in in_context if c.firm_id == firm_id]
    effect = house_effects(in_context).get(firm_id)
    return _rate_from_rows(firm_id, context, mine, peer_baselines(in_context, exclude_firm=firm_id), cutoff, k, half_life_years,
                           lean=political_lean(*effect) if effect else None)


def rate_all(all_rows: Sequence[Comparison], cutoff: date, *, k: float = SHRINKAGE_K, half_life_years: float | None = None) -> list[Rating]:
    """Every (firm, context) rating at once. Same result as calling rate_firm for each pair, but peer baselines are leave-one-firm-out from running sums instead of
    re-scanning every row per firm."""
    known = eligible(all_rows, cutoff)
    by_context: dict[str, list[Comparison]] = defaultdict(list)
    for c in known:
        by_context[c.context].append(c)
    ratings: list[Rating] = []
    for context, rows in by_context.items():
        effects = house_effects(rows)
        total: dict[tuple[str, str, str], list[float]] = defaultdict(lambda: [0.0, 0])
        per_firm: dict[str, dict[tuple[str, str, str], list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
        mine_by_firm: dict[str, list[Comparison]] = defaultdict(list)
        for c in rows:
            key = (c.context, c.basis, c.horizon)
            total[key][0] += c.error_pp * c.error_pp
            total[key][1] += 1
            per_firm[c.firm_id][key][0] += c.error_pp * c.error_pp
            per_firm[c.firm_id][key][1] += 1
            mine_by_firm[c.firm_id].append(c)
        for firm_id, mine in mine_by_firm.items():
            baselines = {}
            for key, (s, n) in total.items():
                fs, fn = per_firm[firm_id].get(key, (0.0, 0))
                if n - fn > 0:
                    baselines[key] = max((s - fs) / (n - fn), VARIANCE_FLOOR_PP2)
            effect = effects.get(firm_id)
            ratings.append(_rate_from_rows(firm_id, context, mine, baselines, cutoff, k, half_life_years,
                                          lean=political_lean(*effect) if effect else None))
    return ratings


OVERALL_CONTEXT = "USA:ALL"
LEAN_FULL_SCALE_PP = 5.0                 # a firm averaging this many points more Democratic (or Republican) than same-race peers scores -1 (or +1)
LEAN_SHRINK_CONTESTS = 5.0               # a short record is pulled toward 0: lean *= n / (n + this)


def house_effects(rows: Sequence[Comparison]) -> dict[str, tuple[float, int]]:
    """{firm: (mean Democratic-direction miss relative to OTHER firms on the same race and horizon, races measured)}. Measuring against same-race peers removes the miss every
    firm shared (a whole-cycle polling error is not one firm's lean). Rows that are not a D-vs-R margin, or that have no peer on the same race and horizon, are not measured."""
    cells: dict[tuple[str, str], list[Comparison]] = defaultdict(list)
    for c in rows:
        if c.dem_sign:
            cells[(c.contest_id, c.horizon)].append(c)
    per_firm: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for (contest_id, _horizon), members in cells.items():
        total = sum(c.error_pp * c.dem_sign for c in members)
        own: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
        for c in members:
            own[c.firm_id][0] += c.error_pp * c.dem_sign
            own[c.firm_id][1] += 1
        for c in members:
            firm_sum, firm_count = own[c.firm_id]
            peer_count = len(members) - firm_count
            if peer_count:
                per_firm[c.firm_id].append((contest_id, c.error_pp * c.dem_sign - (total - firm_sum) / peer_count))
    return {firm: (_mean([v for _, v in items]), len({cid for cid, _ in items})) for firm, items in per_firm.items()}


def political_lean(effect_pp: float, contests: int) -> float:
    """House effect (points more Democratic than peers, + = Democratic) -> lean on -1 (heavily Democratic) .. +1 (heavily Republican), shrunk toward 0 for short records."""
    raw = -effect_pp / LEAN_FULL_SCALE_PP * (contests / (contests + LEAN_SHRINK_CONTESTS))
    return max(-1.0, min(1.0, raw))


def rate_overall(all_rows: Sequence[Comparison], cutoff: date, *, k: float = SHRINKAGE_K, half_life_years: float | None = None) -> list[Rating]:
    """ONE 90/10 rating per firm over its whole U.S. record. Peer baselines
    stay per election type for diagnostics/evidence; absolute misses determine
    the accuracy component. Same-race political lean supplies only the 10% term."""
    known = eligible(all_rows, cutoff)
    baselines_by_firm: dict[str, dict] = defaultdict(dict)
    rows_by_firm: dict[str, list[Comparison]] = defaultdict(list)
    by_context: dict[str, list[Comparison]] = defaultdict(list)
    for c in known:
        by_context[c.context].append(c)
    for context, rows in by_context.items():
        total: dict[tuple[str, str, str], list[float]] = defaultdict(lambda: [0.0, 0])
        per_firm: dict[str, dict[tuple[str, str, str], list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
        for c in rows:
            key = (c.context, c.basis, c.horizon)
            total[key][0] += c.error_pp * c.error_pp
            total[key][1] += 1
            per_firm[c.firm_id][key][0] += c.error_pp * c.error_pp
            per_firm[c.firm_id][key][1] += 1
            rows_by_firm[c.firm_id].append(c)
        for firm_id in per_firm:
            for key, (s, n) in total.items():
                fs, fn = per_firm[firm_id].get(key, (0.0, 0))
                if n - fn > 0:
                    baselines_by_firm[firm_id][key] = max((s - fs) / (n - fn), VARIANCE_FLOOR_PP2)
    effects = house_effects(known)
    ratings = []
    for firm_id, mine in rows_by_firm.items():
        effect = effects.get(firm_id)
        ratings.append(_rate_from_rows(firm_id, OVERALL_CONTEXT, mine, baselines_by_firm[firm_id], cutoff, k, half_life_years,
                                      lean=political_lean(*effect) if effect else None))
    return ratings


SYSTEMATIC_HORIZONS = ("0-7", "8-21")      # the final three weeks: what a current average is compared with
SYSTEMATIC_MIN_POLLS = 3


def systematic_miss_pp(all_rows: Sequence[Comparison], cutoff: date) -> tuple[float | None, int]:
    """(RMS in margin points, contests) of how far the AVERAGE of the final three weeks' polls missed each past contest.

    Per contest: average each firm's signed margin errors, then average the firms (so one prolific firm does not decide it), keep contests with at least SYSTEMATIC_MIN_POLLS polls, and
    take the root mean square across contests. This is the error that more polls cannot average away -- every firm sharing the same blind spot, a late swing, who turns out -- and
    it is what a reader needs in addition to the sampling margin. None when there are no such contests."""
    per_contest: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    counts: dict[str, int] = defaultdict(int)
    for c in eligible(all_rows, cutoff):
        if c.basis == "raw_margin" and c.horizon in SYSTEMATIC_HORIZONS:
            per_contest[c.contest_id][c.firm_id].append(c.error_pp)
            counts[c.contest_id] += 1
    means = [_mean([_mean(errors) for errors in firms.values()]) for contest, firms in per_contest.items() if counts[contest] >= SYSTEMATIC_MIN_POLLS]
    if not means:
        return None, 0
    return math.sqrt(_mean([m * m for m in means])), len(means)


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def grade_stability(firm_id: str, context: str, all_rows: Sequence[Comparison], cutoff: date, *, resamples: int = 200, seed: int = 20260101) -> dict[int, float]:
    """Share of contest/cycle-grouped bootstrap resamples that land on each grade (fixed seed, so the result is reproducible). Resamples whole CONTESTS with replacement, never
    individual candidate rows."""
    known = [c for c in eligible(all_rows, cutoff) if context == OVERALL_CONTEXT or c.context == context]
    mine = [c for c in known if c.firm_id == firm_id]
    losses = contest_losses(mine, peer_baselines(known, exclude_firm=firm_id))
    if not losses:
        return {}
    by_contest: dict[str, list[Comparison]] = defaultdict(list)
    for c in known:
        by_contest[c.contest_id].append(c)
    baselines = peer_baselines(known, exclude_firm=firm_id)
    rng = random.Random(seed)
    counts: dict[int, int] = defaultdict(int)
    for _ in range(resamples):
        # A bootstrap draw is a new pseudo-observation of the whole contest,
        # including its samples; deduplication must not collapse repeated draws.
        sample = [replace(c, contest_id=f"{picked.contest_id}#{n}", survey_id=f"{c.survey_id}#{n}")
                  for n, picked in enumerate(rng.choice(losses) for _ in losses) for c in by_contest[picked.contest_id]]
        effect = house_effects(sample).get(firm_id)
        rating = _rate_from_rows(firm_id, context, [c for c in sample if c.firm_id == firm_id], baselines, cutoff, SHRINKAGE_K, None,
                                 lean=political_lean(*effect) if effect else None)
        if rating.grade is not None:
            counts[rating.grade] += 1
    return {grade: n / resamples for grade, n in sorted(counts.items())}


# ---- aggregate weighting ----------------------------------------------------------------------------------------------------------------------------------------------
def accuracy_multiplier(grade: int | None) -> float:
    """The survey-level multiplier for a context grade. Ungraded/unknown context -> the neutral prior (grade-3 level); never another country's grade."""
    return MULTIPLIERS.get(grade, UNGRADED_MULTIPLIER) if grade is not None else UNGRADED_MULTIPLIER


@dataclass(frozen=True)
class WeightedInput:
    responses: Mapping[str, float]       # candidate/party key -> ADJUSTED response (house effect already applied) in the aggregate's own units
    recency_weight: float                # the existing age weight, unchanged
    grade: int | None                    # context grade for this poll's firm (None = ungraded)


def weighted_average(polls: Sequence[WeightedInput], *, use_accuracy: bool = True) -> dict[str, float]:
    """final_weight_i = existing_recency_weight_i * accuracy_multiplier_i; candidate_average = sum(w * adjusted_response) / sum(w), per candidate over the polls that report that
    candidate (a missing option is not zero and does not change another candidate's denominator). The multiplier scales a whole survey equally; it never multiplies or
    subtracts from a share. With every poll ungraded the common factor cancels and the unweighted-by-accuracy average is unchanged."""
    numerators: dict[str, float] = defaultdict(float)
    denominators: dict[str, float] = defaultdict(float)
    for poll in polls:
        weight = poll.recency_weight * (accuracy_multiplier(poll.grade) if use_accuracy else 1.0)
        if weight <= 0:
            continue
        for key, response in poll.responses.items():
            if response is None:
                continue
            numerators[key] += weight * response
            denominators[key] += weight
    return {key: numerators[key] / denominators[key] for key in numerators if denominators[key] > 0}


def parse_cutoff(value: str | date | datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(value)
