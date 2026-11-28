"""Import FiveThirtyEight's public raw-polls corpus into the historical polling tables (improvements.txt 2026-10-22 plan, Stages B/D, U.S. portion).

Source: https://github.com/fivethirtyeight/data/tree/master/pollster-ratings (raw_polls.csv; data licensed CC BY 4.0 -- attribution kept in every survey row's source note and in the
rating version's data note). It is used as a DISCOVERY/INPUT corpus of published polls with the actual results attached, never as a final rating: this app computes its own errors
and grades from these raw published shares (see app/services/pollster_grading_service.py).

What the corpus is and is not (so nothing is overstated): polls collected and analysed by FiveThirtyEight for U.S. Senate, Governor, President (general and primary), House and
the generic ballot; the dates come from the source's `polldate`, which is the MEDIAN field date (horizons inherit that limitation); candidate #1/#2 are the TOP TWO FINISHERS and the
error basis is the raw top-two margin; results carry no certification date, so an outcome counts as known on its election date. The newest election in the file is 2023-10-14: the 2024 cycle
and everything after it are NOT in this corpus and remain a gap. Public archives cannot prove completeness.

Idempotent: surveys/questions/outcomes/pollsters are keyed by the source's own ids, a second run adds nothing. Importing never touches Race/Candidate/Poll rows.

    python -m ingestion.load_fte_raw_polls [--file raw_polls.csv] [--since 2016-01-01]
"""
from __future__ import annotations

import csv
import hashlib
import io
import sys
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = "fivethirtyeight"
RAW_URL = "https://raw.githubusercontent.com/fivethirtyeight/data/master/pollster-ratings/raw_polls.csv"
CACHE = ROOT / "data" / "cache" / "fte_raw_polls.csv"
LICENSE_NOTE = "FiveThirtyEight raw polls, CC BY 4.0 (https://github.com/fivethirtyeight/data/tree/master/pollster-ratings); result known-date = election date (no certification date in source)"
MAX_BYTES = 50 * 1024 * 1024


def fetch_corpus(path: Path | None = None) -> tuple[bytes, str]:
    if path is not None:
        return path.read_bytes(), str(path)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    if not CACHE.exists():
        request = urllib.request.Request(RAW_URL, headers={"User-Agent": "ElectionTerminal-polling-research/1.0"})
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("corpus larger than the safety limit")
        CACHE.write_bytes(body)
    return CACHE.read_bytes(), RAW_URL


def _fraction(value: str) -> float | None:
    """The corpus states every share as a 0-100 percentage -> a 0-1 fraction; 'NA'/blank -> None (never zero); anything outside 0-100 is refused."""
    value = (value or "").strip()
    if value in ("", "NA", "nan", "NaN"):
        return None
    number = float(value)
    if not 0.0 <= number <= 100.0:
        raise ValueError(f"percentage {value!r} is outside 0-100")
    return number / 100.0


def _bool(value: str) -> bool | None:
    return {"TRUE": True, "FALSE": False}.get((value or "").strip().upper())


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


def _int(value: str) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def load(db, payload: bytes, *, since: date = date(2016, 1, 1), source_label: str = RAW_URL) -> dict:
    """Upsert the corpus (rows whose poll date is on/after `since`) and return a report: counts added, skipped and the reasons."""
    from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, Pollster

    digest = hashlib.sha256(payload).hexdigest()
    rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8"), newline="")))
    report = Counter()
    pollsters = {p.id: p for p in db.query(Pollster).filter(Pollster.source == SOURCE).all()}
    outcomes = {o.contest_id for o in db.query(HistoricalOutcome.contest_id).filter(HistoricalOutcome.source == SOURCE)}
    surveys = {s.source_survey_id: s.id for s in db.query(HistoricalSurvey.source_survey_id, HistoricalSurvey.id).filter(HistoricalSurvey.source == SOURCE)}
    questions = {q.source_question_id for q in db.query(HistoricalQuestion.source_question_id).filter(HistoricalQuestion.source == SOURCE)}
    report["rows_in_file"] = len(rows)
    for row in rows:
        poll_date = _date(row["polldate"])
        election = _date(row["electiondate"])
        if poll_date is None or election is None:
            report["skipped_unknown_dates"] += 1
            continue
        if poll_date < since:
            report["skipped_before_cutoff"] += 1
            continue
        cand1_actual, cand2_actual = _fraction(row["cand1_actual"]), _fraction(row["cand2_actual"])
        if cand1_actual is None or cand2_actual is None or not row["cand1_name"] or not row["cand2_name"] or row["cand1_name"] == "NA":
            report["skipped_no_outcome"] += 1                              # kept out of scoring (and out of the tables) -- never an invented result
            continue
        contest_id = f"fte:race:{row['race_id']}"
        if contest_id not in outcomes:
            db.add(HistoricalOutcome(
                contest_id=contest_id, cycle=row["cycle"], election_date=election, country="USA", ballot=row["type_simple"], location=row["location"],
                cand1_name=row["cand1_name"], cand1_party=row["cand1_party"] or None, cand1_actual=cand1_actual,
                cand2_name=row["cand2_name"], cand2_party=row["cand2_party"] or None, cand2_actual=cand2_actual,
                known_on=election, source=SOURCE, source_note=LICENSE_NOTE,
            ))
            outcomes.add(contest_id)
            report["outcomes_added"] += 1
        pollster_id = f"fte:{row['pollster_rating_id']}"
        if pollster_id not in pollsters:
            pollster = Pollster(id=pollster_id, name=row["pollster"], kind="firm", country="USA", source=SOURCE, source_id=row["pollster_rating_id"],
                                aapor_roper=_bool(row["aapor_roper"]), active=None if _bool(row["inactive"]) is None else not _bool(row["inactive"]))
            db.add(pollster)
            pollsters[pollster_id] = pollster
            report["pollsters_added"] += 1
        survey_key = row["poll_id"]
        if survey_key not in surveys:
            survey = HistoricalSurvey(
                source=SOURCE, source_survey_id=survey_key, pollster_id=pollster_id, label=row["pollster"], field_date=poll_date, field_date_kind="median_field_date",
                methodology=row["methodology"] or None, partisan=None if row["partisan"] in ("", "NA") else row["partisan"], sample_size=_int(row["samplesize"]),
                source_file_sha256=digest,
            )
            db.add(survey)
            db.flush()
            surveys[survey_key] = survey.id
            report["surveys_added"] += 1
        if row["question_id"] not in questions:
            db.add(HistoricalQuestion(
                source=SOURCE, source_question_id=row["question_id"], survey_id=surveys[survey_key], contest_id=contest_id,
                cand1_pct=_fraction(row["cand1_pct"]), cand2_pct=_fraction(row["cand2_pct"]),
            ))
            questions.add(row["question_id"])
            report["questions_added"] += 1
    db.commit()
    report["source_file_sha256"] = digest
    report["source"] = source_label
    return dict(report)


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    import app.models.polling_history  # noqa: F401  (registers the tables)
    from app.db import Base, SessionLocal, engine

    Base.metadata.create_all(bind=engine)
    path = Path(argv[argv.index("--file") + 1]) if "--file" in argv else None
    since = date.fromisoformat(argv[argv.index("--since") + 1]) if "--since" in argv else date(2016, 1, 1)
    payload, label = fetch_corpus(path)
    with SessionLocal() as db:
        report = load(db, payload, since=since, source_label=label)
    for key, value in report.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
