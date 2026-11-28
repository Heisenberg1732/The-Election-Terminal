"""Load source-checked original poll releases outside the bulk archives.

    python -m ingestion.load_reviewed_poll_history

Identity decisions live in pollster_aliases.json; shares, field dates, source
hashes, and benchmark corrections live in reviewed_poll_history.json. No
current-election Poll/Race/ResultSnapshot rows are changed. The caller can
publish the history and ratings atomically; re-imports do not duplicate polls.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "ingestion/reviewed_poll_history.json"
SOURCE = "reviewed_primary_releases"


def load(db, review: dict, *, root: Path = ROOT) -> dict:
    from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, Pollster

    counts = Counter()
    evidence = {}
    for key, item in review["sources"].items():
        path = (root / item["file"]).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("Evidence file must stay inside the project")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != item["sha256"]:
            raise ValueError(f"Evidence hash differs: {key}")
        evidence[key] = digest
    for item in review.get("outcome_updates", []):
        outcome = db.get(HistoricalOutcome, item["contest_id"])
        if outcome is None:
            raise ValueError(f"Missing reviewed benchmark: {item['contest_id']}")
        if (outcome.cand1_name, outcome.cand2_name) != tuple(item["candidates"]):
            raise ValueError("Benchmark candidate identities differ")
        updated = tuple(v / item["total_votes"] for v in item["candidate_votes"])
        previous = (outcome.cand1_actual, outcome.cand2_actual)
        if previous != updated:
            if any(abs(a - b) > 1e-10 for a, b in zip(previous, item["expected_previous"])):
                raise ValueError("Historical benchmark changed since its review")
            outcome.cand1_actual, outcome.cand2_actual = updated
            outcome.source_note = (outcome.source_note or "") + (
                f" Official benchmark verified: {item['url']}; candidate votes {item['candidate_votes']}, denominator {item['total_votes']}."
            )
            counts["benchmarks_corrected"] += 1
    for item in review["surveys"]:
        if db.get(Pollster, item["pollster_id"]) is None:
            raise ValueError(f"Register the reviewed pollster first: {item['pollster_id']}")
        field_date = date.fromisoformat(item["field_end"])
        if field_date < date(2016, 1, 1):
            raise ValueError("Outside the approved historical period")
        fingerprint = evidence[item["evidence"]]
        survey = db.query(HistoricalSurvey).filter_by(source=SOURCE, source_survey_id=item["id"]).one_or_none()
        if survey is None:
            survey = HistoricalSurvey(source=SOURCE, source_survey_id=item["id"], pollster_id=item["pollster_id"],
                label=item["label"], field_date=field_date, field_date_kind=item["field_date_kind"],
                methodology=item["methodology"], sample_size=item.get("sample_size"), partisan=item.get("partisan"),
                source_file_sha256=fingerprint)
            db.add(survey)
            db.flush()
            counts["surveys_added"] += 1
        elif (survey.pollster_id, survey.field_date, survey.source_file_sha256) != (item["pollster_id"], field_date, fingerprint):
            raise ValueError(f"An imported survey differs: {item['id']}")
        for question in item["questions"]:
            outcome = db.get(HistoricalOutcome, question["contest_id"])
            if outcome is None or (outcome.cand1_name, outcome.cand2_name) != tuple(question["candidates"]):
                raise ValueError("Missing or mismatched historical contest")
            if outcome.known_on > date.today() or not field_date <= outcome.election_date < date.today():
                raise ValueError("Only completed elections and pre-election field dates can be imported")
            shares = tuple(question["shares"])
            if len(shares) != 2 or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in shares) or sum(shares) > 1.000001:
                raise ValueError("Invalid raw candidate shares")
            qid = f"{item['id']}:{question['contest_id']}"
            stored = db.query(HistoricalQuestion).filter_by(source=SOURCE, source_question_id=qid).one_or_none()
            if stored is None:
                db.add(HistoricalQuestion(source=SOURCE, source_question_id=qid, survey_id=survey.id,
                    contest_id=outcome.contest_id, cand1_pct=shares[0], cand2_pct=shares[1]))
                counts["questions_added"] += 1
            elif (stored.survey_id, stored.contest_id, stored.cand1_pct, stored.cand2_pct) != (survey.id, outcome.contest_id, *shares):
                raise ValueError(f"An imported question differs: {qid}")
    db.flush()
    return dict(counts)


def main():
    from app.db import SessionLocal
    from ingestion.link_pollster_aliases import ALIASES, link
    from ingestion.rate_pollsters import publish

    review = json.loads(REVIEW.read_text(encoding="utf-8"))
    with SessionLocal() as db:
        identities = link(db, set(), json.loads(ALIASES.read_text(encoding="utf-8")))
        try:
            imported = load(db, review)
            published = publish(db, date.today())
        except Exception:
            db.rollback()
            raise
    print(json.dumps({"identities": identities, "history": imported, "publication": published}))


if __name__ == "__main__":
    main()
