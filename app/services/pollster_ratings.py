"""Read side of the pollster ratings: batch grade lookup for the aggregates, and the data behind the Poll Grading directory and detail pages (improvements.txt 2026-10-22 plan,
sections 9-11). Reads ONLY the active published rating version (ingestion/rate_pollsters.py publishes it); nothing here fits a model, fetches history or touches the network, and
a page render never triggers any of that.

Grade lookups are one batch per (rating version, context): {raw poll label -> rating}, built from reviewed PollsterAlias rows. A label with no reviewed alias, or an organization with no
rating in that context, is simply absent (the caller treats it as "not yet graded"; the neutral multiplier applies). A grade is never borrowed from another context or country.
"""
from __future__ import annotations

import os
import threading
import time
import weakref
from types import SimpleNamespace
from datetime import date

from sqlalchemy import func, inspect
from sqlalchemy.orm import Session

from app.models.election import ElectionType, OfficeType
from app.models.polling_history import (
    HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, PollEvaluation, Pollster, PollsterAlias, PollsterRatingSnapshot, RatingVersion,
)
from app.services import pollster_grading_service as grading

PAGE_SIZE = 25
BALLOT_LABELS = {
    "Sen-G": "U.S. Senate (general)", "Gov-G": "Governor (general)", "House-G": "U.S. House (general)", "House-G-US": "Generic House ballot (national vote)",
    "Pres-G": "President (general)", "Sen-P": "U.S. Senate (primary)", "Gov-P": "Governor (primary)", "House-P": "U.S. House (primary)", "Pres-P": "President (primary)",
}                                                                              # labels for the individual past polls on a pollster's page
GRADE_MEANING = {
    5: "Strongest historical accuracy", 4: "Above-average historical accuracy", 3: "Ordinary / mixed historical accuracy", 2: "Below-average historical accuracy",
    1: "Weakest historical accuracy",
}


def accuracy_weighting_enabled() -> bool:
    """The organization weighting in the aggregates is ON (owner decision, 2026-10-23: age and organization are the two handicaps) unless POLL_ACCURACY_WEIGHTING=0. The chronological
    backtest (ingestion/backtest_pollster_weighting.py) found the effect on held-out accuracy small (see improvements.txt); the switch stays as an emergency off."""
    return os.environ.get("POLL_ACCURACY_WEIGHTING", "1").strip().lower() not in ("0", "false", "no", "off")


def context_for_race(office_type: OfficeType, election_type: ElectionType, country: str = "USA") -> str | None:
    """A U.S. race poll is graded on its organization's whole U.S. record, whatever the office. Other countries have no ratings (None: neutral weight, as before)."""
    return grading.OVERALL_CONTEXT if country == "USA" else None


GENERIC_BALLOT_CONTEXT = grading.OVERALL_CONTEXT

# ---- batch lookup -------------------------------------------------------------------------------------------------------------------------------------------------------
_cache_lock = threading.Lock()
_cache: dict[tuple[int, str], dict[str, dict]] = {}


_tables_checked: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def ratings_available(db: Session) -> bool:
    """True when this database has the rating tables. Checked once per engine without issuing a failing statement (a database created before the ratings existed, or a test
    session that is not a real one, simply has no ratings and every aggregate behaves exactly as before)."""
    try:
        bind = db.get_bind()
        cached = _tables_checked.get(bind)
        if cached is None:
            cached = inspect(bind).has_table(RatingVersion.__tablename__) and inspect(bind).has_table(PollsterAlias.__tablename__)
            _tables_checked[bind] = cached
        return bool(cached)
    except Exception:
        return False


def active_version(db: Session) -> RatingVersion | None:
    if not ratings_available(db):
        return None
    return db.query(RatingVersion).filter(RatingVersion.active.is_(True)).order_by(RatingVersion.id.desc()).first()


ACTIVE_VERSION_TTL_SECONDS = 5.0
_active_seen: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _cached_active_version(db: Session):
    """The active version as a small detached record, remembered for a few seconds per engine so an aggregate that is computed for hundreds of races (the /polls page) asks the
    database once, not once per race. A newly published version is picked up within ACTIVE_VERSION_TTL_SECONDS (immediately in this process after clear_cache)."""
    try:
        bind = db.get_bind()
    except Exception:
        return None
    seen = _active_seen.get(bind)
    now = time.monotonic()
    if seen is not None and now - seen[0] < ACTIVE_VERSION_TTL_SECONDS:
        return seen[1]
    version = active_version(db)
    detached = None if version is None else SimpleNamespace(id=version.id, cutoff=version.cutoff, method_version=version.method_version, data_note=version.data_note, pollsters=version.pollsters,
                                systematic_miss_pp=version.systematic_miss_pp, systematic_contests=version.systematic_contests)
    _active_seen[bind] = (now, detached)
    return detached


def grade_lookup(db: Session, context: str) -> tuple[dict[str, dict], "RatingVersion | None"]:
    """({raw label: {grade, status, multiplier, pollster_id, pollster}}, active version) for one context, in a single query, cached by (version id, context)."""
    version = _cached_active_version(db)
    if version is None:
        return {}, None
    key = (version.id, context)
    with _cache_lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit, version
    rows = (
        db.query(PollsterAlias.label, PollsterRatingSnapshot, Pollster.name)
        .join(PollsterRatingSnapshot, PollsterRatingSnapshot.pollster_id == PollsterAlias.pollster_id)
        .join(Pollster, Pollster.id == PollsterAlias.pollster_id)
        .filter(PollsterRatingSnapshot.version_id == version.id, PollsterRatingSnapshot.context == context)
        .all()
    )
    table = {label: {"grade": snap.grade, "grade_score": snap.grade_score, "status": snap.status, "multiplier": snap.multiplier, "pollster_id": snap.pollster_id, "pollster": name} for label, snap, name in rows}
    with _cache_lock:
        for stale in [k for k in _cache if k[0] != version.id]:
            del _cache[stale]                                              # a new version invalidates everything built from the old one
        _cache[key] = table
    return table, version


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
    _active_seen.clear()


def systematic_margin_pp(db: Session) -> float | None:
    """How far poll averages have historically missed (RMS margin points) from the active rating version, or None when no version / not computed."""
    version = _cached_active_version(db)
    return getattr(version, "systematic_miss_pp", None) if version is not None else None


def weighting_metadata(version: RatingVersion | None, enabled: bool) -> dict:
    return {"enabled": enabled, "rating_version": version.id if version else None, "cutoff": version.cutoff.isoformat() if version else None,
            "method_version": version.method_version if version else None}


# ---- directory ----------------------------------------------------------------------------------------------------------------------------------------------------------
def _lean_key(r, sign):
    """Sort key on political lean (sign +1 = most Republican first, -1 = most Democratic first); organizations with no lean always go last."""
    return (r["political_lean"] is None, -sign * (r["political_lean"] or 0), r["pollster"].lower())


SORTS = {
    "grade": lambda r: (r["grade"] is None, -(r["grade_score"] or 0), r["mean_abs_error_pp"] if r["mean_abs_error_pp"] is not None else float("inf"), r["pollster"].lower()),
    "grade_low": lambda r: (r["grade"] is None, (r["grade_score"] or 0), -(r["mean_abs_error_pp"] if r["mean_abs_error_pp"] is not None else 0), r["pollster"].lower()),
    "republican": lambda r: _lean_key(r, 1),
    "democratic": lambda r: _lean_key(r, -1),
    "neutral": lambda r: (r["political_lean"] is None, abs(r["political_lean"] or 0), r["pollster"].lower()),
    "error": lambda r: (r["mean_abs_error_pp"] is None, r["mean_abs_error_pp"] if r["mean_abs_error_pp"] is not None else 99, r["pollster"].lower()),
    "error_high": lambda r: (r["mean_abs_error_pp"] is None, -(r["mean_abs_error_pp"] or 0), r["pollster"].lower()),
    "surveys": lambda r: (-r["surveys"], r["pollster"].lower()),
    "last": lambda r: (r["last_survey_date"] is None, -(r["last_survey_date"].toordinal() if r["last_survey_date"] else 0), r["pollster"].lower()),
    "name": lambda r: (r["pollster"].lower(),),
}
SORT_OPTIONS = [
    ("grade", "Highest grade"), ("grade_low", "Lowest grade"), ("republican", "Most Republican"), ("democratic", "Most Democratic (least Republican)"),
    ("neutral", "Most neutral"), ("error", "Smallest average miss"), ("error_high", "Largest average miss"), ("surveys", "Most surveys"),
    ("last", "Most recent poll"), ("name", "Name (A-Z)"),
]


def _snapshot_dict(snap: PollsterRatingSnapshot, pollster: Pollster) -> dict:
    return {
        "pollster_id": pollster.id, "pollster": pollster.name, "context": snap.context, "grade": snap.grade, "grade_score": snap.grade_score if snap.grade_score is not None else snap.grade, "status": snap.status,
        "relative_error": snap.relative_error, "n_eff": snap.n_eff, "contests": snap.contests, "cycles": snap.cycles, "surveys": snap.surveys, "mean_abs_error_pp": snap.mean_abs_error_pp,
        "rmse_pp": snap.rmse_pp, "median_abs_error_pp": snap.median_abs_error_pp, "signed_bias_pp": snap.signed_bias_pp, "political_lean": snap.political_lean, "multiplier": snap.multiplier,
        "first_survey_date": snap.first_survey_date, "last_survey_date": snap.last_survey_date, "aapor_roper": pollster.aapor_roper, "active": pollster.active,
    }


def _weighted(pairs):
    """Weighted mean of (value, weight) pairs, skipping missing values; None when there is nothing to average."""
    pairs = [(v, w) for v, w in pairs if v is not None and w > 0]
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def average_rows(rows: list[dict]) -> list[dict]:
    """The "average poll" summary shown above the directory: one row weighting every organization by how many surveys it has (so it describes the typical poll), one counting each
    organization once (the typical pollster). Built from all rated organizations, never from the current search or page. A statistic nobody has is None, not zero."""
    graded = [r for r in rows if r["grade_score"] is not None]
    if not rows:
        return []
    out = []
    for label, weight in (("Average poll (weighted by number of surveys)", lambda r: r["surveys"]), ("Average organization (each counted once)", lambda r: 1)):
        rms = _weighted([((r["rmse_pp"] ** 2) if r["rmse_pp"] is not None else None, weight(r)) for r in rows])
        score = _weighted([(r["grade_score"], weight(r)) for r in graded])
        out.append({
            "label": label, "organizations": len(rows), "graded": len(graded), "grade_score": score, "grade": None if score is None else int(score + 0.5),
            "mean_abs_error_pp": _weighted([(r["mean_abs_error_pp"], weight(r)) for r in rows]), "median_abs_error_pp": _weighted([(r["median_abs_error_pp"], weight(r)) for r in rows]),
            "rmse_pp": None if rms is None else rms ** 0.5, "political_lean": _weighted([(r["political_lean"], weight(r)) for r in rows]),
            "surveys": sum(r["surveys"] for r in rows) if label.startswith("Average poll") else _weighted([(r["surveys"], 1) for r in rows]),
        })
    return out


def suggest(db: Session, q: str, limit: int = 8) -> list[dict]:
    """Organizations whose name contains `q` (names that START with it first), for the search box's as-you-type list."""
    q = q.strip().lower()
    version = active_version(db)
    if not q or version is None:
        return []
    names = (db.query(Pollster.id, Pollster.name).join(PollsterRatingSnapshot, PollsterRatingSnapshot.pollster_id == Pollster.id)
             .filter(PollsterRatingSnapshot.version_id == version.id, PollsterRatingSnapshot.context == grading.OVERALL_CONTEXT, func.lower(Pollster.name).contains(q)).all())
    names.sort(key=lambda item: (not item[1].lower().startswith(q), item[1].lower()))
    return [{"id": pid, "name": name} for pid, name in names[:limit]]


def directory(db: Session, *, q: str = "", sort: str = "grade", page: int = 1, per_page: int = PAGE_SIZE) -> dict:
    """Every rated organization (one row each: its whole U.S. record), optionally narrowed by a name search and ordered by `sort`; `averages` always covers all of them."""
    version = active_version(db)
    if version is None:
        return {"version": None, "rows": [], "total": 0, "page": 1, "pages": 1, "averages": [], "rated": 0}
    query = db.query(PollsterRatingSnapshot, Pollster).join(Pollster, Pollster.id == PollsterRatingSnapshot.pollster_id).filter(
        PollsterRatingSnapshot.version_id == version.id, PollsterRatingSnapshot.context == grading.OVERALL_CONTEXT)
    everyone = [_snapshot_dict(s, p) for s, p in query.all()]
    needle = q.strip().lower()
    rows = [r for r in everyone if needle in r["pollster"].lower()] if needle else list(everyone)
    rows.sort(key=SORTS.get(sort, SORTS["grade"]))
    total = len(rows)
    pages = max(1, -(-total // per_page))
    page = min(max(1, page), pages)
    return {"version": version, "rows": rows[(page - 1) * per_page: page * per_page], "total": total, "page": page, "pages": pages, "averages": average_rows(everyone), "rated": len(everyone)}


# ---- one pollster -------------------------------------------------------------------------------------------------------------------------------------------------------
def detail(db: Session, pollster_id: str, *, page: int = 1, per_page: int = PAGE_SIZE) -> dict | None:
    pollster = db.get(Pollster, pollster_id)
    if pollster is None:
        return None
    version = active_version(db)
    ratings = []
    if version is not None:
        for snap in db.query(PollsterRatingSnapshot).filter(PollsterRatingSnapshot.version_id == version.id, PollsterRatingSnapshot.pollster_id == pollster_id, PollsterRatingSnapshot.context == grading.OVERALL_CONTEXT).all():
            ratings.append(_snapshot_dict(snap, pollster))
        ratings.sort(key=lambda r: (r["grade"] is None, -(r["surveys"]), r["context"]))
    query = (
        db.query(HistoricalQuestion, HistoricalSurvey, HistoricalOutcome, PollEvaluation)
        .join(HistoricalSurvey, HistoricalSurvey.id == HistoricalQuestion.survey_id)
        .join(HistoricalOutcome, HistoricalOutcome.contest_id == HistoricalQuestion.contest_id)
        .outerjoin(PollEvaluation, (PollEvaluation.question_id == HistoricalQuestion.id) & (PollEvaluation.method_version == grading.METHOD_VERSION))
        .filter(HistoricalSurvey.pollster_id == pollster_id)
    )
    total = query.count()
    pages = max(1, -(-total // per_page))
    page = min(max(1, page), pages)
    rows = []
    for question, survey, outcome, evaluation in query.order_by(HistoricalSurvey.field_date.desc(), HistoricalQuestion.id).offset((page - 1) * per_page).limit(per_page).all():
        rows.append({
            "field_date": survey.field_date, "field_date_kind": survey.field_date_kind, "methodology": survey.methodology, "partisan": survey.partisan, "sample_size": survey.sample_size,
            "cycle": outcome.cycle, "ballot": outcome.ballot, "ballot_label": BALLOT_LABELS.get(outcome.ballot, outcome.ballot), "location": outcome.location, "election_date": outcome.election_date,
            "cand1": outcome.cand1_name, "cand2": outcome.cand2_name, "cand1_party": outcome.cand1_party, "cand2_party": outcome.cand2_party,
            "poll_margin_pp": evaluation.poll_margin_pp if evaluation else None, "result_margin_pp": evaluation.result_margin_pp if evaluation else None,
            "signed_error_pp": evaluation.signed_error_pp if evaluation else None, "horizon": evaluation.horizon if evaluation else None,
            "eligible": evaluation.eligible if evaluation else None, "exclusion_reason": evaluation.exclusion_reason if evaluation else None,
            "poll_pcts": (question.cand1_pct, question.cand2_pct), "actual": (outcome.cand1_actual, outcome.cand2_actual),
        })
    exclusions = dict(
        db.query(PollEvaluation.exclusion_reason, func.count(PollEvaluation.id))
        .join(HistoricalQuestion, HistoricalQuestion.id == PollEvaluation.question_id)
        .join(HistoricalSurvey, HistoricalSurvey.id == HistoricalQuestion.survey_id)
        .filter(HistoricalSurvey.pollster_id == pollster_id, PollEvaluation.eligible.is_(False), PollEvaluation.method_version == grading.METHOD_VERSION)
        .group_by(PollEvaluation.exclusion_reason).all()
    )
    return {"pollster": pollster, "version": version, "ratings": ratings, "polls": rows, "total": total, "page": page, "pages": pages, "exclusions": exclusions}


def format_pp(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}"


def format_lean(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}"


def lean_word(value: float | None) -> str:
    """-1 heavily Democratic .. 0 neutral .. +1 heavily Republican, in words (|lean| under 0.15 reads as neutral)."""
    if value is None:
        return ""
    if abs(value) < 0.15:
        return "Neutral"
    if abs(value) < 0.6:
        return "Leans Democratic" if value < 0 else "Leans Republican"
    return "Heavily Democratic" if value < 0 else "Heavily Republican"


def coverage_note(version: RatingVersion | None) -> dict:
    return {"cutoff": version.cutoff if version else None, "data_note": version.data_note if version else "No ratings have been published yet.", "today": date.today()}
