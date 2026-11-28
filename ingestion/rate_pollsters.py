"""Score the historical polling corpus and publish a new pollster-rating version (improvements.txt 2026-10-22 plan, Stages C/G).

Runs offline, never during a page request. Steps: every HistoricalQuestion is compared with its HistoricalOutcome (raw published top-two margin vs the actual margin, in points),
excluded WITH a reason when it cannot be compared (PollEvaluation keeps both kinds), the comparisons known by the cutoff are rated per (pollster, context) by the engine in
app/services/pollster_grading_service.py, and the result is published as a new RatingVersion. Publication is one transaction: the new version's snapshots are written inactive, then
the previous active version is switched off and the new one on together, so a reader never sees a mixture and a failure leaves the last good version active. The previous version is
kept (rollback = `activate_version`).

    python -m ingestion.rate_pollsters [--cutoff YYYY-MM-DD]
"""
from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _dem_sign(outcome) -> int:
    """+1 when the first-listed candidate is the Democrat and the second the Republican, -1 for the reverse, 0 for anything else (so it is left out of the lean)."""
    first, second = (outcome.cand1_party or "").upper(), (outcome.cand2_party or "").upper()
    if first.startswith("DEM") and second.startswith("REP"):
        return 1
    if first.startswith("REP") and second.startswith("DEM"):
        return -1
    return 0


def build_comparisons(db, method_version: str):
    """(comparisons for the engine, number of evaluation rows written/replaced). Re-running replaces the evaluations of this method version (idempotent)."""
    from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, PollEvaluation
    from app.services import pollster_grading_service as grading

    db.query(PollEvaluation).filter(PollEvaluation.method_version == method_version).delete()
    outcomes = {o.contest_id: o for o in db.query(HistoricalOutcome).all()}
    surveys = {s.id: s for s in db.query(HistoricalSurvey).all()}
    comparisons, evaluations = [], []
    for question in db.query(HistoricalQuestion).all():
        survey, outcome = surveys[question.survey_id], outcomes[question.contest_id]
        days = grading.horizon_days(survey.field_date, outcome.election_date)
        bucket = grading.horizon_bucket(days)
        row = dict(question_id=question.id, method_version=method_version, horizon_days=days, horizon=bucket)
        if question.cand1_pct is None or question.cand2_pct is None:
            evaluations.append(PollEvaluation(**row, eligible=False, exclusion_reason="poll did not report both top-two candidates"))
            continue
        if bucket is None:
            reason = "field date unknown" if days is None else "fielded after the election"
            evaluations.append(PollEvaluation(**row, eligible=False, exclusion_reason=reason))
            continue
        error = grading.margin_error(question.cand1_pct, question.cand2_pct, outcome.cand1_actual, outcome.cand2_actual)
        evaluations.append(PollEvaluation(**row, eligible=True, basis=error.basis, poll_margin_pp=error.poll_margin_pp, result_margin_pp=error.result_margin_pp, signed_error_pp=error.signed_pp))
        comparisons.append(grading.Comparison(
            firm_id=survey.pollster_id, survey_id=str(survey.id), contest_id=question.contest_id, cycle=outcome.cycle, context=f"{outcome.country}:{outcome.ballot}",
            horizon=bucket, error_pp=error.signed_pp, outcome_known_on=outcome.known_on, basis=error.basis, dem_sign=_dem_sign(outcome),
        ))
    db.add_all(evaluations)
    db.flush()
    return comparisons, len(evaluations)


def publish(db, cutoff: date, data_note: str | None = None) -> dict:
    from sqlalchemy import func

    from app.models.polling_history import HistoricalOutcome, HistoricalSurvey, Pollster, PollsterRatingSnapshot, RatingVersion
    from app.services import pollster_grading_service as grading

    comparisons, evaluated = build_comparisons(db, grading.METHOD_VERSION)
    ratings = grading.rate_overall(comparisons, cutoff)
    systematic, systematic_contests = grading.systematic_miss_pp(comparisons, cutoff)
    spans: dict[str, list[date]] = defaultdict(list)
    survey_dates = {str(s.id): s.field_date for s in db.query(HistoricalSurvey).all()}
    for c in comparisons:
        if survey_dates.get(c.survey_id):
            spans[c.firm_id].append(survey_dates[c.survey_id])
    newest = db.query(func.max(HistoricalOutcome.election_date)).scalar()
    source_counts = db.query(HistoricalSurvey.source, func.count(HistoricalSurvey.id)).group_by(HistoricalSurvey.source).all()
    source_names = {"fivethirtyeight": "FiveThirtyEight raw polls (CC BY 4.0)",
                    "silver_bulletin": "Silver Bulletin raw polling archive (free use with attribution; https://www.natesilver.net/p/pollster-ratings-silver-bulletin)",
                    "reviewed_primary_releases": "Reviewed original UMBC/Hart releases (source files, URLs and hashes: ingestion/reviewed_poll_history.json)",
                    "terminal_2026_completed": "Raw 2026 application polls matched to provider-final, post-canvass-checked results"}
    sources = "; ".join(f"{source_names.get(source, source)}: {count} source survey records" for source, count in sorted(source_counts))
    note = data_note or (f"{sources}. U.S. historical polls from 2016 onward; newest stored election {newest}; "
                         f"{evaluated} questions evaluated, {len(comparisons)} scorable before the rating cutoff {cutoff}. "
                         "Horizons follow each source's date convention: archive source/median dates, or documented field/study end dates for reviewed original releases. "
                         "Outcomes counted as known on election day where certification dates are unavailable. Coverage is limited to the published archives; "
                         "non-U.S., most local/legislative/ballot-measure and private polls are not covered. See the historical coverage report for exclusions.")
    if grading.SCORING_NOTE not in note:
        note += " " + grading.SCORING_NOTE
    # Reviewed organizations without completed comparisons still belong in the
    # directory. Keep their unknown grade distinct from an accuracy score.
    rated_ids = {r.firm_id for r in ratings}
    ungraded = db.query(Pollster).filter(Pollster.country == "USA", ~Pollster.id.in_(rated_ids)).all()
    version = RatingVersion(cutoff=cutoff, method_version=grading.METHOD_VERSION, data_note=note, pollsters=len(rated_ids) + len(ungraded), active=False,
                            systematic_miss_pp=systematic, systematic_contests=systematic_contests or None)
    db.add(version)
    db.flush()
    for r in ratings:
        dates = spans.get(r.firm_id, [])
        db.add(PollsterRatingSnapshot(
            version_id=version.id, pollster_id=r.firm_id, context=r.context, grade=r.grade, grade_score=r.grade_score, status=r.status, relative_error=r.relative_error, n_eff=r.n_eff, contests=r.contests,
            cycles=r.cycles, surveys=r.surveys, mean_abs_error_pp=r.mean_abs_error_pp, rmse_pp=r.rmse_pp, median_abs_error_pp=r.median_abs_error_pp, signed_bias_pp=r.signed_bias_pp, political_lean=r.political_lean,
            multiplier=r.multiplier, first_survey_date=min(dates) if dates else None, last_survey_date=max(dates) if dates else None,
        ))
    for firm in ungraded:
        db.add(PollsterRatingSnapshot(version_id=version.id, pollster_id=firm.id, context=grading.OVERALL_CONTEXT,
            grade=None, grade_score=None, status="NOT_YET_GRADED", n_eff=0, contests=0, cycles=0, surveys=0,
            multiplier=grading.UNGRADED_MULTIPLIER))
    db.flush()
    activate_version(db, version.id)                                      # the only step that changes what readers see
    return {"version": version.id, "ratings": len(ratings), "comparisons": len(comparisons), "evaluations": evaluated, "cutoff": cutoff.isoformat()}


def activate_version(db, version_id: int) -> None:
    """Make `version_id` the one active version (one transaction). Used by publish and for rollback to an earlier version."""
    from app.models.polling_history import RatingVersion

    target = db.get(RatingVersion, version_id)
    if target is None:
        raise ValueError(f"no rating version {version_id}")
    db.query(RatingVersion).filter(RatingVersion.active.is_(True)).update({"active": False})
    target.active = True
    db.commit()
    from app.services import pollster_ratings

    pollster_ratings.clear_cache()                                        # this process stops answering from the previous version at once (others within a few seconds)


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    import app.models.polling_history  # noqa: F401
    from app.db import Base, SessionLocal, _ensure_columns, engine

    Base.metadata.create_all(bind=engine)
    _ensure_columns()                                                     # a ratings table created before a column was added gets it
    cutoff = date.fromisoformat(argv[argv.index("--cutoff") + 1]) if "--cutoff" in argv else date.today()
    with SessionLocal() as db:
        try:
            report = publish(db, cutoff)
        except Exception:
            db.rollback()                                                 # the last good version stays active
            raise
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
