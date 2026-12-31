import io
import json
import zipfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, County, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services import certified_results as cr
from app.services import live_updater
from ingestion import certified_readers

DAY = date(2026, 11, 3)
NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
COUNTIES = {cr.fold("Alpha"): "37001", cr.fold("Beta"): "37003"}


def contest(title="US SENATE", a=(600, 500), b=(300, 200), names=("Ann Able", "Ben Baker")):
    return cr.Contest(title, {names[0]: dict(zip(("Alpha", "Beta"), a)), names[1]: dict(zip(("Alpha", "Beta"), b)),
                              "Under Votes": {"Alpha": 5, "Beta": 5}}, "State Board (certified)", "https://example.org")


def facts(a=1000, b=480, winner=True, kind="SENATE"):
    return cr.RaceFacts(1, kind, [cr.Held(11, "Ann Able", a, winner), cr.Held(12, "Ben Baker", b)], units_held=2)


def test_a_contest_is_matched_by_surname_and_nearby_figure():
    plan = cr.match(facts(), [contest(), contest("US HOUSE 1", a=(50, 50), b=(40, 40))], COUNTIES)
    assert plan.totals == {11: 1100, 12: 500}
    assert plan.counties["37003"] == {11: 500, 12: 200}


@pytest.mark.parametrize("contests, reason", [
    ([contest(names=("Cy Cole", "Dee Dunn"))], "no official contest"),
    ([contest(a=(900, 900))], "no official contest"),                           # too far from what is held
    ([contest(), contest("RECOUNT")], "two official contests"),
])
def test_anything_doubtful_is_left_alone(contests, reason):
    with pytest.raises(cr.NotMatched, match=reason):
        cr.match(facts(), contests, COUNTIES)


def test_a_certified_leader_must_be_the_called_winner():
    with pytest.raises(cr.NotMatched, match="called winner"):
        cr.match(facts(a=480, b=500), [contest(a=(250, 250), b=(300, 300))], COUNTIES)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(State(fips="37", name="North Carolina", abbr="NC", timezone_ids="America/New_York"))
    session.add_all([County(fips="37001", state_fips="37", name="Alpha"), County(fips="37003", state_fips="37", name="Beta")])
    office = Office(type=OfficeType.SENATE, state_fips="37")
    session.add(office)
    session.flush()
    race = Race(id=1, office_id=office.id, election_type=ElectionType.GENERAL, election_date=DAY, status=RaceStatus.LIVE)
    session.add_all([race, Candidate(id=11, race_id=1, name="Ann Able", party="DEM"), Candidate(id=12, race_id=1, name="Ben Baker", party="REP")])
    session.add_all([ResultSnapshot(race_id=1, county_fips=None, candidate_id=cid, votes=votes, vote_pct=0.5, pct_reporting=0.98, timestamp=datetime(2026, 11, 4),
                                    is_final=False, source_provider="feed") for cid, votes in ((11, 1000), (12, 480))])
    session.commit()
    yield session
    session.close()


def shown(db):
    from app.services.race_calling_service import statewide_latest_snapshots
    return {r.candidate_id: (r.votes, r.winner, r.reporting_basis) for r in statewide_latest_snapshots(db, 1)}


def test_certified_totals_replace_the_count_call_the_race_and_are_stored_once(db):
    result = cr.apply_state(db, "NC", DAY, [contest()], NOW)
    assert result["rowsAdded"] == 6 and not result["waiting"]
    assert shown(db) == {11: (1100, True, "certified"), 12: (500, False, "certified")}
    assert db.get(Race, 1).status == RaceStatus.CALLED and db.get(Race, 1).final_check_completed_at
    assert cr.apply_state(db, "NC", DAY, [contest()], NOW + timedelta(days=1))["rowsAdded"] == 0


def test_a_feed_never_overwrites_certified_totals(db):
    cr.apply_state(db, "NC", DAY, [contest()], NOW)
    stale = SimpleNamespace(candidate_external_id="Ann Able", candidate_id=11, votes=1000, vote_pct=0.6, county_fips=None, pct_reporting=1.0, is_final=True)
    assert live_updater._write_matched_snapshots(db, db.get(Race, 1), [stale], "test") == ([], False)


def test_a_dry_run_writes_nothing(db):
    assert cr.apply_state(db, "NC", DAY, [contest()], NOW, write=False)["done"]
    assert shown(db)[11][0] == 1000


class Fake(certified_readers.Reader):
    def __init__(self, contests, needs_certification=False):
        self.contests, self.needs_certification = contests, needs_certification

    def read(self, day, fetch):
        return self.contests


def test_the_hourly_pass_waits_for_certification_then_reads_once_a_day(db, tmp_path):
    readers, path = {"NC": Fake([contest()], needs_certification=True)}, tmp_path / "status.json"
    assert cr.run_pass(db, NOW, readers=readers, fetcher=object(), certified={}, status_path=path) == []
    assert shown(db)[11][0] == 1000
    certified = {("NC", "2026-11-03"): None}
    assert cr.run_pass(db, NOW, readers=readers, fetcher=object(), certified=certified, status_path=path) == []          # looked at less than a day ago
    assert cr.run_pass(db, NOW + timedelta(days=2), readers=readers, fetcher=object(), certified=certified, status_path=path) == ["2026-11-03:NC"]
    assert shown(db)[11][0] == 1100
    assert cr.run_pass(db, NOW + timedelta(days=4), readers=readers, fetcher=object(), certified=certified, status_path=path) == []


def test_north_carolina_reader_adds_precincts_up_to_counties():
    lines = ["Contest Name\tChoice\tCounty\tTotal Votes", "US SENATE\tAnn Able\tAlpha\t600", "US SENATE\tAnn Able\tAlpha\t1", "US SENATE\tWrite-In (Misc)\tBeta\t3",
             "NC HOUSE OF REPRESENTATIVES DISTRICT 001\tNobody\tAlpha\t9"]
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("results.txt", "\n".join(lines))
    fetch = SimpleNamespace(get=lambda url: archive.getvalue())
    (only,) = certified_readers.NorthCarolina().read(DAY, fetch)
    assert only.choices == {"Ann Able": {"Alpha": 601}, "Write-in": {"Beta": 3}}


def test_columns_with_the_same_heading_are_never_told_apart_by_their_figures():
    close = cr.Contest("House 1", {"Able Baker Ann Ben [1]": {"Alpha": 515, "Beta": 515}, "Able Baker Ann Ben [2]": {"Alpha": 502, "Beta": 503}}, "s", "u")
    with pytest.raises(cr.NotMatched):
        cr.match(facts(a=1000, b=970, winner=False), [close], COUNTIES)


def test_a_preview_lists_what_would_change_without_writing(db):
    result = cr.apply_state(db, "NC", DAY, [contest()], NOW, write=False)
    assert result["changes"] == ["1 SENATE: Ann Able 1000 -> 1100; Ben Baker 480 -> 500; LIVE -> CALLED, winner Ann Able"]
    assert shown(db)[11][0] == 1000 and db.get(Race, 1).status == RaceStatus.LIVE


def test_a_state_is_done_after_a_quiet_re_read_and_a_refusing_site_is_left_alone(db, tmp_path):
    path = tmp_path / "status.json"
    extra = contest("US HOUSE 9", a=(1, 1), b=(1, 1), names=("Zed", "Yan"))
    readers = {"NC": Fake([contest(), extra])}
    for day in (0, 2, 4):
        cr.run_pass(db, NOW + timedelta(days=day), readers=readers, fetcher=object(), certified={}, status_path=path)
    assert cr.due_states(db, NOW + timedelta(days=9), cr_status(path), readers) == []

    class Refusing(Fake):
        def read(self, day, fetch):
            error = RuntimeError("403 Forbidden")
            error.response = SimpleNamespace(status_code=403)
            raise error

    other = tmp_path / "other.json"
    cr.run_pass(db, NOW, readers={"NC": Refusing([])}, fetcher=object(), certified={}, status_path=other)
    assert cr_status(other)["2026-11-03:NC"]["refused"]
    assert cr.due_states(db, NOW + timedelta(days=9), cr_status(other), {"NC": Refusing([])}) == []


def cr_status(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_party_tag_on_a_stored_name_is_not_the_surname():
    assert cr.words("John F. Reed (DEM)") == ["john", "f", "reed"] and cr.words("Babak Darvish (write-in)")[-1] == "darvish"


def test_the_enhanced_voting_reader_waits_for_the_states_own_official_flag():
    contest_row = {"id": "c1", "name": [{"languageId": "en", "text": "US Senate"}],
                   "summaryResults": {"ballotOptions": [{"name": [{"languageId": "en", "text": "Ann Able (Dem) (I)"}], "voteCount": 7}]}}
    breakdown = {"ballotItemWithBreakdown": {"breakdownResults": [{"locality": {"name": [{"languageId": "en", "text": "Alpha County"}]},
                                                                   "ballotOptions": contest_row["summaryResults"]["ballotOptions"]}]}}
    listed = {"elections": [{"electionDate": "2026-11-03", "publicElectionId": "G", "name": [{"languageId": "en", "text": "General"}]}]}
    official = {"isOfficialResults": False, "isProduction": True}
    local = {**contest_row, "id": "c2", "name": [{"languageId": "en", "text": "Alpha County Commissioner"}]}

    def get(url, params=None):
        body = listed if url.endswith("/jurisdictions/J") else breakdown if url.endswith("/ballot-item/c1") else {"election": official, "ballotItems": [contest_row, local]}
        return json.dumps(body).encode()

    reader = certified_readers.EnhancedVoting("https://example.org/results/public/api", "J", "Somewhere (official results)")
    with pytest.raises(certified_readers.NotPublished):
        reader.read(DAY, SimpleNamespace(get=get))
    official["isOfficialResults"] = True
    (only,) = reader.read(DAY, SimpleNamespace(get=get))
    assert only.choices == {"Ann Able": {"Alpha County": 7}} and only.statewide == {"Ann Able": 7}


def test_a_saved_copy_replays_what_was_read_and_a_bot_check_counts_as_a_refusal(tmp_path):
    inner = SimpleNamespace(get=lambda url, params=None: f"{url} {params}".encode())
    recording = certified_readers.Recording(inner)
    first = recording.get("https://example.org/a", {"x": "1"})
    recording.save(tmp_path / "copy.zip")
    replay = certified_readers.Replay(tmp_path / "copy.zip")
    assert replay.get("https://example.org/a", {"x": "1"}) == first
    with pytest.raises(certified_readers.NotPublished):
        replay.get("https://example.org/b")

    import requests
    challenge = requests.Response()
    challenge.status_code, challenge._content = 202, b""
    with pytest.raises(requests.HTTPError) as refused:
        certified_readers.Fetcher()._check(challenge, "https://example.org/a")
    assert refused.value.response.status_code == 403


def test_only_the_offices_recorded_as_certified_are_written(db, tmp_path):
    reader, path = Fake([contest()], needs_certification=True), tmp_path / "status.json"
    assert cr.run_pass(db, NOW, readers={"NC": reader}, fetcher=object(), certified={("NC", "2026-11-03"): frozenset({"HOUSE"})}, status_path=path) == []
    assert shown(db)[11][0] == 1000                                             # the Senate race is not among the confirmed offices
    assert "not yet recorded as certified" in cr_status(path)["2026-11-03:NC"]["waiting"][0]
    assert not cr_status(path)["2026-11-03:NC"]["complete"]
