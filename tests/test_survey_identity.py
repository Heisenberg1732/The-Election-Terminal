"""One survey counted once, two firms' same-day polls both kept (app/services/survey_identity.py) -- and the Wikipedia importer that used to drop the second one."""
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Poll, Race, State
from app.services import polling_review_queue
from app.services import survey_identity as si
from ingestion import load_wikipedia_polls as lwp

DAY = date(2026, 10, 20)


def _rec(pollster, day=DAY, sample=None, responses=None, scenario=None):
    return si.SurveyRecord(pollster, day, sample, responses, None, scenario)


def test_the_same_pollster_on_the_same_day_is_one_survey_however_it_is_written():
    assert si.classify(_rec("Emerson College"), _rec("emerson-college")) == si.SAME
    assert si.classify(_rec("Ipsos / Reuters"), _rec("ipsos reuters")) == si.SAME


def test_two_unrelated_firms_ending_the_same_day_are_two_surveys():
    assert si.classify(_rec("Siena College", sample=800), _rec("Quinnipiac University", sample=800)) == si.NEW


def test_a_label_that_might_be_the_same_organisation_waits_for_review():
    assert si.classify(_rec("Emerson College Polling"), _rec("Emerson College")) == si.UNCERTAIN
    assert si.classify(_rec("A Pollster", responses={"a": 0.5, "b": 0.4}), _rec("Another Firm", responses={"a": 0.5, "b": 0.4})) == si.UNCERTAIN    # identical toplines: a syndicated copy?


def test_a_different_date_or_scenario_is_never_a_duplicate():
    assert si.classify(_rec("Siena College"), _rec("Siena College", day=date(2026, 10, 21))) == si.NEW
    assert si.classify(_rec("Siena College", scenario="rcv-final"), _rec("Siena College")) == si.NEW


def test_a_same_survey_match_outranks_an_uncertain_one():
    stored = [_rec("Emerson College"), _rec("Siena College")]
    verdict, match = si.decide(_rec("Siena College"), stored)
    assert verdict == si.SAME and match.pollster == "Siena College"
    assert si.decide(_rec("Gallup"), stored)[0] == si.NEW


def test_a_reviewed_alias_makes_two_labels_one_organisation():
    alias_of = si.aliases_from_rules([{"name": "Emerson College Polling", "aliases": ["Emerson College", "Emerson"]}])
    assert si.classify(_rec("Emerson"), _rec("Emerson College Polling"), alias_of=alias_of) == si.SAME


def _db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="01", name="Alabama", abbr="AL", timezone_ids="America/Chicago"))
    db.flush()
    office = Office(type=OfficeType.SENATE, state_fips="01")
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3))
    db.add(race)
    db.flush()
    a, b = Candidate(race_id=race.id, name="Alice Able", party="DEM"), Candidate(race_id=race.id, name="Bob Baker", party="REP")
    db.add_all([a, b])
    db.commit()
    return db, race


def _run_import(db, race, rows, monkeypatch, tmp_path):
    monkeypatch.setattr(lwp, "resolve_page_title", lambda *a, **k: ("Page", True))
    monkeypatch.setattr(lwp, "fetch_wikitext", lambda title: "wikitext")
    monkeypatch.setattr(lwp, "extract_polling_wikitext", lambda text, path: "section")
    monkeypatch.setattr(lwp, "build_ref_map", lambda text: {})
    monkeypatch.setattr(lwp, "split_wikitables", lambda section: ["t"])
    monkeypatch.setattr(lwp, "parse_table_rows", lambda table: (["Poll source", "Date", "Sample size", "Alice Able", "Bob Baker"], rows))
    monkeypatch.setattr(lwp, "extract_row_source_url", lambda cell, refs: f"https://example.test/{cell}")
    monkeypatch.setattr(lwp, "parse_field_end_date", lambda cell: DAY)
    monkeypatch.setattr(polling_review_queue, "QUEUE_PATH", tmp_path / "queue.json")
    return lwp.process_race(db, race, "AL", dry_run=False)


def test_the_importer_keeps_two_firms_polls_that_end_on_the_same_day(monkeypatch, tmp_path):
    db, race = _db()
    rows = [["Siena College", "Oct 18-20", "800 (LV)", "48%", "44%"], ["Quinnipiac University", "Oct 17-20", "1,100 (LV)", "46%", "45%"]]
    stats = _run_import(db, race, rows, monkeypatch, tmp_path)
    assert stats["inserted"] == 2 and stats["skipped_dup"] == 0
    assert {p.pollster for p in db.query(Poll).all()} == {"Siena College", "Quinnipiac University"}


def test_the_importer_counts_a_repeated_release_once_and_queues_a_maybe_same_firm(monkeypatch, tmp_path):
    db, race = _db()
    first = [["Siena College", "Oct 18-20", "800 (LV)", "48%", "44%"]]
    assert _run_import(db, race, first, monkeypatch, tmp_path)["inserted"] == 1
    again = _run_import(db, race, first, monkeypatch, tmp_path)                       # the very same release seen again
    assert again["inserted"] == 0 and again["skipped_dup"] == 1
    related = [["Siena College Research Institute", "Oct 18-20", "800 (LV)", "48%", "44%"]]
    queued = _run_import(db, race, related, monkeypatch, tmp_path)
    assert queued["inserted"] == 0 and queued.get("skipped_uncertain") == 1
    assert db.query(Poll).count() == 1                                                 # nothing inserted twice, nothing deleted
    items = polling_review_queue.load(tmp_path / "queue.json")
    assert len(items) == 1 and items[0]["new_pollster"] == "Siena College Research Institute" and items[0]["stored_pollster"] == "Siena College"
