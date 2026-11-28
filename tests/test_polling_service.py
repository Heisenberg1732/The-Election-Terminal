from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import (
    Candidate,
    ElectionType,
    Office,
    OfficeType,
    Poll,
    PollResponse,
    Race,
    RaceStatus,
    State,
)
from app.services.polling_service import average_polling, recency_weight


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _make_race(db):
    db.add(State(fips="33", name="New Hampshire", abbr="NH", timezone_ids="America/New_York"))
    office = Office(type=OfficeType.SENATE, state_fips="33")
    db.add(office)
    db.flush()
    race = Race(
        office_id=office.id, election_type=ElectionType.GENERAL,
        election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING,
    )
    db.add(race)
    db.flush()
    dem = Candidate(race_id=race.id, name="Dem Candidate", party="DEM")
    rep = Candidate(race_id=race.id, name="Rep Candidate", party="REP")
    db.add_all([dem, rep])
    db.flush()
    db.commit()
    return race, dem, rep


def test_average_polling_none_when_no_polls():
    db = _make_db()
    race, _dem, _rep = _make_race(db)
    assert average_polling(db, race) is None


def test_average_polling_reflects_newly_added_poll():
    """Proves the aggregate genuinely recomputes from whatever Poll rows
    exist at call time -- the guarantee the daily multi-source refresh
    routine depends on: a poll landing (from the automated Wikipedia sweep
    or the LLM-driven multi-source check) must change what this function
    returns on the very next call, with no cache to invalidate. Poll dates
    are relative to today (not fixed calendar dates) so this test stays
    valid regardless of when it's actually run -- recency_weight (see
    polling_service.py's own module docstring) is itself a function of
    real wall-clock "today", so a hardcoded past date would silently drift
    out of its own intended weight band as real time passes."""
    db = _make_db()
    race, dem, rep = _make_race(db)
    today = date.today()

    poll = Poll(
        race_id=race.id, pollster="Pollster A", field_end_date=today - timedelta(days=3),
        source_url="https://example.test/poll-a",
    )
    db.add(poll)
    db.flush()
    db.add_all([
        PollResponse(poll_id=poll.id, candidate_id=dem.id, pct=0.50),
        PollResponse(poll_id=poll.id, candidate_id=rep.id, pct=0.45),
    ])
    db.commit()

    result = average_polling(db, race)
    assert result is not None
    by_name = {c["name"]: c["avg_pct"] for c in result["averaged"]}
    # A single poll's own weight cancels out of its own weighted average
    # (pct * w / w == pct) regardless of recency_weight's own real value --
    # this assertion holds whether or not the poll happens to still be
    # inside the real grace window.
    assert by_name["Dem Candidate"] == pytest.approx(0.50)
    assert by_name["Rep Candidate"] == pytest.approx(0.45)
    assert all(c["n_polls"] == 1 for c in result["averaged"])

    # A second, much OLDER poll lands -- the average must shift to fold it
    # in, weighted by real recency (see recency_weight), not just a plain
    # 50/50 blend of the two raw toplines.
    poll2 = Poll(
        race_id=race.id, pollster="Pollster B", field_end_date=today - timedelta(days=100),
        source_url="https://example.test/poll-b",
    )
    db.add(poll2)
    db.flush()
    db.add_all([
        PollResponse(poll_id=poll2.id, candidate_id=dem.id, pct=0.60),
        PollResponse(poll_id=poll2.id, candidate_id=rep.id, pct=0.35),
    ])
    db.commit()

    result2 = average_polling(db, race)
    by_name2 = {c["name"]: c["avg_pct"] for c in result2["averaged"]}
    w1 = recency_weight(today - timedelta(days=3))
    w2 = recency_weight(today - timedelta(days=100))
    # The fresh poll (3 days old) must count for meaningfully more than
    # the 100-day-old one -- the whole real point of this handicap.
    assert w1 > w2
    expected_dem = (0.50 * w1 + 0.60 * w2) / (w1 + w2)
    expected_rep = (0.45 * w1 + 0.35 * w2) / (w1 + w2)
    assert by_name2["Dem Candidate"] == pytest.approx(expected_dem)
    assert by_name2["Rep Candidate"] == pytest.approx(expected_rep)
    # The weighted result must sit strictly between the two raw toplines,
    # closer to the fresher poll's own real number than a plain unweighted
    # 50/50 average would be.
    plain_average_dem = (0.50 + 0.60) / 2
    assert abs(by_name2["Dem Candidate"] - 0.50) < abs(plain_average_dem - 0.50)
    assert all(c["n_polls"] == 2 for c in result2["averaged"])


# ---- Brazil: per-poll margin, and the margin of an average with no historical miss available ----------------------------------------------------------------------
def test_random_effects_margin_adds_poll_disagreement_to_sampling_and_refuses_too_few_polls():
    import math

    import pytest

    from app.services import polling_service

    n = 1000
    same = polling_service.random_effects_margin([0.40, 0.40, 0.40, 0.40], [n] * 4)
    v = polling_service.DESIGN_EFFECT * 0.4 * 0.6 / n
    assert same["margin_between"] == 0.0 and same["margin_of_error"] == pytest.approx(polling_service.Z_95 * math.sqrt(v / 4))   # identical polls: only sampling
    spread = polling_service.random_effects_margin([0.34, 0.38, 0.42, 0.46], [n] * 4)
    assert spread["margin_between"] > 0 and spread["margin_of_error"] > same["margin_of_error"] and spread["polls"] == 4              # disagreement widens it
    assert polling_service.random_effects_margin([0.4, 0.5], [n, n]) is None                                                         # fewer than 3 polls: no margin is made up
    assert polling_service.random_effects_margin([0.4, 0.4, 0.4], [None, None, n]) is None                                           # a missing sample size is never guessed


def test_brazil_polls_carry_their_published_margin_and_the_average_is_never_tighter_than_a_typical_poll():
    from fastapi.testclient import TestClient

    from app.main import app

    data = TestClient(app).get("/api/brazil/polling/round1").json()
    assert data["polls"] and all(p["margin_of_error"] is not None and 0.003 < p["margin_of_error"] < 0.08 for p in data["polls"])
    window = [p["margin_of_error"] for p in data["polls"][: data["n_polls"]]]
    top = data["candidates"][0]
    assert top["margin_of_error"] >= 0.99 * (sum(window) / len(window)) * 0.9 and "average of the" in top["margin_detail"]
