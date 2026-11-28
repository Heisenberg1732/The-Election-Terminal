"""Historical polling storage, the FiveThirtyEight-format importer, scoring/publication of rating versions and the label inventory. Synthetic data in the corpus's own format; the real
corpus is exercised by the measured runs, not by CI."""
import csv
import io
import json
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.election  # noqa: F401
import app.models.polling_history as ph
from app.db import Base
from ingestion import load_fte_raw_polls as importer
from ingestion import pollster_label_inventory as inventory
from ingestion import rate_pollsters as rater

COLUMNS = ["poll_id", "question_id", "race_id", "cycle", "location", "type_simple", "race", "pollster", "pollster_rating_id", "aapor_roper", "inactive", "methodology",
           "transparency_score", "partisan", "polldate", "electiondate", "time_to_election", "samplesize", "cand1_name", "cand1_id", "cand1_party", "cand1_pct", "cand1_actual",
           "cand2_name", "cand2_id", "cand2_party", "cand2_pct", "cand2_actual", "margin_poll", "margin_actual"]


def row(poll, question, race, pollster, pid, polldate, c1, c2, a1=51.0, a2=47.0, election="2020-11-03", cycle="2020", typ="Sen-G", name1="Dem Name", name2="Rep Name", partisan="NA"):
    return {"poll_id": poll, "question_id": question, "race_id": race, "cycle": cycle, "location": "XX", "type_simple": typ, "race": f"{cycle}_{typ}_XX", "pollster": pollster,
            "pollster_rating_id": pid, "aapor_roper": "TRUE", "inactive": "FALSE", "methodology": "Live Phone", "transparency_score": "7", "partisan": partisan, "polldate": polldate,
            "electiondate": election, "time_to_election": "5", "samplesize": "800", "cand1_name": name1, "cand1_id": "1", "cand1_party": "DEM", "cand1_pct": c1, "cand1_actual": a1,
            "cand2_name": name2, "cand2_id": "2", "cand2_party": "REP", "cand2_pct": c2, "cand2_actual": a2, "margin_poll": "0", "margin_actual": "0"}


def make_csv(rows):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


NORMAL = [
    row("1", "10", "100", "Alpha Polling", "11", "2020-10-30", "52", "45"),                 # 7.0 - 4.0 = +3.0 pp error
    row("2", "11", "100", "Beta Research", "12", "2020-10-28", "49", "46"),                 # 3.0 - 4.0 = -1.0 pp
]


def test_the_importer_converts_percentages_keeps_provenance_and_is_idempotent(db):
    report = importer.load(db, make_csv(NORMAL))
    assert report["surveys_added"] == 2 and report["questions_added"] == 2 and report["outcomes_added"] == 1 and report["pollsters_added"] == 2
    q = db.query(ph.HistoricalQuestion).filter_by(source_question_id="10").one()
    assert (q.cand1_pct, q.cand2_pct) == (0.52, 0.45)                                       # 0-100 text -> 0-1 fractions
    outcome = db.get(ph.HistoricalOutcome, "fte:race:100")
    assert (outcome.cand1_actual, outcome.cand2_actual) == (0.51, 0.47) and outcome.known_on == date(2020, 11, 3) and "CC BY 4.0" in outcome.source_note
    survey = db.get(ph.HistoricalSurvey, q.survey_id)
    assert survey.field_date_kind == "median_field_date" and len(survey.source_file_sha256) == 64 and survey.pollster_id == "fte:11"
    again = importer.load(db, make_csv(NORMAL))
    assert not any(k.endswith("_added") for k in again)                                     # a second run adds nothing
    assert db.query(ph.HistoricalSurvey).count() == 2


def test_rows_that_cannot_be_scored_are_kept_out_with_a_counted_reason(db):
    rows = NORMAL + [
        row("3", "12", "100", "Old Poll", "13", "2015-12-30", "50", "40", election="2016-11-08", cycle="2016"),              # before 2016-01-01
        row("4", "13", "200", "No Result", "14", "2020-10-01", "50", "40", a1="NA", a2="NA"),                               # no actual outcome
        row("5", "14", "300", "Bad Date", "15", "not a date", "50", "40"),
    ]
    report = importer.load(db, make_csv(rows))
    assert report["skipped_before_cutoff"] == 1 and report["skipped_no_outcome"] == 1 and report["skipped_unknown_dates"] == 1
    assert db.query(ph.HistoricalSurvey).count() == 2                                       # only the two scorable surveys exist; nothing was invented for the others
    with pytest.raises(ValueError):
        importer.load(db, make_csv([row("6", "15", "400", "Wild", "16", "2020-10-01", "150", "40")]))                      # a share outside 0-100 is refused outright


def test_missing_shares_are_not_zero_and_excluded_polls_keep_their_reason(db):
    rows = NORMAL + [
        row("7", "20", "100", "Gamma", "17", "2020-10-20", "NA", "45"),                     # did not report candidate 1
        row("8", "21", "100", "Delta", "18", "2020-11-10", "50", "45"),                     # fielded after the election
    ]
    importer.load(db, make_csv(rows))
    comparisons, written = rater.build_comparisons(db, "test-method")
    assert written == 4 and len(comparisons) == 2
    reasons = {e.question_id: e.exclusion_reason for e in db.query(ph.PollEvaluation).filter_by(eligible=False)}
    assert sorted(reasons.values()) == ["fielded after the election", "poll did not report both top-two candidates"]
    q1 = db.query(ph.HistoricalQuestion).filter_by(source_question_id="10").one()
    ev = db.query(ph.PollEvaluation).filter_by(question_id=q1.id).one()
    assert ev.signed_error_pp == pytest.approx(3.0) and ev.poll_margin_pp == pytest.approx(7.0) and ev.result_margin_pp == pytest.approx(4.0) and ev.horizon == "0-7"
    comparisons2, written2 = rater.build_comparisons(db, "test-method")
    assert written2 == 4 and db.query(ph.PollEvaluation).filter_by(method_version="test-method").count() == 4        # re-evaluating replaces, never duplicates


def test_publishing_creates_one_active_version_keeps_the_previous_and_supports_rollback(db):
    importer.load(db, make_csv(NORMAL))
    first = rater.publish(db, date(2026, 10, 23))
    second = rater.publish(db, date(2026, 10, 24))
    versions = db.query(ph.RatingVersion).order_by(ph.RatingVersion.id).all()
    assert [v.active for v in versions] == [False, True] and first["version"] == versions[0].id and second["version"] == versions[1].id
    from app.services import pollster_grading_service as grading

    assert versions[1].method_version == grading.METHOD_VERSION
    assert grading.SCORING_NOTE in versions[1].data_note
    for snap in db.query(ph.PollsterRatingSnapshot).filter_by(version_id=versions[1].id):
        if snap.grade is not None:
            # This fixture contains one unique scored survey per organization.
            assert snap.grade_score == grading.accuracy_bias_score(snap.mean_abs_error_pp,snap.rmse_pp,snap.political_lean,snap.n_eff,survey_evidence=1)
            assert snap.multiplier == grading.score_multiplier(snap.grade_score)
    rater.activate_version(db, versions[0].id)                                              # rollback
    assert [v.active for v in db.query(ph.RatingVersion).order_by(ph.RatingVersion.id)] == [True, False]
    with pytest.raises(ValueError):
        rater.activate_version(db, 999)


def test_a_failure_while_publishing_leaves_the_last_good_version_active(db, monkeypatch):
    importer.load(db, make_csv(NORMAL))
    rater.publish(db, date(2026, 10, 23))
    monkeypatch.setattr(rater, "activate_version", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash at activation")))
    with pytest.raises(RuntimeError):
        rater.publish(db, date(2026, 10, 24))
    db.rollback()
    active = db.query(ph.RatingVersion).filter_by(active=True).all()
    assert len(active) == 1 and active[0].cutoff == date(2026, 10, 23)                      # readers still see the complete previous version
    assert db.query(ph.RatingVersion).count() == 1                                          # the half-built one was rolled back with it


def test_ratings_use_only_outcomes_known_by_the_cutoff(db):
    importer.load(db, make_csv(NORMAL + [row("9", "30", "500", "Alpha Polling", "11", "2022-10-30", "52", "45", election="2022-11-08", cycle="2022", a1=51.0, a2=47.0)]))
    early = rater.publish(db, date(2021, 1, 1))                                             # the 2022 outcome did not exist yet
    version = db.get(ph.RatingVersion, early["version"])
    alpha = db.query(ph.PollsterRatingSnapshot).filter_by(version_id=version.id, pollster_id="fte:11").one()
    assert alpha.contests == 0 or alpha.surveys >= 1
    late = rater.publish(db, date(2026, 1, 1))
    alpha_late = db.query(ph.PollsterRatingSnapshot).filter_by(version_id=late["version"], pollster_id="fte:11").one()
    assert alpha_late.surveys == 2 and alpha.surveys == 1                                   # later evidence appears only in the later cutoff's version


def test_a_pollster_with_no_peers_in_its_context_is_not_yet_graded_and_neutral(db):
    importer.load(db, make_csv([row("1", "10", "100", "Alone", "11", "2020-10-30", "52", "45")]))
    rater.publish(db, date(2026, 10, 23))
    snapshot = db.query(ph.PollsterRatingSnapshot).one()
    assert snapshot.grade is None and snapshot.status == "NOT_YET_GRADED" and snapshot.multiplier == 0.65          # a lone firm has no peer baseline: no invented grade


def test_reviewed_partnership_without_history_remains_visible_after_republication(db):
    importer.load(db, make_csv(NORMAL))
    db.add(ph.Pollster(id="reviewed:joint", name="Reviewed joint poll", kind="partnership", country="USA", source="reviewed"))
    db.add(ph.Pollster(id="reviewed:foreign", name="Foreign firm", kind="firm", country="CAN", source="reviewed"))
    db.flush()
    from app.services import pollster_ratings
    for cutoff in (date(2026, 10, 23), date(2026, 10, 24)):
        result = rater.publish(db, cutoff)
        snapshot = db.query(ph.PollsterRatingSnapshot).filter_by(version_id=result["version"], pollster_id="reviewed:joint").one()
        assert snapshot.grade_score is None and snapshot.grade is None
        assert snapshot.status == "NOT_YET_GRADED" and snapshot.multiplier == 0.65
        assert snapshot.surveys == snapshot.contests == 0
        assert pollster_ratings.directory(db, q="Reviewed joint")["total"] == 1
        assert pollster_ratings.suggest(db, "Reviewed joint")[0]["id"] == "reviewed:joint"
        assert db.query(ph.PollsterRatingSnapshot).filter_by(version_id=result["version"], pollster_id="reviewed:foreign").count() == 0
        assert db.get(ph.RatingVersion, result["version"]).pollsters == 3


# ---- label inventory ----------------------------------------------------------------------------------------------------------------------------------------------------
def test_inventory_keeps_labels_exactly_counts_sources_and_never_merges(tmp_path):
    (tmp_path / "france_polls.json").write_text(json.dumps({"firstRound": {"polls": [{"pollster": "Ipsos (scenario 1)", "fieldDate": "2026-10-01", "sourceUrl": "https://x"},
                                                                                     {"pollster": "Ipsos (scenario 2)", "fieldDate": "2026-10-01", "sourceUrl": "None"}]}}), encoding="utf-8")
    (tmp_path / "serbia_polls.json").write_text(json.dumps({"polls": [{"pollster": "Ipsos", "fieldDate": "2026-09-01", "sourceUrl": "https://y"}]}), encoding="utf-8")
    collector = inventory.Collector()
    collector.add("Emerson College", "sql:polls", "USA", date(2022, 5, 1))
    collector.add("Emerson College Polling", "sql:polls", "USA", date(2024, 5, 1))
    counts = inventory.collect_static(collector, tmp_path)
    manifest = inventory.build_manifest(collector, {"polls": 2}, counts, {"organizations": []})
    labels = {x["label"]: x for x in manifest["labels"]}
    assert set(labels) == {"Emerson College", "Emerson College Polling", "Ipsos (scenario 1)", "Ipsos (scenario 2)", "Ipsos"}          # every raw label stays its own row
    assert labels["Ipsos (scenario 2)"]["polls_without_source_url"] == 1 and labels["Ipsos"]["countries"] == ["SRB"] and labels["Ipsos (scenario 1)"]["countries"] == ["FRA"]
    assert manifest["reviewed_labels"] == 0 and manifest["open_labels"] == 5 and counts == {"france_polls.json": 2, "serbia_polls.json": 1}
    reviewed = inventory.build_manifest(collector, {}, counts, {"organizations": [{"id": "emerson", "aliases": [{"label": "Emerson College", "evidence_type": "x", "evidence_note": "y"}]}]})
    assert {x["label"]: x["status"] for x in reviewed["labels"]}["Emerson College"] == "reviewed" and reviewed["reviewed_labels"] == 1             # only an explicit reviewed entry resolves a label


def test_the_committed_alias_table_requires_evidence_and_lists_the_review_cases():
    table = json.loads(inventory.ALIASES.read_text(encoding="utf-8"))
    for org in table["organizations"]:
        for alias in org["aliases"]:
            assert alias["evidence_note"] and alias["evidence_type"], alias                  # no alias without evidence
    questions = " ".join(case["question"] for case in table["open_review_cases"])
    assert all(name in questions for name in ("Emerson", "YouGov", "Ipsos", "AARP"))
