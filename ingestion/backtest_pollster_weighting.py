"""Chronological backtest of the accuracy weight (improvements.txt 2026-10-22 plan, sections 9 and 12).

For each held-out election cycle Y: grades are trained ONLY on outcomes known before Jan 1 of Y (rolling origin), then every held-out general-election contest with polls from at least two
firms in its final window gets an aggregate margin computed three ways from RAW published margins:
    A  recency weight only                       (the app's existing age weight, as of election day)
    B  recency x accuracy multiplier             (the proposed factor; ungraded firms use the neutral prior)
Metrics are paired contest-level errors |aggregate margin - actual margin| in points, with a fixed-seed contest-clustered bootstrap for the A - B difference. Like production,
each firm gets one overall U.S. grade and its measured political lean enters only the grade's 10% bias component. Published poll margins are never shifted. Every grade and lean
is fitted only to earlier outcomes. Report the uncertainty alongside the metrics; no result here proves improvement elsewhere.

    python -m ingestion.backtest_pollster_weighting [--window 21] [--min-polls 2] [--seed 20260101]
"""
from __future__ import annotations

import random
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def recency(days_before_election: int) -> float:
    """The app's existing age weight (21-day grace, 45-day half-life), evaluated as of the election date."""
    from app.services import polling_service

    grace, half_life = polling_service.RECENCY_GRACE_DAYS, polling_service.RECENCY_HALF_LIFE_DAYS
    return 1.0 if days_before_election <= grace else 0.5 ** ((days_before_election - grace) / half_life)


def load_corpus(db):
    from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey

    outcomes = {o.contest_id: o for o in db.query(HistoricalOutcome).all()}
    surveys = {s.id: s for s in db.query(HistoricalSurvey).all()}
    rows = []
    for q in db.query(HistoricalQuestion).all():
        survey, outcome = surveys[q.survey_id], outcomes[q.contest_id]
        if q.cand1_pct is None or q.cand2_pct is None or survey.field_date is None or survey.field_date > outcome.election_date:
            continue
        rows.append((outcome, survey, q))
    return rows


def run(db, *, window_days: int = 21, min_polls: int = 2, seed: int = 20260101, cycles=("2018", "2020", "2022"), ballots=("Sen-G", "Gov-G", "Pres-G", "House-G")) -> dict:
    from app.services import pollster_grading_service as grading
    from ingestion.rate_pollsters import _dem_sign

    rows = load_corpus(db)
    comparisons = []
    for outcome, survey, q in rows:
        days = (outcome.election_date - survey.field_date).days
        bucket = grading.horizon_bucket(days)
        if bucket is None:
            continue
        error = grading.margin_error(q.cand1_pct, q.cand2_pct, outcome.cand1_actual, outcome.cand2_actual)
        comparisons.append(grading.Comparison(survey.pollster_id, str(survey.id), q.contest_id, outcome.cycle, f"{outcome.country}:{outcome.ballot}", bucket, error.signed_pp, outcome.known_on, error.basis,
                                             dem_sign=_dem_sign(outcome)))
    results = {}
    for cycle in cycles:
        cutoff = date(int(cycle), 1, 1)                                    # only outcomes known before this cycle begins may train the grades
        ratings = {r.firm_id: r for r in grading.rate_overall(comparisons, cutoff)}  # same overall rating and measured bias as production
        by_contest = defaultdict(list)
        for outcome, survey, q in rows:
            if outcome.cycle == cycle and outcome.ballot in ballots:
                days = (outcome.election_date - survey.field_date).days
                if 0 <= days <= window_days:
                    by_contest[outcome.contest_id].append((outcome, survey, q, days))
        for contest_id, polls in by_contest.items():
            if len(polls) < min_polls or len({s.pollster_id for _, s, _, _ in polls}) < 2:
                continue
            outcome = polls[0][0]
            truth = 100.0 * (outcome.cand1_actual - outcome.cand2_actual)
            num_a = den_a = num_b = den_b = 0.0
            graded = 0
            for _, survey, q, days in polls:
                margin = 100.0 * (q.cand1_pct - q.cand2_pct)
                rating = ratings.get(survey.pollster_id)
                multiplier = rating.multiplier if rating is not None else grading.UNGRADED_MULTIPLIER
                graded += 1 if rating is not None and rating.grade is not None else 0
                w = recency(days)
                num_a += w * margin
                den_a += w
                num_b += w * multiplier * margin
                den_b += w * multiplier
            results.setdefault(cycle, []).append({
                "contest": contest_id, "ballot": outcome.ballot, "polls": len(polls), "graded_polls": graded,
                "err_recency": abs(num_a / den_a - truth), "err_accuracy": abs(num_b / den_b - truth),
            })
    return summarize(results, seed)


def summarize(results: dict, seed: int) -> dict:
    rng = random.Random(seed)
    flat = [row for rows in results.values() for row in rows]
    out = {"cycles": {}, "overall": None, "seed": seed}

    def block(rows):
        if not rows:
            return None
        a = [r["err_recency"] for r in rows]
        b = [r["err_accuracy"] for r in rows]
        diffs = [x - y for x, y in zip(a, b)]                             # positive = the accuracy weight was closer to the truth
        boot = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(1000))
        return {"contests": len(rows), "mae_recency_only": sum(a) / len(a), "mae_with_accuracy": sum(b) / len(b), "mean_improvement_pp": sum(diffs) / len(diffs),
                "improvement_95ci": (boot[25], boot[974]), "contests_improved": sum(1 for d in diffs if d > 1e-9), "contests_worse": sum(1 for d in diffs if d < -1e-9),
                "share_polls_graded": sum(r["graded_polls"] for r in rows) / sum(r["polls"] for r in rows)}

    for cycle, rows in results.items():
        out["cycles"][cycle] = block(rows)
        by_ballot = defaultdict(list)
        for r in rows:
            by_ballot[r["ballot"]].append(r)
        out["cycles"][cycle]["by_ballot"] = {ballot: block(rs) for ballot, rs in by_ballot.items()}
    out["overall"] = block(flat)
    return out


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    import app.models.polling_history  # noqa: F401
    from app.db import SessionLocal

    window = int(argv[argv.index("--window") + 1]) if "--window" in argv else 21
    min_polls = int(argv[argv.index("--min-polls") + 1]) if "--min-polls" in argv else 2
    seed = int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 20260101
    with SessionLocal() as db:
        report = run(db, window_days=window, min_polls=min_polls, seed=seed)
    import json

    print(json.dumps(report, indent=1, default=lambda x: list(x) if isinstance(x, tuple) else str(x)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
