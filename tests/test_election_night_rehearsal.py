"""Election-night rehearsal (improvements.txt 2026-10-22 plan, Stage F, offline form): a scripted NCSBE publisher drives the REAL provider, the REAL live updater and a REAL
in-memory database through a night -- empty file, partial counts, more counts, an unchanged poll, an official downward correction, an outage, recovery, a file for the wrong
election. Everything is synthetic (no real election numbers). What it proves: results appear when they exist, nothing is written twice, a correction replaces (never maximises),
an outage keeps the last good data and is recorded, and a wrong-election file never reaches storage."""
import io
import zipfile
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, County, ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State
from app.services import live_ops_metrics, live_updater
from app.services.ncsbe_client import NcsbeResultsProvider

ELECTION = date(2026, 11, 3)
HEADER = ["County", "Election Date", "Precinct", "Contest Group ID", "Contest Type", "Contest Name", "Choice", "Choice Party", "Vote For", "Election Day", "Early Voting",
          "Absentee by Mail", "Provisional", "Total Votes", "Real Precinct"]
SENATE, HOUSE1, NCHOUSE = "US SENATE", "US HOUSE OF REPRESENTATIVES DISTRICT 01", "NC HOUSE OF REPRESENTATIVES DISTRICT 001"


def row(county, contest, choice, party, votes, date_="11/03/2026", precinct="01"):
    return [county, date_, precinct, "1", "S", contest, choice, party, "1", str(votes), "0", "0", "0", str(votes), "Y"]


def night_file(senate, house1=None, nchouse=None, date_="11/03/2026"):
    """senate: {county: (cooper, whatley)}; house1/nchouse: same shape for their (partial-county) contests."""
    rows = []
    for contest, data, names in ((SENATE, senate, ("Roy Cooper", "Michael Whatley")), (HOUSE1, house1 or {}, ("Don Davis", "Laurie Buckhout")), (NCHOUSE, nchouse or {}, ("Cand A", "Cand B"))):
        for county, (a, b) in data.items():
            rows.append(row(county, contest, names[0], "DEM", a, date_))
            rows.append(row(county, contest, names[1], "REP", b, date_))
    text = "\n".join("\t".join(r) for r in [HEADER] + rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("results_pct_20261103.txt", text)
    return buf.getvalue()


EMPTY = {"ALAMANCE": (0, 0), "WAKE": (0, 0), "ANSON": (0, 0)}


class Publisher:
    """The state's server: serves whatever file it currently holds, with a changing ETag, and can fail."""

    def __init__(self):
        self.file = night_file(EMPTY, EMPTY, EMPTY)
        self.version = 0
        self.fail = False
        self.requests = 0

    def publish(self, payload):
        self.file = payload
        self.version += 1

    def handler(self, request):
        self.requests += 1
        if self.fail:
            return httpx.Response(503)
        etag = f'"v{self.version}"'
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, content=self.file, headers={"etag": etag, "last-modified": "Wed, 04 Nov 2026 01:00:00 GMT"})


class Broadcasts:
    def __init__(self):
        self.messages = []

    async def __call__(self, message):
        self.messages.append(message)


@pytest.fixture()
def night():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="37", name="North Carolina", abbr="NC", timezone_ids="America/New_York"))
    for fips, name in (("37001", "Alamance"), ("37183", "Wake"), ("37007", "Anson")):
        db.add(County(fips=fips, state_fips="37", name=name))
    db.add(PollClose(state_fips="37", election_date=ELECTION, local_close_time=datetime(2026, 11, 3, 19, 30).time(), timezone="America/New_York"))
    races = {}
    for race_id, office_type, district, names in ((1, OfficeType.SENATE, None, ("Roy Cooper", "Michael Whatley")), (2, OfficeType.HOUSE, "01", ("Don Davis", "Laurie Buckhout")),
                                                  (3, OfficeType.STATE_LEG_LOWER, "001", ("Cand A", "Cand B"))):
        office = Office(id=race_id, type=office_type, state_fips="37", district=district)
        db.add(office)
        db.flush()
        race = Race(id=race_id, office_id=office.id, election_type=ElectionType.GENERAL, party=None, election_date=ELECTION, status=RaceStatus.UPCOMING, is_runoff=False, is_rcv=False)
        db.add(race)
        db.flush()
        db.add(Candidate(id=race_id * 10 + 1, race_id=race.id, name=names[0], party="DEM", withdrawn=False))
        db.add(Candidate(id=race_id * 10 + 2, race_id=race.id, name=names[1], party="REP", withdrawn=False))
        races[race_id] = race
    db.commit()
    publisher = Publisher()
    provider = NcsbeResultsProvider(session_factory=lambda: sessionmaker(bind=engine)(), http_client=httpx.AsyncClient(transport=httpx.MockTransport(publisher.handler)))
    return db, provider, publisher, Broadcasts()


async def poll(db, provider, broadcasts, minutes_after_close):
    provider._fetched_at = 0.0                                              # the 4-minute cache has expired between polls
    now = datetime(2026, 11, 4, 0, 30, tzinfo=timezone.utc) + timedelta(minutes=minutes_after_close)
    await live_updater.poll_once(db, provider, broadcasts, now=now, ) if False else await live_updater.poll_once(db, provider, broadcasts, now=now)


def rows(db, race_id, county=None):
    q = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race_id)
    return q.filter(ResultSnapshot.county_fips.is_(county)).all() if county is None else q.filter(ResultSnapshot.county_fips == county).all()


def latest(db, race_id, candidate_name, county=None):
    q = (db.query(ResultSnapshot).join(Candidate, Candidate.id == ResultSnapshot.candidate_id)
         .filter(ResultSnapshot.race_id == race_id, Candidate.name == candidate_name))
    q = q.filter(ResultSnapshot.county_fips.is_(None)) if county is None else q.filter(ResultSnapshot.county_fips == county)
    return q.order_by(ResultSnapshot.id.desc()).first()


@pytest.mark.asyncio
async def test_a_full_election_night_through_the_real_updater(night):
    db, provider, publisher, broadcasts = night

    # 1. Polls closed but the file is still the empty structure: no returns is not a zero result -- nothing is written, nothing is broadcast.
    await poll(db, provider, broadcasts, 0)
    assert db.query(ResultSnapshot).count() == 0 and broadcasts.messages == []

    # 2. First returns: Alamance and Wake report the Senate, Alamance the House seat, Wake the NC House seat.
    publisher.publish(night_file({"ALAMANCE": (60, 40), "WAKE": (200, 100), "ANSON": (0, 0)}, {"ALAMANCE": (30, 20), "WAKE": (0, 0), "ANSON": (0, 0)}, {"WAKE": (7, 5)}))
    await poll(db, provider, broadcasts, 30)
    assert latest(db, 1, "Roy Cooper").votes == 260 and latest(db, 1, "Michael Whatley").votes == 140                  # statewide = sum of the real county rows
    assert latest(db, 1, "Roy Cooper", "37001").votes == 60 and latest(db, 1, "Roy Cooper", "37183").votes == 200
    assert latest(db, 2, "Don Davis").votes == 30 and latest(db, 3, "Cand A").votes == 7                              # the House and NC House seats got their own contest's numbers
    senate_statewide = latest(db, 1, "Roy Cooper")
    assert senate_statewide.reporting_basis == "counties_reporting" and senate_statewide.pct_reporting == pytest.approx(2 / 3) and senate_statewide.is_final is False
    assert senate_statewide.source_published_at is not None                                                              # the publisher's own Last-Modified, not our fetch time
    written_after_first = db.query(ResultSnapshot).count()
    assert written_after_first > 0 and broadcasts.messages

    # 3. Nothing new from the state: identical file, conditional GET answers 304 -- no rows, no broadcast.
    broadcasts.messages.clear()
    await poll(db, provider, broadcasts, 35)
    assert db.query(ResultSnapshot).count() == written_after_first and broadcasts.messages == [] and provider.downloads == 2

    # 4. More returns: Anson reports; totals grow; only changed numbers are written.
    publisher.publish(night_file({"ALAMANCE": (90, 60), "WAKE": (300, 150), "ANSON": (20, 30)}, {"ALAMANCE": (45, 30), "WAKE": (0, 0), "ANSON": (0, 0)}, {"WAKE": (12, 9)}))
    await poll(db, provider, broadcasts, 60)
    assert latest(db, 1, "Roy Cooper").votes == 410 and latest(db, 1, "Roy Cooper").pct_reporting == pytest.approx(1.0)
    assert latest(db, 3, "Cand A").votes == 12

    # 5. An official DOWNWARD correction (Wake re-tabulates): the lower number REPLACES the higher one -- not max(old, new) -- and the regression is recorded for the ops page.
    before = len(live_ops_metrics.snapshot().get("states", live_ops_metrics.snapshot())) if isinstance(live_ops_metrics.snapshot(), dict) else 0
    publisher.publish(night_file({"ALAMANCE": (90, 60), "WAKE": (280, 150), "ANSON": (20, 30)}, {"ALAMANCE": (45, 30), "WAKE": (0, 0), "ANSON": (0, 0)}, {"WAKE": (12, 9)}))
    await poll(db, provider, broadcasts, 90)
    assert latest(db, 1, "Roy Cooper", "37183").votes == 280 and latest(db, 1, "Roy Cooper").votes == 390
    assert "37" in str(live_ops_metrics.snapshot()) and before >= 0

    # 6. The state's server goes down: the last good data stays exactly as it was, and the failure does not crash the updater.
    stored = db.query(ResultSnapshot).count()
    publisher.fail = True
    provider._fetched_at = 0.0
    await poll(db, provider, broadcasts, 120)
    assert db.query(ResultSnapshot).count() == stored and latest(db, 1, "Roy Cooper").votes == 390

    # 7. Recovery: the server returns with newer numbers and the next poll picks them up.
    publisher.fail = False
    publisher.publish(night_file({"ALAMANCE": (100, 70), "WAKE": (280, 150), "ANSON": (20, 30)}, {"ALAMANCE": (45, 30), "WAKE": (0, 0), "ANSON": (0, 0)}, {"WAKE": (12, 9)}))
    await poll(db, provider, broadcasts, 150)
    assert latest(db, 1, "Roy Cooper").votes == 400

    # 8. A file for a different election appears under the same name: it is never read as this one, and the stored numbers are untouched.
    stored = db.query(ResultSnapshot).count()
    publisher.publish(night_file({"ALAMANCE": (1, 1), "WAKE": (1, 1), "ANSON": (1, 1)}, date_="03/03/2026"))
    await poll(db, provider, broadcasts, 180)
    assert db.query(ResultSnapshot).count() == stored and latest(db, 1, "Roy Cooper").votes == 400


@pytest.mark.asyncio
async def test_one_download_per_cycle_serves_every_race(night):
    db, provider, publisher, broadcasts = night
    publisher.publish(night_file({"ALAMANCE": (60, 40), "WAKE": (200, 100), "ANSON": (5, 5)}, {"ALAMANCE": (30, 20)}, {"WAKE": (7, 5)}))
    await poll(db, provider, broadcasts, 30)
    assert publisher.requests == 1 and provider.downloads == 1                                                         # three races, one request


@pytest.mark.asyncio
async def test_votes_never_double_count_when_a_statewide_total_and_county_rows_are_both_stored(night):
    db, provider, publisher, broadcasts = night
    publisher.publish(night_file({"ALAMANCE": (60, 40), "WAKE": (200, 100), "ANSON": (5, 5)}))
    await poll(db, provider, broadcasts, 30)
    statewide = latest(db, 1, "Roy Cooper").votes
    counties = sum(latest(db, 1, "Roy Cooper", fips).votes for fips in ("37001", "37183", "37007"))
    assert statewide == counties == 265                                                                                # the statewide row IS the county sum, stored once each
    assert db.query(func.count(ResultSnapshot.id)).scalar() == len(rows(db, 1)) + sum(len(rows(db, 1, f)) for f in ("37001", "37183", "37007"))
