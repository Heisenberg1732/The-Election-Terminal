"""Sourced roster import is idempotent and does not copy November votes."""

from copy import deepcopy
from datetime import time
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from app.db import Base
from app.models.election import State, Office, OfficeType, Race, Candidate, PollClose, ElectionType, ResultSnapshot
from app.services.louisiana_results import choice_identity
from ingestion import load_louisiana_runoffs as loader

SOURCE = json.loads((Path(__file__).parent / "fixtures/louisiana_runoff_announcements_20261103.json").read_text())


def announcements():
    return loader.announced_rosters(SOURCE["index"], SOURCE["meta"], SOURCE["votes"])


def database():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = Session(engine)
    db.add(State(fips="22", name="Louisiana", abbr="LA", timezone_ids="America/Chicago"))
    db.add(PollClose(state_fips="22", election_date=loader.RUNOFF_DATE, local_close_time=time(20), timezone="America/Chicago", notes="Sourced U.S. House runoff"))
    for r in announcements():
        office = Office(type=OfficeType.HOUSE, state_fips="22", district=r["district"])
        db.add(office)
        db.flush()
        first = Race(office_id=office.id, election_date=loader.FIRST_DATE, election_type=ElectionType.GENERAL)
        db.add(first)
        db.flush()
        for c in r["choices"]:
            name, party = choice_identity(c["sourceLabel"])
            db.add(Candidate(race_id=first.id, name=name, party=party))
    db.commit()
    return db


def test_real_sos_marks_both_house_five_and_six_for_runoff():
    rows = announcements()
    assert {x["district"] for x in rows} == {"05", "06"}
    six = next(r for r in rows if r["district"] == "06")
    assert {choice_identity(c["sourceLabel"])[0] for c in six["choices"]} == {"chaunabanks", "blakemiguez"}


def test_import_is_idempotent_and_no_november_votes_are_copied():
    db = database()
    try:
        first = loader.apply_rosters(db, announcements())
        db.commit()
        second = loader.apply_rosters(db, announcements())
        db.commit()
        assert first == second and len(first) == 2
        assert db.scalar(select(func.count()).select_from(Race)) == 4
        assert db.scalar(select(func.count()).select_from(ResultSnapshot)) == 0
        assert len(db.scalars(select(Race).where(Race.is_runoff.is_(True))).all()) == 2
    finally:
        db.close()


def test_refuses_inconsistent_source_decision():
    bad = deepcopy(SOURCE)
    choices = bad["votes"]["Races"]["Race"][0]["Choice"]
    next(c for c in choices if c.get("Outcome") == "Runoff")["Outcome"] = "Elected"
    with pytest.raises(ValueError, match="Ambiguous"):
        loader.announced_rosters(bad["index"], bad["meta"], bad["votes"])


def test_mismatched_database_roster_is_not_silently_replaced():
    db = database()
    try:
        loader.apply_rosters(db, announcements())
        db.commit()
        runoff = db.scalar(select(Race).where(Race.is_runoff.is_(True)))
        runoff.candidates[0].name = "Wrong candidate"
        db.commit()
        with pytest.raises(ValueError, match="destructive"):
            loader.apply_rosters(db, announcements())
        db.rollback()
        assert db.get(Race, runoff.id).candidates[0].name == "Wrong candidate"
    finally:
        db.close()
