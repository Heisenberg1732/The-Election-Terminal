"""Scheduled grading: no early runs, exact matches, finality, retries, rollback."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, CallBasis, ElectionType, GenericBallotPoll, Office, OfficeType, Poll, PollResponse, Race, RaceStatus, ResultSnapshot, State
from app.models import polling_history as ph
from app.services import poll_score_refresh as job
from ingestion import archive_completed_2026_polls as archive

NOW = datetime(2027, 1, 1, 5, 10, tzinfo=timezone.utc)
FINAL = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


@pytest.fixture
def setup(tmp_path):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as db:
        db.add(State(fips="21", abbr="KY", name="Kentucky", timezone_ids="America/New_York"))
        office = Office(type=OfficeType.SENATE, state_fips="21")
        db.add(office)
        db.flush()
        race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3),
                    status=RaceStatus.CALLED, call_basis=CallBasis.PROVIDER_FINAL, final_check_completed_at=FINAL + timedelta(seconds=1))
        db.add(race)
        db.flush()
        for name, party, votes in [("Democrat", "DEM", 560), ("Republican", "REP", 440)]:
            c = Candidate(race_id=race.id, name=name, party=party)
            db.add(c)
            db.flush()
            db.add(ResultSnapshot(race_id=race.id, candidate_id=c.id, votes=votes, vote_pct=votes / 1000,
                                  pct_reporting=1, is_final=True, timestamp=FINAL))
        db.flush()
        candidates = db.query(Candidate).order_by(Candidate.id).all()
        for name, pct in [("Alpha", .51), ("Beta", .54)]:
            poll = Poll(race_id=race.id, pollster=name, field_end_date=date(2026, 10, 30), sample_size=800,
                        source_url=f"https://example.test/{name}")
            db.add(poll)
            db.flush()
            db.add_all([PollResponse(poll_id=poll.id, candidate_id=candidates[0].id, pct=pct),
                        PollResponse(poll_id=poll.id, candidate_id=candidates[1].id, pct=.45)])
        db.commit()
    config = tmp_path / "schedule.json"
    config.write_text(json.dumps({"enabled": True, "runAt": "2027-01-01T00:10:00-05:00", "timezone": "America/New_York",
                                 "watchUntil": "2027-02-01T00:00:00-05:00", "retryHours": 24}))
    kwargs = {"config_path": config, "state_path": tmp_path / "state.json", "lock_path": tmp_path / "job.lock"}
    yield factory, kwargs
    engine.dispose()


def test_exact_eastern_due_time_and_missed_run_catchup(setup):
    factory, paths = setup
    before = job.run_once(lambda: pytest.fail("database accessed before due"), now=NOW - timedelta(seconds=1), **paths)
    assert before["status"] == "scheduled" and not paths["state_path"].exists()
    result = job.run_once(factory, now=NOW + timedelta(days=2), **paths)
    assert result["rating_version"] == 1 and result["coverage"]["accepted_questions"] == 2
    with factory() as db:
        assert db.query(ph.HistoricalQuestion).count() == 2
        assert db.query(ph.RatingVersion).filter_by(active=True).count() == 1


def test_no_repeat_publication_for_identical_votes_even_after_restart(setup):
    factory, paths = setup
    first = job.run_once(factory, now=NOW, **paths)
    again = job.run_once(factory, now=NOW + timedelta(days=1), **paths)
    assert again["rating_version"] == first["rating_version"]
    with factory() as db:
        assert db.query(ph.RatingVersion).count() == 1
    # A crash after DB publication but before the checkpoint is also idempotent.
    paths["state_path"].unlink()
    recovered = job.run_once(factory, now=NOW + timedelta(days=2), **paths)
    assert recovered["rating_version"] == first["rating_version"]


@pytest.mark.parametrize("change", ["not_final", "missing_check", "partial", "unknown_share", "new_nonfinal"])
def test_called_races_or_incomplete_data_never_train_a_score(setup, change):
    factory, paths = setup
    with factory() as db:
        race = db.query(Race).one()
        result = db.query(ResultSnapshot).first()
        if change == "not_final":
            result.is_final = False
        elif change == "missing_check":
            race.final_check_completed_at = None
        elif change == "partial":
            result.pct_reporting = .99
        elif change == "unknown_share":
            result.vote_pct = None
        else:
            db.add(ResultSnapshot(race_id=race.id, candidate_id=result.candidate_id, votes=560, vote_pct=.56,
                                  pct_reporting=.99, is_final=False, timestamp=FINAL + timedelta(seconds=1)))
        db.commit()
    state = job.run_once(factory, now=NOW, **paths)
    assert state["status"] == "waiting_for_final_results"
    with factory() as db:
        assert db.query(ph.HistoricalQuestion).count() == db.query(ph.RatingVersion).count() == 0


def test_duplicate_releases_count_once_and_conflicting_variants_are_excluded(setup):
    factory, _ = setup
    with factory() as db:
        first = db.query(Poll).filter_by(pollster="Alpha").one()
        duplicate = Poll(race_id=first.race_id, pollster=first.pollster, field_end_date=first.field_end_date,
                         sample_size=first.sample_size, source_url=first.source_url)
        db.add(duplicate)
        db.flush()
        for r in db.query(PollResponse).filter_by(poll_id=first.id).all():
            db.add(PollResponse(poll_id=duplicate.id, candidate_id=r.candidate_id, pct=r.pct))
        db.commit()
        pairs, _ = archive.collect(db, NOW)
        assert len(pairs) == 2
        db.query(PollResponse).filter_by(poll_id=duplicate.id).first().pct = .50
        db.commit()
        pairs, report = archive.collect(db, NOW)
        assert len(pairs) == 1
        assert report["excluded"]["ambiguous variants of the same fielding and contest"] == 2


def test_generic_ballot_does_not_use_a_partial_national_house_total(setup):
    factory, _ = setup
    with factory() as db:
        db.add(GenericBallotPoll(pollster="Alpha", field_end_date=date(2026, 10, 20), source_url="https://example.test/generic"))
        db.commit()
        pairs, coverage = archive.collect(db, NOW)
        assert "national_house" in coverage["pending"]
        assert not any(p["ballot"] == "House-G-US" for p in pairs)


def test_atomic_failure_keeps_the_previous_rating_version_and_retries(setup, monkeypatch):
    from ingestion import rate_pollsters
    factory, paths = setup
    with factory() as db:
        db.add(ph.RatingVersion(cutoff=date(2026, 10, 30), method_version="old", data_note="old", pollsters=0, active=True))
        db.commit()
    monkeypatch.setattr(rate_pollsters, "publish", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("test publication failure")))
    result = job.run_once(factory, now=NOW, **paths)
    assert result["status"] == "error" and "test publication failure" in result["last_error"]
    with factory() as db:
        assert db.query(ph.HistoricalQuestion).count() == 0
        assert db.query(ph.RatingVersion).filter_by(active=True).one().method_version == "old"


def test_corrected_final_counts_republish_and_preserve_poll_shares(setup):
    factory, paths = setup
    initial = job.run_once(factory, now=NOW, **paths)
    with factory() as db:
        before = [(r.poll_id, r.candidate_id, r.pct) for r in db.query(PollResponse)]
        for result in db.query(ResultSnapshot):
            result.vote_pct = .57 if result.votes == 560 else .43
            result.votes = 570 if result.votes == 560 else 430
        db.commit()
    corrected = job.run_once(factory, now=NOW + timedelta(days=1), **paths)
    assert corrected["rating_version"] != initial["rating_version"]
    with factory() as db:
        assert before == [(r.poll_id, r.candidate_id, r.pct) for r in db.query(PollResponse)]
        assert db.query(ph.HistoricalOutcome).one().cand1_actual == .57


def test_two_scheduler_processes_cannot_overlap(setup):
    factory, paths = setup
    with job.single_writer(paths["lock_path"]) as held:
        assert held
        assert job.run_once(factory, now=NOW, **paths)["status"] == "busy"


def test_evidence_hash_ignores_receipt_times_but_not_changed_votes(setup):
    factory, _ = setup
    with factory() as db:
        pairs, _ = archive.collect(db, NOW)
    digest = job.evidence_digest(pairs)
    pairs[0]["evidence"] = "new receipt time"
    assert job.evidence_digest(pairs) == digest
    pairs[0]["actual"][0] += .001
    assert job.evidence_digest(pairs) != digest
