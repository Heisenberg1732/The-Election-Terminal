"""Historical extension: identity, vote-basis, date limits and safe re-imports."""
from copy import deepcopy
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.election  # noqa: F401
from app.db import Base
from app.models import polling_history as ph
from ingestion import load_silver_raw_polls as importer, rate_pollsters as rater


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def row(key="1", firm="11", name="Alpha", **changes):
    return {"poll_id_nate": key, "pollster_rating_id": firm, "pollster": name,
            "race": "2025_Gov-G_XX", "year": 2025, "location": "XX", "type_simple": "Gov-G",
            "polldate": date(2025, 10, 30), "electiondate": date(2025, 11, 4),
            "cand1_name": "Democrat", "cand1_party": "DEM", "cand1_pct": 51,
            "cand2_name": "Republican", "cand2_party": "REP", "cand2_pct": 45,
            "cand1_actual": 54, "cand2_actual": 45, "samplesize": 800, **changes}


def review():
    return {"pollsters": {k: {"sourceName": name, "pollsterId": f"silver:{k}", "canonicalName": name,
                              "evidence": "Synthetic test identity"}
                         for k, name in [("11", "Alpha"), ("12", "Beta")]}}


def load(db, monkeypatch, rows, config=None):
    monkeypatch.setattr(importer, "workbook_rows", lambda payload: rows)
    return importer.load(db, b"synthetic source", config or review())


def test_extension_is_idempotent_and_preserves_source_provenance(db, monkeypatch):
    records = [row(), row("2", "12", "Beta", cand1_pct=53)]
    report = load(db, monkeypatch, records)
    db.commit()
    assert report["surveys_added"] == report["questions_added"] == 2
    assert report["outcomes_added"] == 1
    survey = db.query(ph.HistoricalSurvey).first()
    assert survey.field_date_kind == "source_poll_date" and len(survey.source_file_sha256) == 64
    assert "Silver Bulletin" in db.query(ph.HistoricalOutcome).one().source_note
    assert db.query(ph.HistoricalQuestion).first().cand1_pct == .51
    second = load(db, monkeypatch, records)
    assert not any(key.endswith("_added") for key in second)
    assert db.query(ph.HistoricalSurvey).count() == 2


def test_actual_election_dates_limit_extension_to_completed_2024_2025():
    rows = [row(), row("2", year=2024, electiondate=date(2022, 11, 8), polldate=date(2022, 10, 20)),
            row("3", year=2026, electiondate=date(2026, 11, 3), polldate=date(2026, 10, 20)),
            row("4", polldate=date(2025, 11, 5))]
    kept, report = importer.prepare(rows, review())
    assert [r["key"] for r in kept] == ["1"]
    assert report["skipped_outside_election_range"] == 2
    assert report["skipped_invalid_poll_date"] == 1


def test_conflicting_ranked_choice_bases_are_quarantined_not_arbitrarily_picked():
    kept, report = importer.prepare([row(), row("2", cand1_actual=52)], review())
    assert kept == [] and report["quarantined_races"] == ["2025_Gov-G_XX"]
    assert report["skipped_ambiguous_or_review_excluded"] == 2


def test_invalid_totals_are_reported_and_not_normalized():
    kept, report = importer.prepare([row(), row("2", cand1_pct=75, cand2_pct=30)], review())
    assert len(kept) == 1
    assert report["inconsistent_share_row_ids"] == ["2"]


def test_official_benchmarks_apply_to_every_firm_and_check_candidate_order():
    config = review()
    config["outcomes"] = {"2025_Gov-G_XX": {"parties": ["DEM", "REP"], "candidateVotes": [550, 440], "totalVotes": 1000, "source": "synthetic official source"}}
    kept, _ = importer.prepare([row(), row("2", "12", "Beta")], config)
    assert [r["actual"] for r in kept] == [[.55, .44], [.55, .44]]
    with pytest.raises(ValueError, match="candidate order"):
        importer.prepare([row(cand1_party="REP")], config)


def test_zero_share_is_preserved_and_missing_is_not_zero():
    kept, _ = importer.prepare([row(cand1_pct=0, cand1_actual=0), row("2", cand1_pct=None, cand1_actual=0)], review())
    assert kept[0]["polls"][0] == kept[0]["actual"][0] == 0
    assert kept[1]["polls"][0] is None


def test_numeric_identity_collision_cannot_merge_an_individual_with_a_joint_firm(db, monkeypatch):
    db.add(ph.Pollster(id="fte:11", name="Alpha/Beta", country="USA", kind="firm", source="fivethirtyeight"))
    db.commit()
    load(db, monkeypatch, [row()])
    assert db.get(ph.Pollster, "fte:11").name == "Alpha/Beta"
    assert db.query(ph.HistoricalSurvey).one().pollster_id == "silver:11"
    with pytest.raises(ValueError, match="identity requires review"):
        importer.prepare([row(name="Different organization")], review())


def test_later_source_changes_fail_instead_of_rewriting_imported_evidence(db, monkeypatch):
    load(db, monkeypatch, [row()])
    db.commit()
    with pytest.raises(ValueError, match="question differs"):
        load(db, monkeypatch, [row(cand1_pct=55)])
    db.rollback()
    assert db.query(ph.HistoricalQuestion).one().cand1_pct == .51


def test_ratings_include_2025_after_import_and_coverage_text_reports_sources(db, monkeypatch):
    load(db, monkeypatch, [row(), row("2", "12", "Beta", cand1_pct=53)])
    result = rater.publish(db, date(2026, 10, 30))
    version = db.get(ph.RatingVersion, result["version"])
    assert "Silver Bulletin" in version.data_note and "2025-11-04" in version.data_note
    assert "2024 cycle onward" not in version.data_note
    assert result["comparisons"] == 2
    assert db.query(ph.PollsterRatingSnapshot).filter_by(status="PROVISIONAL").count() == 2
    assert db.query(ph.RatingVersion).filter_by(active=True).count() == 1


def test_reviewed_expanded_name_reuses_existing_organization_and_never_replaces_alias(db, monkeypatch):
    db.add(ph.Pollster(id="fte:11", name="Alpha Institute", country="USA", kind="firm", source="fivethirtyeight"))
    db.commit()
    config = deepcopy(review())
    config["pollsters"]["11"].update(pollsterId="fte:11", canonicalName="Alpha Institute")
    load(db, monkeypatch, [row()], config)
    assert db.query(ph.Pollster).count() == 1
    assert db.query(ph.HistoricalSurvey).one().pollster_id == "fte:11"
    assert {a.label for a in db.query(ph.PollsterAlias)} == {"Alpha", "Alpha Institute"}


def test_targeted_import_does_not_add_other_pollsters_or_their_history(db, monkeypatch):
    monkeypatch.setattr(importer, "workbook_rows", lambda payload: [row(), row("2", "12", "Beta")])
    result = importer.load(db, b"synthetic source", review(), pollster_ids={"11"})
    assert result["selected_questions"] == 1
    assert [p.name for p in db.query(ph.Pollster)] == ["Alpha"]
    assert db.query(ph.HistoricalSurvey).count() == 1
    assert db.query(ph.HistoricalQuestion).count() == 1
