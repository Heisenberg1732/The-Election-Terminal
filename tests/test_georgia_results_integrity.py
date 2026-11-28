from datetime import date, datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot, State
from app.services import georgia_results as ga, race_calling_service, runoff_states
from app.services.live_priority import LivePriorityResultsProvider
from app.services.results_provider import GeorgiaResultsProvider, RaceResultRecord, ResultsProvider


def choice(name, votes):
    return {"name": [{"languageId": "en", "text": name}], "voteCount": votes}


def contest(name="US Senate", party="", votes=(60, 40)):
    return {
        "id": "contest",
        "partyName": party,
        "name": [{"languageId": "en", "text": name}],
        "voteTotal": sum(votes),
        "reportingStatus": {"reportingUnits": 159, "totalUnits": 159},
        "summaryResults": {"ballotOptions": [choice("Alpha (Dem)", votes[0]), choice("Beta (Rep)", votes[1])]},
    }


def race(kind=OfficeType.SENATE, stage=ElectionType.GENERAL):
    return SimpleNamespace(
        id=901,
        election_date=date(2026, 11, 3),
        election_type=stage,
        party=None,
        is_special=False,
        office=SimpleNamespace(state_fips="13", type=kind, district=None, title=None),
        candidates=[Candidate(id=11, name="Alpha", party="DEM"), Candidate(id=12, name="Beta", party="REP")],
    )


@pytest.fixture(autouse=True)
def review(monkeypatch):
    data = {"candidate_aliases": {"josh tolbert": "joshua tolbert"}, "office_titles": {"Georgia Agriculture Commissioner": "Commissioner of Agriculture"}}
    monkeypatch.setattr(ga, "review", lambda: data)
    return data


def test_exact_duplicate_imports_reuse_canonical_identity_and_unknown_roster_fails():
    r = race()
    r.candidates.extend([Candidate(id=20, name="Alpha (Dem)", party="DEM"), Candidate(id=21, name="Beta", party="Republican")])
    assert {c.id for c in ga.bind_candidates(contest(), r.candidates).values()} == {11, 12}
    assert ga.bind_candidates(contest(), r.candidates[:1]) is None


def test_different_people_sharing_initials_are_not_guessed():
    c = contest()
    c["summaryResults"]["ballotOptions"] = [choice("Jane A. Smith (Dem)", 100)]
    candidates = [Candidate(id=1, name="Jane Smith", party="DEM"), Candidate(id=2, name="Jane B. Smith", party="DEM")]
    assert ga.bind_candidates(c, candidates) is None


def test_party_and_chamber_are_both_required():
    r = race(OfficeType.STATE_LEG_UPPER, ElectionType.PRIMARY)
    r.office.district = "007"
    r.party = "DEM"
    rep = contest("State Senate - District 7 - Rep", "REP")
    dem = contest("State Senate - District 7 - Dem", "DEM")
    lower = contest("State House of Representatives - District 7 - Dem", "DEM")
    assert ga.match_contest([rep, dem, lower], r) is dem
    assert GeorgiaResultsProvider().covers_race(r)


def test_special_ballot_party_suffix_is_not_a_persons_name():
    from app.services.enhanced_voting_client import clean_georgia_candidate_name

    option = choice("Shawn Harris - Dem", 100)
    assert clean_georgia_candidate_name("Shawn Harris - Dem") == "Shawn Harris"
    assert ga.option_party(option) == "DEM"
    assert ga.option_party(choice("Jane Doe", 100)) is None
    r = race(OfficeType.STATE_LEG_UPPER, ElectionType.PRIMARY)
    r.party = "REP"
    r.office.district = "007"
    c = contest("State Senate - District 7 - Rep")
    assert ga.match_contest([c], r) is c


@pytest.mark.asyncio
@pytest.mark.parametrize("official", [False, "true"])
async def test_uncertified_source_and_partial_local_roster_cannot_become_final(official):
    metadata = {"electionDate": "2026-11-03", "name": [{"languageId": "en", "text": "General Election"}], "isProduction": True, "isOfficialResults": official, "asOf": "2026-11-10T22:30:12Z"}
    c = contest()

    def handler(request):
        url = str(request.url)
        if "/jurisdictions/" in url:
            return httpx.Response(200, json={"elections": [{"publicElectionId": "general", "electionDate": "2026-11-03"}], "childLocalities": [{"precinctsReporting": 1.0}]})
        if "/data/ballot-item/" in url:
            return httpx.Response(
                200,
                json={
                    "ballotItemWithBreakdown": {
                        "breakdownResults": [{"locality": {"name": [{"languageId": "en", "text": "Fulton"}], "mapFeatureId": "Fulton"}, "voteTotal": 100, "ballotOptions": [choice("Alpha (Dem)", 60)]}]
                    }
                },
            )
        if url.endswith("/data"):
            return httpx.Response(200, json={"election": metadata, "ballotItems": [c]})
        return httpx.Response(200, json=metadata)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeorgiaResultsProvider(http_client=client)
        provider._county_by_name = {"fulton": SimpleNamespace(fips="13121")}
        rows = await provider.fetch_results(race())
    assert len(rows) == 2
    assert all(not row.is_final and row.reporting_basis == "source_progress" for row in rows)
    assert all(row.source_published_at == datetime(2026, 11, 10, 22, 30, 12, tzinfo=timezone.utc) for row in rows)


@pytest.mark.asyncio
async def test_certified_recount_only_overrides_the_matching_contest():
    r = race(OfficeType.OTHER_STATEWIDE, ElectionType.PRIMARY)
    r.party = "REP"
    r.office.title = "Georgia Agriculture Commissioner"
    original = contest("Commissioner of Agriculture - Rep", "REP", votes=(70, 30))
    recounted = contest("Commissioner of Agriculture - Rep", "REP", votes=(68, 32))
    meta = {"electionDate": "2026-11-03", "isProduction": True, "isOfficialResults": True}

    def handler(request):
        url = str(request.url)
        if "/jurisdictions/" in url:
            return httpx.Response(200, json={"elections": [{"publicElectionId": "primary", "electionDate": "2026-11-03"}, {"publicElectionId": "RECOUNT", "electionDate": "2026-11-03"}]})
        if "/data/ballot-item/" in url:
            return httpx.Response(200, json={"ballotItemWithBreakdown": None})
        return httpx.Response(200, json={"election": meta, "ballotItems": [recounted if "RECOUNT" in url else original]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows = await GeorgiaResultsProvider(http_client=client).fetch_results(r)
    assert [row.votes for row in rows] == [68, 32]
    assert all(row.is_final for row in rows)


def test_published_call_requires_exact_race_and_unique_current_official_leader(review):
    r = race()
    review["published_calls"] = {
        "901": {
            "election_date": "2026-11-03",
            "office_type": "SENATE",
            "office_title": None,
            "candidate_id": 11,
            "sources": [{"kind": "CALL", "publisher": "News desk", "url": "https://news.example/result"}],
        }
    }
    rows = [SimpleNamespace(county_fips=None, candidate_id=11, votes=60), SimpleNamespace(county_fips=None, candidate_id=12, votes=40)]
    assert ga.projection_candidate(r, rows) == 11
    rows[1].votes = 60
    assert ga.projection_candidate(r, rows) is None
    rows[1].votes = 70
    assert ga.projection_candidate(r, rows) is None
    r.election_date = date(2026, 5, 19)
    assert ga.projection_candidate(r, rows) is None


def test_roster_filter_preserves_history_and_is_scoped_to_state_date_and_office(review):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        state = State(fips="13", abbr="GA", name="Georgia", timezone_ids="America/New_York")
        office = Office(state=state, type=OfficeType.SENATE)
        r = Race(office=office, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3))
        a = Candidate(race=r, name="Alpha", party="DEM")
        duplicate = Candidate(race=r, name="Alpha (Dem)", party="DEM")
        db.add_all([r, a, duplicate])
        db.flush()
        for c in (a, duplicate):
            for county in (None, "13121"):
                db.add(
                    ResultSnapshot(
                        race_id=r.id,
                        candidate_id=c.id,
                        county_fips=county,
                        votes=60,
                        timestamp=datetime.now(timezone.utc),
                        pct_reporting=1.0,
                        is_final=True,
                        source_provider="GeorgiaResultsProvider" if c is a else None,
                    )
                )
        db.commit()
        review["official_rosters"] = {str(r.id): {"election_date": "2026-11-03", "office_type": "SENATE", "candidate_ids": [a.id]}}
        assert [s.candidate_id for s in race_calling_service.statewide_latest_snapshots(db, r.id)] == [a.id]
        assert [s.candidate_id for s in race_calling_service.best_snapshots_by_county(db, r.id)["13121"]] == [a.id]
        assert db.query(ResultSnapshot).count() == 4
        assert [c.id for c in ga.active_candidates(r)] == [a.id]
        from app.services.election_night_summary import latest_statewide_by_race

        assert [row.candidate_id for row in latest_statewide_by_race(db, [r.id])[r.id]] == [a.id]
        from app.api.routes_state_legislative import _shading

        shading = _shading(db, {"001": [r]}, {"001": [r]}, {"001": office})
        assert [row["name"] for row in shading["001"]["candidates"]] == ["Alpha"]
        # An old anonymous final flag cannot outrank a reviewed, newer official
        # return that explicitly remains uncertified. Both records stay stored.
        db.add(ResultSnapshot(race_id=r.id, candidate_id=a.id, county_fips=None, votes=50, timestamp=datetime.now(timezone.utc), pct_reporting=1, is_final=True, source_provider=None))
        db.commit()
        assert race_calling_service.statewide_latest_snapshots(db, r.id)[0].votes == 60
        assert latest_statewide_by_race(db, [r.id])[r.id][0].votes == 60
        r.election_date = date(2024, 11, 5)
        assert ga.official_candidate_ids(r.id, db) is None
    engine.dispose()


def test_georgia_majority_rule_is_date_and_office_scoped():
    assert runoff_states.general_runoff_date("GA", OfficeType.SENATE, date(2026, 11, 3)) == date(2026, 12, 1)
    assert runoff_states.general_runoff_date("GA", OfficeType.BALLOT_MEASURE, date(2026, 11, 3)) is None
    assert runoff_states.general_runoff_date("GA", OfficeType.SENATE, date(2024, 11, 5)) is None


def test_georgia_legislative_plurality_is_not_an_outright_win():
    from app.services.live_updater import _decide_call_from_records, _requires_runoff_majority_for_call

    r = race(OfficeType.STATE_LEG_LOWER)
    r.is_runoff = False
    r.office.state = SimpleNamespace(abbr="GA")
    r.office.seats = 1
    r.is_rcv = False
    rows = [
        SimpleNamespace(candidate_id=i, candidate_external_id=str(i), county_fips=None, votes=n, pct_reporting=1.0, reporting_basis="source_progress", network_call=False, is_final=False)
        for i, n in enumerate((9403, 8022, 2212))
    ]
    assert _requires_runoff_majority_for_call(r)
    assert _decide_call_from_records(r, rows, False, True)[0].value == "LIVE"
    assert _decide_call_from_records(r, rows, True, True)[0].value == "LIVE"


def test_unchanged_batch_does_not_retain_a_retracted_plurality_winner(review):
    from app.models.election import RaceStatus, CallBasis
    from app.services.live_updater import _write_matched_snapshots

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        state = State(fips="13", abbr="GA", name="Georgia", timezone_ids="America/New_York")
        office = Office(state=state, type=OfficeType.STATE_LEG_LOWER, district="151")
        r = Race(office=office, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.CALLED, call_basis=CallBasis.MATH_CLINCHED, is_runoff=False)
        candidates = [Candidate(race=r, name=name, party=party) for name, party in [("Mike", "REP"), ("Ethan", "DEM"), ("Travis", "IND")]]
        db.add(r)
        db.flush()
        records = []
        for index, (candidate, votes) in enumerate(zip(candidates, (9403, 8022, 2212))):
            now = datetime.now(timezone.utc)
            db.add(
                ResultSnapshot(
                    race_id=r.id,
                    candidate_id=candidate.id,
                    county_fips=None,
                    votes=votes,
                    vote_pct=votes / 19637,
                    pct_reporting=1,
                    is_final=False,
                    timestamp=now,
                    reporting_basis="source_progress",
                    source_provider="GeorgiaResultsProvider",
                    winner=index == 0,
                )
            )
            records.append(
                RaceResultRecord(candidate.name, None, votes, votes / 19637, 1, False, now, reporting_basis="source_progress", candidate_id=candidate.id, source_provider="GeorgiaResultsProvider")
            )
        db.commit()
        _write_matched_snapshots(db, r, records, "test unchanged runoff")
        db.flush()
        assert db.query(ResultSnapshot).count() == 3
        assert not any(s.winner for s in db.query(ResultSnapshot).all())
    engine.dispose()


@pytest.mark.asyncio
async def test_live_priority_accepts_complete_official_corrections_and_retains_matching_call(monkeypatch):
    r = race()
    now = datetime.now(timezone.utc)
    official = [
        RaceResultRecord(candidate_external_id="Alpha", candidate_id=11, county_fips=None, votes=60, timestamp=now, vote_pct=0.6, pct_reporting=1.0, is_final=False),
        RaceResultRecord(candidate_external_id="Beta", candidate_id=12, county_fips=None, votes=40, timestamp=now, vote_pct=0.4, pct_reporting=1.0, is_final=False),
    ]

    class Official(GeorgiaResultsProvider):
        async def fetch_results(self, race):
            return official

    class Primary(ResultsProvider):
        providers = [Official()]

        async def fetch_results(self, race):
            return None

    provider = LivePriorityResultsProvider(Primary(), Primary())

    async def fast_lane(race):
        return [RaceResultRecord(candidate_external_id="Alpha", candidate_id=11, county_fips=None, votes=600, timestamp=now, network_call=True, vote_pct=0.6, pct_reporting=1.0, is_final=False)]

    monkeypatch.setattr(provider, "_fetch_fast_lane", fast_lane)
    rows = await provider.fetch_results(r)
    assert [row.votes for row in rows] == [60, 40]
    assert rows[0].network_call and not rows[0].is_final
