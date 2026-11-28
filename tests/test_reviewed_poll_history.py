import hashlib
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, Pollster
from ingestion.load_reviewed_poll_history import load


@pytest.fixture
def sample(tmp_path):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Pollster(id="test:firm", name="Original release", kind="firm", country="USA", source="reviewed"))
    for cid in ("senate", "president"):
        db.add(HistoricalOutcome(contest_id=cid, cycle="2024", election_date=date(2024, 11, 5), country="USA", ballot="Sen-G",
            location="MD", cand1_name="Democrat", cand1_party="DEM", cand1_actual=.54,
            cand2_name="Republican", cand2_party="REP", cand2_actual=.44, known_on=date(2024, 12, 1), source="test"))
    db.commit()
    path = tmp_path / "source.txt"
    path.write_bytes(b"original polling evidence")
    review = {"sources": {"original": {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}},
        "outcome_updates": [{"contest_id": "senate", "candidates": ["Democrat", "Republican"], "expected_previous": [.54, .44],
            "candidate_votes": [550, 430], "total_votes": 1000, "url": "https://example.org/final-results"}],
        "surveys": [{"id": "shared-fielding", "pollster_id": "test:firm", "label": "Original release", "field_end": "2024-09-28",
            "field_date_kind": "field_end_date", "methodology": "LV", "sample_size": 863, "evidence": "original",
            "questions": [{"contest_id": cid, "candidates": ["Democrat", "Republican"], "shares": [.48, .39]} for cid in ("senate", "president")]}]}
    yield db, review, tmp_path
    db.close()
    engine.dispose()


def test_import_keeps_one_shared_survey_two_questions_and_corrects_only_reviewed_result(sample):
    db, review, root = sample
    assert load(db, review, root=root) == {"benchmarks_corrected": 1, "surveys_added": 1, "questions_added": 2}
    assert db.query(HistoricalSurvey).count() == 1 and db.query(HistoricalQuestion).count() == 2
    survey = db.query(HistoricalSurvey).one()
    assert survey.sample_size == 863 and survey.field_date_kind == "field_end_date"
    assert db.get(HistoricalOutcome, "senate").cand1_actual == .55
    assert db.get(HistoricalOutcome, "president").cand1_actual == .54
    assert load(db, review, root=root) == {}


def test_changed_evidence_is_rejected_before_any_history_is_written(sample):
    db, review, root = sample
    (root / "source.txt").write_text("different evidence")
    with pytest.raises(ValueError, match="Evidence hash"):
        load(db, review, root=root)
    assert db.query(HistoricalSurvey).count() == 0


def test_unresolved_future_contest_and_candidate_mismatches_are_refused(sample):
    db, review, root = sample
    db.get(HistoricalOutcome, "senate").known_on = date(2099, 11, 5)
    with pytest.raises(ValueError, match="completed elections"):
        load(db, review, root=root)
    db.rollback()
    review["surveys"][0]["questions"][0]["candidates"] = ["Different Democrat", "Republican"]
    with pytest.raises(ValueError, match="mismatched historical contest"):
        load(db, review, root=root)


def test_existing_history_is_not_silently_overwritten(sample):
    db, review, root = sample
    load(db, review, root=root)
    review["surveys"][0]["questions"][0]["shares"] = [.99, .01]
    with pytest.raises(ValueError, match="imported question differs"):
        load(db, review, root=root)
